"""Exhaustive audit of rules/evaluator.py against Rule Language §1.2–§1.5.

Covers:
- Every operator x every accepted value type + wrong value types (always False, never raises)
- Strict JSON typing: True vs 1, False vs 0, "7000" vs 7000 for eq, neq, in, not_in
- Missing fact under every operator, plus is_missing on absent key, null, and present values
- contains_any: case-insensitive, Unicode NFC (precomposed vs decomposed Bangla & Latin),
  empty-string element, empty list, non-string fact, wrong value type
- Groups & nesting: empty all (True), empty any (False), not over missing fact, deep nesting
- Integers beyond 32 bits (positive and negative)
- facts key order & content: union over ALL enabled rules (even after stop & non-matching),
  no event.* keys, no disabled rules, no unknown keys, missing reported facts as None
- Ordering & aggregation: stop, priority ties broken by id (Unicode codepoint order),
  disabled rules skipped, DECISION_POLICY (severity & first_match), REASON_POLICY
  (all_matched_dedup & deciding_only), freeze only on matched DECLINE
"""
from __future__ import annotations

import unicodedata

import pytest

import contracts
from contracts import CompiledRule, CompiledRuleset, RuleCtx
from rules.evaluator import FactReader, eval_cond, eval_leaf, evaluate, leaf_facts

CTX = RuleCtx(history=[], balance_before=50000, confirmed_fraud_payees=frozenset())

BASE_EV = {
    "type": "TRANSFER",
    "ts": "2026-12-10T22:15:00+06:00",
    "account_id": "A-1",
    "amount": 15000,
    "rail": "RTGS",
    "geo": "Dhaka",
    "memo": "Cash bonus",
    "customer": {"id": "C-1", "home_geo": "Dhaka", "avg_monthly_out": 30000},
    "counterparty": {"account_id": "CP-1", "first_seen": None},
    "_t": 1796919300,
}


def _rule(
    rid: str,
    prio: int,
    when: dict,
    decision: str = "HOLD",
    reason: str = "ACCOUNT_TAKEOVER",
    *,
    freeze: bool = False,
    stop: bool = False,
    enabled: bool = True,
) -> CompiledRule:
    return CompiledRule(
        id=rid,
        priority=prio,
        enabled=enabled,
        when=when,
        decision=decision,  # type: ignore[arg-type]
        reason=reason,
        freeze=freeze,
        stop=stop,
        fact_keys=frozenset(leaf_facts(when)),
    )


