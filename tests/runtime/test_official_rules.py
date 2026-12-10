"""The spec's own rule texts (Night 0) compile from the seeded cache: no LLM call at all."""
import json
import os

import pytest

import rules.compiler as comp
from app import official_rules, rules_adapter
from rules.evaluator import evaluate
from tests.runtime import stub_rules
from tests.runtime.helpers import run
from tools.replay import replay

FIXTURE = os.path.join(os.path.dirname(__file__), "..", "..", "fixtures", "Night_Watch_Night_0.json")


@pytest.fixture
def real_rules_no_llm(monkeypatch):
    async def no_llm(*a, **k):
        raise AssertionError("the LLM must not be called for official rule texts")

    monkeypatch.setattr(comp, "ASK", no_llm)
    monkeypatch.setattr(comp, "CACHE", comp.CompileCache(None))
    official_rules.seed()
    rules_adapter.install(comp.compile_ruleset, evaluate)
    yield
    rules_adapter.install(stub_rules.compile_ruleset, stub_rules.evaluate)


def test_night0_matches_with_the_llm_switched_off(real_rules_no_llm):
    with open(FIXTURE, encoding="utf-8") as f:
        night = json.load(f)

    async def body(c):
        results = await replay(night, c.post)
        bad = [(seq, d) for seq, d in results if d]
        assert not bad, bad
        assert len(results) == 7

    run(body)


def test_seed_is_idempotent(real_rules_no_llm):
    assert official_rules.seed() == 0  # already there: nothing overwritten
