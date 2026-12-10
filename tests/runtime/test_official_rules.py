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


def test_organizer_clarifications_10_dec():
    """Strictest decision wins; reasons only from rules with that decision; NONE dropped when others exist."""
    from contracts import CompiledRule, CompiledRuleset, RuleCtx

    def r(i, p, d, reason):
        return CompiledRule(i, p, True, {"all": []}, d, reason, False, False, frozenset())

    ctx = RuleCtx([], 0, frozenset())
    ev = {"type": "TRANSFER", "amount": 1, "_t": 0}
    res = evaluate(CompiledRuleset("v", "APPROVE", "NONE", [
        r("A", 10, "HOLD", "MULE_ACTIVITY"), r("B", 20, "HOLD", "NONE"),
        r("C", 30, "APPROVE", "CARD_TESTING"), r("D", 40, "HOLD", "ACCOUNT_TAKEOVER")]), ev, ctx)
    assert res.decision == "HOLD"
    assert res.reason_codes == ["MULE_ACTIVITY", "ACCOUNT_TAKEOVER"]
    assert res.matched_rules == ["A", "B", "C", "D"]


def test_explanation_names_the_deciding_rules():
    from app import explain
    t = explain.ruled("HOLD", ["MULE_ACTIVITY"], ["A", "B", "C"], {}, False, None, ["A", "C"])
    assert t.startswith("HOLD by A, C (MULE_ACTIVITY); also matched B")
    assert explain.ruled("HOLD", ["X"], ["A"], {}, False, None).startswith("HOLD by A (X)")