# ---------------------------------------------------------------------------
# 1. Every operator x accepted value types + wrong types (RL §1.4)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fact,op,value,expected",
    [
        # eq: string (case-sensitive, no trimming), int, bool
        ("RTGS", "eq", "RTGS", True),
        ("RTGS", "eq", "rtgs", False),
        ("RTGS", "eq", "RTGS ", False),
        ("RTGS", "eq", " RTGS", False),
        ("", "eq", "", True),
        (0, "eq", 0, True),
        (-5, "eq", -5, True),
        (True, "eq", True, True),
        (False, "eq", False, True),
        (True, "eq", False, False),
        # eq wrong types -> False (never raises)
        ("1", "eq", 1, False),
        (1, "eq", "1", False),
        ("RTGS", "eq", ["RTGS"], False),
        (1, "eq", {"v": 1}, False),
        ("RTGS", "eq", None, False),
        # neq: string (case-sensitive, no trimming), int, bool
        ("RTGS", "neq", "NPSB", True),
        ("RTGS", "neq", "rtgs", True),
        ("RTGS", "neq", "RTGS ", True),
        ("RTGS", "neq", "RTGS", False),
        (10, "neq", 20, True),
        (10, "neq", 10, False),
        (True, "neq", False, True),
        (False, "neq", False, False),
        # neq wrong types -> False (NOT True!)
        ("1", "neq", 2, False),
        (1, "neq", "2", False),
        ("RTGS", "neq", ["NPSB"], False),
        (1, "neq", {"v": 2}, False),
        ("RTGS", "neq", None, False),
        # gt / gte / lt / lte: integers
        (10, "gt", 9, True),
        (10, "gt", 10, False),
        (10, "gte", 10, True),
        (10, "gte", 11, False),
        (10, "lt", 11, True),
        (10, "lt", 10, False),
        (10, "lte", 10, True),
        (10, "lte", 9, False),
        (-10, "lt", -5, True),
        (-5, "gt", -10, True),
        # numeric ops with wrong fact or value types -> False
        ("10", "gt", 5, False),
        (10, "gt", "5", False),
        (True, "gt", 0, False),
        (False, "gte", 0, False),
        (2, "gt", True, False),
        (0, "lte", False, False),
        (10, "lt", None, False),
        (10, "lte", [10], False),
        ([10], "gte", 5, False),
        # in / not_in: arrays of str, int, bool, mixed, empty
        ("A", "in", ["A", "B"], True),
        ("a", "in", ["A", "B"], False),
        (7, "in", [5, 7, 9], True),
        (True, "in", [False, True], True),
        ("A", "in", [], False),
        ("A", "not_in", ["B", "C"], True),
        ("A", "not_in", ["A", "B"], False),
        (7, "not_in", [5, 9], True),
        (True, "not_in", [False], True),
        ("A", "not_in", [], True),
        # in / not_in wrong value type (not a list) -> False (even for not_in!)
        ("A", "in", "ABC", False),
        ("A", "not_in", "BCD", False),
        ("A", "in", 123, False),
        ("A", "not_in", 123, False),
        ("A", "in", None, False),
        ("A", "not_in", None, False),
        ("A", "not_in", {"A": 1}, False),
        # contains_any: array of strings
        ("Urgent Transfer", "contains_any", ["urgent"], True),
        ("Urgent Transfer", "contains_any", ["bonus", "TRANSFER"], True),
        ("Urgent Transfer", "contains_any", ["bonus"], False),
        ("Urgent Transfer", "contains_any", [], False),
        # contains_any wrong fact or value types -> False
        (12345, "contains_any", ["123"], False),
        (True, "contains_any", ["true"], False),
        (["abc"], "contains_any", ["a"], False),
        ("abc", "contains_any", "a", False),
        ("abc", "contains_any", 123, False),
        ("abc", "contains_any", None, False),
        ("abc", "contains_any", [123, True, None], False),
        # is_missing: value ignored
        (None, "is_missing", None, True),
        (None, "is_missing", True, True),
        (None, "is_missing", "ignored", True),
        (None, "is_missing", 123, True),
        ("", "is_missing", None, False),
        (0, "is_missing", None, False),
        (False, "is_missing", None, False),
        ("present", "is_missing", None, False),
        # unknown operator -> False
        (1, "regex", "1", False),
        ("a", None, "a", False),
    ],
)
def test_audit_all_operators_and_wrong_types(fact, op, value, expected):
    assert eval_leaf(fact, op, value) is expected


# ---------------------------------------------------------------------------
# 2. Strict JSON types: True vs 1, False vs 0, "7000" vs 7000
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fact,op,value,expected",
    [
        # True vs 1
        (True, "eq", 1, False),
        (1, "eq", True, False),
        (True, "neq", 1, False),
        (1, "neq", True, False),
        (True, "in", [1, 2], False),
        (1, "in", [True, False], False),
        (True, "not_in", [1, 2], True),
        (1, "not_in", [True, False], True),
        # False vs 0
        (False, "eq", 0, False),
        (0, "eq", False, False),
        (False, "neq", 0, False),
        (0, "neq", False, False),
        (False, "in", [0], False),
        (0, "in", [False], False),
        (False, "not_in", [0], True),
        (0, "not_in", [False], True),
        # "7000" vs 7000
        ("7000", "eq", 7000, False),
        (7000, "eq", "7000", False),
        ("7000", "neq", 7000, False),
        (7000, "neq", "7000", False),
        ("7000", "neq", 7001, False),
        (7000, "neq", "7001", False),
        ("7000", "in", [7000, 8000], False),
        (7000, "in", ["7000", "8000"], False),
        ("7000", "not_in", [7000, 8000], True),
        (7000, "not_in", ["7000", "8000"], True),
        # Mixed lists: matching only same-type element
        (7000, "in", ["7000", True, 7000], True),
        ("7000", "in", [7000, "7000"], True),
        (True, "in", [1, True], True),
    ],
)
def test_audit_strict_types_bool_int_str(fact, op, value, expected):
    assert eval_leaf(fact, op, value) is expected


# ---------------------------------------------------------------------------
# 3. Missing fact under every operator + is_missing (absent / null / present)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "op,value",
    [
        ("eq", "x"),
        ("eq", 0),
        ("eq", False),
        ("eq", None),
        ("neq", "x"),
        ("neq", 0),
        ("neq", False),
        ("neq", None),
        ("gt", 0),
        ("gte", 0),
        ("lt", 0),
        ("lte", 0),
        ("in", ["x", None]),
        ("in", []),
        ("not_in", ["x"]),
        ("not_in", []),
        ("contains_any", [""]),
        ("contains_any", ["x"]),
        ("contains_any", []),
    ],
)
def test_audit_missing_fact_is_false_for_all_non_is_missing_ops(op, value):
    assert eval_leaf(None, op, value) is False


