"""Verifier checks from Antigravity's live report (CORPUS_REPORT.md section 5)."""
import asyncio
import json

import pytest

import rules.compiler as comp
from rules.compiler.verify import SOFT, check_leaf, verify


def test_eq_neq_null_rejected():  # was xfail_verify_eq_null.py
    for op in ("eq", "neq"):
        p = check_leaf({"fact": "event.counterparty.first_seen", "op": op, "value": None})
        assert p and "is_missing" in p[0]
    assert check_leaf({"fact": "event.counterparty.first_seen", "op": "is_missing", "value": None}) == []


def test_unknown_feature_is_soft_with_same_window_hint():
    text = "If the largest earlier card amount in the 45 minutes before this event is 5000 or more, hold it for the analysts as card testing and keep checking the rest."
    when = {"fact": "f.card_max_45m", "op": "gte", "value": 5000}
    assert verify(text, when) == []  # not a hard rejection: RL allows unknown names
    soft = verify(text, when, soft=True)
    assert len(soft) == 1 and soft[0].startswith(SOFT) and "f.cash_max_45m" in soft[0]


def test_undefined_name_cannot_hide_a_number():
    text = "If the amount is at least 200 percent of their average monthly outgoing amount, hold it for the analysts as mule activity and keep checking the rest."
    when = {"fact": "undefined:amount is at least 200 percent of average", "op": "eq", "value": True}
    assert any("200" in p for p in verify(text, when))
    good = {"fact": "txn.amount_pct_of_monthly_avg", "op": "gte", "value": 200}
    assert verify(text, good, soft=True) == []


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(comp, "CACHE", comp.CompileCache(None))
    monkeypatch.setattr(comp, "MODEL_B", None)
    comp._INFLIGHT.clear()


TEXT = "If the largest earlier card amount in the 45 minutes before this event is 5000 or more, hold it for the analysts as card testing and keep checking the rest."
BAD = {"fact": "f.card_max_45m", "op": "gte", "value": 5000}
GOOD = {"fact": "f.cash_max_45m", "op": "gte", "value": 5000}


def scripted(monkeypatch, answers):
    calls = []

    async def ask(text, feedback=None):
        calls.append(feedback)
        return json.dumps({"when": answers[len(calls) - 1]})

    monkeypatch.setattr(comp, "ASK", ask)
    return calls


def test_soft_check_corrected_on_retry(fresh, monkeypatch):
    calls = scripted(monkeypatch, [BAD, GOOD])
    p = asyncio.run(comp.compile_text(TEXT))
    assert p["when"] == GOOD and p["verified"] and len(calls) == 2
    assert any(f.startswith(SOFT) for f in calls[1])


def test_soft_check_confirmed_once_is_accepted(fresh, monkeypatch):
    calls = scripted(monkeypatch, [BAD, BAD, BAD])
    p = asyncio.run(comp.compile_text(TEXT))
    assert p["when"] == BAD and p["verified"] and len(calls) == 2  # one double-check only
