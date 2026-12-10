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