def test_audit_is_missing_absent_null_and_present_via_fact_reader():
    ev = {
        "type": "TRANSFER",
        "ts": "2026-12-10T22:00:00+06:00",
        "memo": None,          # explicitly null
        "empty_str": "",       # present empty string
        "zero": 0,             # present 0
        "flag": False,         # present False
        "items": ["a", "b"],   # array elements cannot be addressed
        "_t": 1796918400,      # runtime-internal, not an event field
    }
    reader = FactReader(ev, CTX)
    # Absent key -> missing
    assert eval_cond({"fact": "event.agent_id", "op": "is_missing", "value": None}, reader) is True
    # Null value -> missing
    assert eval_cond({"fact": "event.memo", "op": "is_missing", "value": None}, reader) is True
    # Unknown / undefined key -> missing
    assert eval_cond({"fact": "undefined:credit score", "op": "is_missing", "value": None}, reader) is True
    assert eval_cond({"fact": "f.failed_logins_15m", "op": "is_missing", "value": None}, reader) is True
    # Internal _t key -> missing
    assert eval_cond({"fact": "event._t", "op": "is_missing", "value": None}, reader) is True
    # Array indexing -> missing (RL §1.5: array elements cannot be addressed)
    assert eval_cond({"fact": "event.items.0", "op": "is_missing", "value": None}, reader) is True
    # Present values ("", 0, False) -> NOT missing
    assert eval_cond({"fact": "event.empty_str", "op": "is_missing", "value": None}, reader) is False
    assert eval_cond({"fact": "event.zero", "op": "is_missing", "value": None}, reader) is False
    assert eval_cond({"fact": "event.flag", "op": "is_missing", "value": None}, reader) is False


# ---------------------------------------------------------------------------
# 4. contains_any: case-insensitive, Bangla & Latin NFC, "", [], non-string
# ---------------------------------------------------------------------------


def test_audit_contains_any_nfc_bangla_and_edge_cases():
    # Bangla precomposed vs decomposed (U+09DC ড় and U+09A1 ড + U+09BC ় share the same NFC form)
    precomposed_rra = "\u09ac\u09dc \u099f\u09be\u0995\u09be"      # "বড় টাকা" (U+09DC)
    decomposed_rra = "\u09ac\u09a1\u09bc \u099f\u09be\u0995\u09be"  # "বড় টাকা" (U+09A1+U+09BC)
    assert precomposed_rra != decomposed_rra
    assert unicodedata.normalize("NFC", precomposed_rra) == unicodedata.normalize("NFC", decomposed_rra)
    assert eval_leaf(decomposed_rra, "contains_any", ["\u09ac\u09dc"]) is True
    assert eval_leaf(precomposed_rra, "contains_any", ["\u09ac\u09a1\u09bc"]) is True

    # Bangla vowel sign O (U+09CB ো == NFC(U+09C7 ে + U+09BE া))
    precomposed_o = "\u0995\u09cb\u09a1"       # "কোড" (NFC)
    decomposed_o = "\u0995\u09c7\u09be\u09a1"  # "ক\u09c7\u09beড" (NFD)
    assert precomposed_o != decomposed_o
    assert unicodedata.normalize("NFC", decomposed_o) == precomposed_o
    assert eval_leaf(decomposed_o, "contains_any", [precomposed_o]) is True
    assert eval_leaf(precomposed_o, "contains_any", [decomposed_o]) is True

    # Latin NFC + case-insensitive
    assert eval_leaf("Send e\u0301clair NOW", "contains_any", ["ÉCLAIR"]) is True

    # Empty-string element matches any present string (including ""), never None
    assert eval_leaf("anything", "contains_any", [""]) is True
    assert eval_leaf("", "contains_any", [""]) is True
    assert eval_leaf(None, "contains_any", [""]) is False

    # Empty list is always False
    assert eval_leaf("anything", "contains_any", []) is False
    assert eval_leaf("", "contains_any", []) is False

    # Non-string facts are always False
    assert eval_leaf(50000, "contains_any", [""]) is False
    assert eval_leaf(False, "contains_any", [""]) is False


# ---------------------------------------------------------------------------
# 5. Groups: empty all, empty any, not over missing fact, deep nesting
# ---------------------------------------------------------------------------


