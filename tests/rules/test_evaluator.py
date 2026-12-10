import pytest

from contracts import CompiledRule, CompiledRuleset, RuleCtx
from rules.evaluator import eval_cond, eval_leaf, evaluate, FactReader

CTX = RuleCtx(history=[], balance_before=1000, confirmed_fraud_payees=frozenset())


@pytest.mark.parametrize(
    "fact,op,value,expected",
    [
        (True, "eq", 1, False),  # booleans are not numbers
        (1, "eq", True, False),
        (True, "eq", True, True),
        ("7000", "eq", 7000, False),
        (7000, "eq", 7000, True),
        ("Cash", "eq", "cash", False),  # case-sensitive
        (None, "neq", "x", False),  # missing -> false even for neq
        ("a", "neq", 1, False),  # type mismatch -> false
        ("a", "neq", "b", True),
        (5, "gt", 4, True),
        (True, "gte", 0, False),
        ("5", "gt", 4, False),
        (2**40, "gte", 2**39, True),  # beyond 32 bits
        ("RTGS", "in", ["NPSB", "RTGS"], True),
        (1, "in", [True, "1"], False),
        ("x", "in", [], False),
        ("x", "not_in", [], True),
        (None, "not_in", [], False),
        ("x", "not_in", ["x"], False),
        ("Send CASH now", "contains_any", ["cash"], True),
        ("anything", "contains_any", [""], True),
        ("abc", "contains_any", [], False),
        (5, "contains_any", ["5"], False),
        ("টাকা পাঠাও", "contains_any", ["টাকা"], True),
        (None, "is_missing", None, True),
        ("", "is_missing", None, False),
        (0, "bogus", 0, False),
    ],
)
def test_leaf(fact, op, value, expected):
    assert eval_leaf(fact, op, value) is expected


def test_nfc_contains():
    decomposed = "café"  # e + combining acute
    assert eval_leaf(decomposed, "contains_any", ["CAFÉ"]) is True


def test_groups_and_not_missing():
    r = FactReader({"type": "LOGIN", "ts": "2026-12-10T22:00:00+06:00"}, CTX)
    assert eval_cond({"all": []}, r) is True
    assert eval_cond({"any": []}, r) is False
    leaf = {"fact": "event.amount", "op": "gte", "value": 1}
    assert eval_cond(leaf, r) is False
    assert eval_cond({"not": leaf}, r) is True  # intended (RL §1.4)
    assert eval_cond({"fact": "risk.score", "op": "is_missing", "value": None}, r) is True
    assert eval_cond({"fact": "event._t", "op": "is_missing"}, r) is True


def _rule(id, prio, when, decision, reason="NONE", freeze=False, stop=False, enabled=True):
    from rules.evaluator import leaf_facts
    return CompiledRule(id, prio, enabled, when, decision, reason, freeze, stop, frozenset(leaf_facts(when)))


TRUE = {"all": []}
EV = {"type": "TRANSFER", "ts": "2026-12-10T22:00:00+06:00", "amount": 100, "account_id": "A-1",
      "customer": {"id": "C-1", "home_geo": "Dhaka", "avg_monthly_out": 0}, "geo": "Dhaka",
      "counterparty": {"account_id": "X-1", "first_seen": None}}


def test_order_stop_severity_reasons():
    rs = CompiledRuleset("v", "APPROVE", "NONE", [
        _rule("B", 10, TRUE, "HOLD", "MULE_ACTIVITY"),
        _rule("A", 10, TRUE, "APPROVE", "NONE"),
        _rule("C", 20, TRUE, "DECLINE", "CARD_TESTING", freeze=True, stop=True),
        _rule("D", 30, TRUE, "DECLINE", "ACCOUNT_TAKEOVER"),
    ])
    r = evaluate(rs, EV, CTX)
    assert r.matched_rules == ["A", "B", "C"]  # tie broken by id, stop after C
    assert r.decision == "DECLINE"
    assert r.reason_codes == ["CARD_TESTING"]  # organizers 10 Dec: reasons of the winning decision only
    assert r.freeze is True


def test_default_and_disabled_and_facts():
    rs = CompiledRuleset("v", "HOLD", "MULE_ACTIVITY", [
        _rule("A", 1, {"fact": "txn.geo_is_home", "op": "eq", "value": False}, "DECLINE"),
        _rule("Z", 2, {"fact": "f.out_count_10m", "op": "gte", "value": 1}, "DECLINE", enabled=False),
        _rule("B", 3, {"all": [{"fact": "event.amount", "op": "gt", "value": 1},
                               {"fact": "undefined:risk score", "op": "gt", "value": 1}]}, "DECLINE"),
    ])
    r = evaluate(rs, EV, CTX)
    assert (r.decision, r.reason_codes, r.matched_rules) == ("HOLD", ["MULE_ACTIVITY"], [])
    assert r.facts == {"txn.geo_is_home": True}  # no event.*, no disabled, no unknown keys


def test_none_ruleset():
    r = evaluate(None, EV, CTX)
    assert (r.decision, r.reason_codes, r.matched_rules) == ("APPROVE", ["NONE"], [])
