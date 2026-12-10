"""Identical rulesets compile once across sessions; failures are retried."""
import asyncio

from app import rules_adapter
from contracts import CompilationError
from tests.runtime import stub_rules
from tests.runtime.helpers import ACK, new_sid, ruleset, run, start


def _counting(fail_first: int = 0, delay: float = 0.1):
    calls = []

    async def compile_fn(raw):
        calls.append(raw["version"])
        await asyncio.sleep(delay)
        if len(calls) <= fail_first:
            raise CompilationError("simulated 429")
        return await stub_rules.compile_ruleset(raw)
    return compile_fn, calls


def test_concurrent_sessions_share_one_compile():
    compile_fn, calls = _counting()
    rules_adapter.install(compile_fn, stub_rules.evaluate)

    async def body(c):
        rs = ruleset("T-HOLD-BIG", version="R-share")
        r = await asyncio.gather(*(c.post(start(new_sid(), rules=rs)) for _ in range(10)))
        assert all(x == (200, ACK) for x in r)
        assert await c.post(start(new_sid(), rules=rs)) == (200, ACK)  # later: cached
    try:
        run(body)
        assert calls == ["R-share"]
    finally:
        rules_adapter.install(stub_rules.compile_ruleset, stub_rules.evaluate)


def test_failed_compile_is_not_cached():
    compile_fn, calls = _counting(fail_first=1, delay=0)
    rules_adapter.install(compile_fn, stub_rules.evaluate)

    async def body(c):
        rs = ruleset("T-HOLD-BIG", version="R-retry")
        assert await c.post(start(new_sid(), rules=rs)) == (422, {"error": "COMPILATION_FAILED"})
        assert await c.post(start(new_sid(), rules=rs)) == (200, ACK)
    try:
        run(body)
        assert calls == ["R-retry", "R-retry"]
    finally:
        rules_adapter.install(stub_rules.compile_ruleset, stub_rules.evaluate)