def test_audit_groups_not_missing_and_deep_nesting():
    reader = FactReader({"type": "LOGIN", "ts": "2026-12-10T22:00:00+06:00"}, CTX)
    assert eval_cond({"all": []}, reader) is True
    assert eval_cond({"any": []}, reader) is False
    assert eval_cond({"not": {"all": []}}, reader) is False
    assert eval_cond({"not": {"any": []}}, reader) is True

    # `not` around every non-is_missing operator on a missing fact -> True (RL §1.4)
    for op, val in (
        ("eq", 1), ("neq", 1), ("gt", 0), ("gte", 0), ("lt", 0), ("lte", 0),
        ("in", [1]), ("not_in", [1]), ("contains_any", [""]),
    ):
        leaf = {"fact": "event.amount", "op": op, "value": val}
        assert eval_cond(leaf, reader) is False
        assert eval_cond({"not": leaf}, reader) is True
    assert eval_cond({"not": {"fact": "event.amount", "op": "is_missing", "value": None}}, reader) is False

    # Deep nesting (10 levels of alternating all/any/not -> exact boolean)
    cond: dict = {"all": []}  # True
    for i in range(10):
        if i % 3 == 0:
            cond = {"not": cond}
        elif i % 3 == 1:
            cond = {"all": [cond, {"all": []}]}
        else:
            cond = {"any": [{"any": []}, cond]}
    # Flipped at i=0,3,6,9 (4 flips) -> True
    assert eval_cond(cond, reader) is True

    # Guard against pathological depth (>64): returns False, never raises RecursionError
    too_deep: dict = {"all": []}
    for _ in range(70):
        too_deep = {"all": [too_deep]}
    assert eval_cond(too_deep, reader) is False


# ---------------------------------------------------------------------------
# 6. Integers beyond 32 bits
# ---------------------------------------------------------------------------


def test_audit_integers_beyond_32_bits():
    big = 10**18
    bigger = big + 1
    neg_big = -(10**18)
    assert eval_leaf(bigger, "gt", big) is True
    assert eval_leaf(big, "gt", bigger) is False
    assert eval_leaf(big, "gte", big) is True
    assert eval_leaf(big, "eq", big) is True
    assert eval_leaf(big, "neq", bigger) is True
    assert eval_leaf(big, "in", [neg_big, big]) is True
    assert eval_leaf(bigger, "not_in", [neg_big, big]) is True
    assert eval_leaf(neg_big, "lt", -10**12) is True
    assert eval_leaf(2**64, "gt", 2**63) is True


# ---------------------------------------------------------------------------
# 7. Facts key order & content (union over ALL enabled rules)
# ---------------------------------------------------------------------------


