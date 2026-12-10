"""Rules that miss the compile deadline (Groq free-tier rate limits) are repaired in the
background, and later events of the night use them. Partial rulesets are never cached."""
import asyncio
import dataclasses

import pytest

from app import rules_adapter
from contracts import CompilationError
from rules.compiler import NEVER
from tests.runtime import stub_rules
from tests.runtime.helpers import ACK, cashout, new_sid, ruleset, rules_update, run, start


def _flaky(mode: str):
    """First compile: 'partial' (the rule failed -> NEVER) or 'fail' (422). Then complete."""
    calls = []

    async def compile_fn(raw):
        calls.append(raw["version"])
        rs = await stub_rules.compile_ruleset(raw)
        if len(calls) == 1:
            if mode == "fail":
                raise CompilationError("simulated rate limit")
            rs = dataclasses.replace(
                rs, rules=[dataclasses.replace(r, when=NEVER, fact_keys=frozenset()) for r in rs.rules])
        return rs
    return compile_fn, calls


@pytest.fixture
def fast_repair(monkeypatch):
    monkeypatch.setattr(rules_adapter, "REPAIR_DELAYS_S", (0.05, 0.05, 0.05))
    yield
    rules_adapter.install(stub_rules.compile_ruleset, stub_rules.evaluate)


def test_partial_ruleset_is_repaired_mid_night_and_not_cached(fast_repair):
    compile_fn, calls = _flaky("partial")
    rules_adapter.install(compile_fn, stub_rules.evaluate)
    sid = new_sid()

    async def body(c):
        assert await c.post(start(sid, rules=ruleset("T-HOLD-BIG", version="R-rep"))) == (200, ACK)
        st, b = await c.post(cashout(sid, 2, 20000))
        assert (st, b["decision"]) == (200, "APPROVE")  # rule still broken
        await asyncio.sleep(0.3)
        st, b = await c.post(cashout(sid, 3, 20000))
        assert (st, b["decision"], b["matched_rules"]) == (200, "HOLD", ["T-HOLD-BIG"])

    run(body)
    assert len(calls) >= 2  # the partial result was not kept in the shared cache


def test_failed_start_422_then_rules_apply_after_repair(fast_repair):
    compile_fn, _ = _flaky("fail")
    rules_adapter.install(compile_fn, stub_rules.evaluate)
    sid = new_sid()

    async def body(c):
        st, b = await c.post(start(sid, rules=ruleset("T-HOLD-BIG", version="R-rep2")))
        assert (st, b) == (422, {"error": "COMPILATION_FAILED"})
        await asyncio.sleep(0.3)
        st, b = await c.post(cashout(sid, 2, 20000))
        assert b["decision"] == "HOLD"

    run(body)


def test_repair_never_overrides_a_newer_ruleset(fast_repair, monkeypatch):
    monkeypatch.setattr(rules_adapter, "REPAIR_DELAYS_S", (0.2,))
    compile_fn, _ = _flaky("partial")
    rules_adapter.install(compile_fn, stub_rules.evaluate)
    sid = new_sid()

    async def body(c):
        assert await c.post(start(sid, rules=ruleset("T-HOLD-BIG", version="R-rep3"))) == (200, ACK)
        # a newer ruleset with no rules arrives before the repair finishes
        assert (await c.post(rules_update(sid, 2, ruleset(version="R-new"))))[0] == 200
        await asyncio.sleep(0.4)
        st, b = await c.post(cashout(sid, 3, 20000))
        assert b["decision"] == "APPROVE"  # R-new (default APPROVE) stays in force

    run(body)


def test_complete_ruleset_schedules_no_repair():
    sid = new_sid()

    async def body(c):
        assert await c.post(start(sid, rules=ruleset("T-HOLD-BIG"))) == (200, ACK)
        from app.main import registry
        s, _ = registry.sessions[sid]
        assert s.repair_task is None

    run(body)
