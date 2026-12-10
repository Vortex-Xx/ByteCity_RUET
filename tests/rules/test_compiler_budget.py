"""Compile budget: partial results come back inside the budget, late results are cached."""
import asyncio
import json
import pathlib
import time

import pytest

import rules.compiler as comp

ROOT = pathlib.Path(__file__).resolve().parents[2]
NIGHT0 = json.loads((ROOT / "fixtures" / "Night_Watch_Night_0.json").read_text(encoding="utf-8"))
RULES5 = next(d["event"] for d in NIGHT0["deliveries"] if d["event"]["seq"] == 5)["rules"]

ATO03 = {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                 {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}
ATO02 = {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                 {"fact": "counterparty.is_new", "op": "eq", "value": True},
                 {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                          {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(comp, "CACHE", comp.CompileCache(None))
    comp._INFLIGHT.clear()


def test_budget_below_runtime_deadline():
    from app.sequencer import COMPILE_DEADLINE_S
    assert comp.BUDGET_S <= COMPILE_DEADLINE_S - 0.5


def test_slow_rule_misses_budget_then_is_cached(monkeypatch):
    calls = []

    async def ask(text, feedback=None):
        calls.append(text)
        if "failed to log in" in text:
            return json.dumps({"when": ATO03})
        await asyncio.sleep(0.6)  # slow rule
        return json.dumps({"when": ATO02})

    monkeypatch.setattr(comp, "ASK", ask)
    monkeypatch.setattr(comp, "BUDGET_S", 0.2)

    async def scenario():
        t0 = time.monotonic()
        rs = await comp.compile_ruleset(RULES5)
        took = time.monotonic() - t0
        by_id = {r.id: r for r in rs.rules}
        assert took < 0.5
        assert by_id["R-ATO-02"].when == {"any": []}  # missed the budget: never matches
        assert by_id["R-ATO-03"].when == ATO03
        await asyncio.sleep(0.7)  # the slow compile finishes in the background
        n = len(calls)
        rs2 = await comp.compile_ruleset(RULES5)
        assert {r.id: r for r in rs2.rules}["R-ATO-02"].when == ATO02
        assert len(calls) == n  # both texts were cache hits

    asyncio.run(scenario())
