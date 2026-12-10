"""Compiler robustness: group simplification, no retries while every model is rate-limited."""
import asyncio
import json

import pytest

import rules.compiler as comp
import rules.compiler.llm as llm

TEXT = "If the amount is 5 or more, hold it for the analysts as mule activity and keep checking the rest."
LEAF = {"fact": "event.amount", "op": "gte", "value": 5}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(comp, "CACHE", comp.CompileCache(None))
    monkeypatch.setattr(comp, "MODEL_B", None)
    comp._INFLIGHT.clear()


def test_single_child_groups_unwrapped():
    assert comp._simplify({"all": [LEAF]}) == LEAF
    assert comp._simplify({"not": {"any": [{"all": [LEAF]}]}}) == {"not": LEAF}
    assert comp._simplify({"all": []}) == {"all": []}  # empty groups keep their meaning
    assert comp._simplify({"any": [LEAF, {"all": [LEAF]}]}) == {"any": [LEAF, LEAF]}


def test_compile_unwraps_llm_group(monkeypatch):
    async def ask(text, feedback=None):
        return json.dumps({"when": {"all": [LEAF]}})

    monkeypatch.setattr(comp, "ASK", ask)
    assert asyncio.run(comp.compile_text(TEXT))["when"] == LEAF


def test_rate_limited_stops_retrying(monkeypatch):
    n = []

    async def ask(text, feedback=None):
        n.append(1)
        raise llm.RateLimited("all models cooling")

    monkeypatch.setattr(comp, "ASK", ask)
    assert asyncio.run(comp.compile_text(TEXT)) is None
    assert len(n) == 1  # no retries that only burn quota


def test_event_prefixed_builtin_repaired():
    pct = {"fact": "event.amount_pct_of_monthly_avg", "op": "gt", "value": 300}
    assert comp._simplify(pct)["fact"] == "txn.amount_pct_of_monthly_avg"
    assert comp._simplify({"fact": "event.counterparty.is_new", "op": "eq", "value": True})["fact"] == "counterparty.is_new"
    assert comp._simplify({"fact": "event.f.out_count_10m", "op": "gte", "value": 1})["fact"] == "f.out_count_10m"
    # real event fields are never touched
    for real in ("event.amount", "event.memo", "event.customer.avg_monthly_out", "event.counterparty.first_seen"):
        assert comp._simplify({"fact": real, "op": "eq", "value": 1})["fact"] == real