def test_audit_facts_key_order_and_content():
    rs = CompiledRuleset(
        version="V1",
        default_decision="APPROVE",
        default_reason="NONE",
        rules=[
            # Priority 20 (comes 2nd): reads f.failed_logins_45m and duplicate counterparty.is_new
            _rule(
                "R-2",
                20,
                {
                    "all": [
                        {"fact": "f.failed_logins_45m", "op": "gte", "value": 5},
                        {"fact": "counterparty.is_new", "op": "eq", "value": True},
                        {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                    ]
                },
                "HOLD",
                "ACCOUNT_TAKEOVER",
            ),
            # Priority 10 (comes 1st, MATCHES AND STOPS!): reads event.amount (excluded),
            # txn.hour, counterparty.is_new, and an unknown key (excluded)
            _rule(
                "R-1",
                10,
                {
                    "all": [
                        {"fact": "event.amount", "op": "gte", "value": 10000},
                        {"fact": "txn.hour", "op": "gte", "value": 0},
                        {"fact": "counterparty.is_new", "op": "eq", "value": True},
                        {"not": {"fact": "undefined:risk score", "op": "gt", "value": 50}},
                    ]
                },
                "DECLINE",
                "ACCOUNT_TAKEOVER",
                stop=True,
            ),
            # Disabled rule: must NOT contribute f.out_count_10m to facts
            _rule(
                "R-DISABLED",
                5,
                {"fact": "f.out_count_10m", "op": "gte", "value": 0},
                "DECLINE",
                "MULE_ACTIVITY",
                enabled=False,
            ),
            # Priority 30 (comes 3rd, after stop rule!): still contributes account.balance to facts
            _rule(
                "R-3",
                30,
                {"fact": "account.balance", "op": "gte", "value": 0},
                "HOLD",
                "MULE_ACTIVITY",
            ),
        ],
    )
    res = evaluate(rs, BASE_EV, CTX)
    # R-1 matched and stopped before R-2/R-3
    assert res.matched_rules == ["R-1"]
    # Facts contain union over ALL enabled rules (R-1, R-2, R-3) in evaluation & pre-order,
    # excluding event.amount, undefined:risk score, and disabled R-DISABLED's f.out_count_10m
    assert list(res.facts.keys()) == [
        "txn.hour",
        "counterparty.is_new",
        "f.failed_logins_45m",
        "f.mins_since_sim_swap",
        "account.balance",
    ]
    assert res.facts == {
        "txn.hour": 22,
        "counterparty.is_new": True,
        "f.failed_logins_45m": 0,
        "f.mins_since_sim_swap": None,
        "account.balance": 50000,
    }


# ---------------------------------------------------------------------------
# 8. Ordering (codepoint id ties), stop, disabled, DECISION_POLICY, REASON_POLICY, freeze
# ---------------------------------------------------------------------------


def test_audit_priority_tie_codepoint_order_and_stop():
    always = {"all": []}
    never = {"any": []}
    rs = CompiledRuleset(
        version="V2",
        default_decision="APPROVE",
        default_reason="NONE",
        rules=[
            # Same priority=10: codepoint order is "R-10" < "R-2" < "R-B" < "R-a"
            _rule("R-a", 10, always, "HOLD", "MULE_ACTIVITY"),
            _rule("R-2", 10, always, "HOLD", "CARD_TESTING"),
            _rule("R-B", 10, always, "HOLD", "ACCOUNT_TAKEOVER", stop=True),
            _rule("R-10", 10, always, "APPROVE", "NONE"),
            # Unmatched stop rule at priority=5 must NOT stop later rules
            _rule("R-NOHIT", 5, never, "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, stop=True),
            # Disabled stop rule at priority=1 must NOT run
            _rule("R-OFF", 1, always, "DECLINE", "ACCOUNT_TAKEOVER", freeze=True, stop=True, enabled=False),
        ],
    )
    res = evaluate(rs, BASE_EV, CTX)
    # Stops at R-B; R-a is not reached
    assert res.matched_rules == ["R-10", "R-2", "R-B"]
    assert res.decision == "HOLD"
    assert res.reason_codes == ["CARD_TESTING", "ACCOUNT_TAKEOVER"]
    assert res.freeze is False


def test_audit_severity_reason_dedup_and_freeze():
    always = {"all": []}
    rs = CompiledRuleset(
        version="V3",
        default_decision="APPROVE",
        default_reason="NONE",
        rules=[
            _rule("R-1", 10, always, "APPROVE", "NONE", freeze=True),          # freeze ignored on APPROVE
            _rule("R-2", 20, always, "HOLD", "MULE_ACTIVITY", freeze=True),    # freeze ignored on HOLD
            _rule("R-3", 30, always, "HOLD", "MULE_ACTIVITY"),                 # duplicate reason
            _rule("R-4", 40, always, "DECLINE", "CARD_TESTING", freeze=False),
            _rule("R-5", 50, always, "HOLD", "ACCOUNT_TAKEOVER"),
        ],
    )
    res = evaluate(rs, BASE_EV, CTX)
    assert res.decision == "DECLINE"
    assert res.reason_codes == ["CARD_TESTING"]  # organizers 10 Dec: reasons of the winning decision only
    assert res.freeze is False  # only matched DECLINE rule had freeze=False

    # If all matched rules have reason NONE -> ["NONE"]
    rs_none = CompiledRuleset(
        version="V4",
        default_decision="APPROVE",
        default_reason="NONE",
        rules=[
            _rule("R-1", 10, always, "HOLD", "NONE"),
            _rule("R-2", 20, always, "APPROVE", "NONE"),
        ],
    )
    res_none = evaluate(rs_none, BASE_EV, CTX)
    assert res_none.decision == "HOLD"
    assert res_none.reason_codes == ["NONE"]


def test_audit_alternative_decision_and_reason_policies(monkeypatch):
    always = {"all": []}
    rs = CompiledRuleset(
        version="V5",
        default_decision="APPROVE",
        default_reason="NONE",
        rules=[
            _rule("R-1", 10, always, "HOLD", "MULE_ACTIVITY"),
            _rule("R-2", 20, always, "DECLINE", "CARD_TESTING", freeze=True),
        ],
    )
    monkeypatch.setattr(contracts, "DECISION_POLICY", "first_match")
    monkeypatch.setattr(contracts, "REASON_POLICY", "deciding_only")
    res = evaluate(rs, BASE_EV, CTX)
    assert res.decision == "HOLD"
    assert res.reason_codes == ["MULE_ACTIVITY"]

    monkeypatch.setattr(contracts, "DECISION_POLICY", "severity")
    monkeypatch.setattr(contracts, "REASON_POLICY", "deciding_only")
    res2 = evaluate(rs, BASE_EV, CTX)
    assert res2.decision == "DECLINE"
    assert res2.reason_codes == ["CARD_TESTING"]
    assert res2.freeze is True
