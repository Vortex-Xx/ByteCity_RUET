"""Night 0 through the rules package with a scripted LLM (no network)."""
import asyncio
import json
import pathlib

import pytest

import rules.compiler as comp
from contracts import CompilationError, RuleCtx
from rules import evaluate
from rules.compiler.outcome import extract_outcome
from rules.compiler.verify import verify

ROOT = pathlib.Path(__file__).resolve().parents[2]
NIGHT0 = json.loads((ROOT / "fixtures" / "Night_Watch_Night_0.json").read_text(encoding="utf-8"))
EVENTS = {d["event"]["seq"]: d["event"] for d in NIGHT0["deliveries"]}

ATO02 = {"all": [{"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
                 {"fact": "counterparty.is_new", "op": "eq", "value": True},
                 {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                          {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]}
ATO03 = {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
                 {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}


def scripted(answers):
    calls = []

    async def ask(text, feedback=None):
        calls.append((text, feedback))
        for needle, when in answers:
            if needle in text:
                return json.dumps({"when": when, "decision": "APPROVE", "reason": "NONE", "freeze": False, "stop": False})
        return "sorry"

    return ask, calls


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(comp, "CACHE", comp.CompileCache(None))
    comp._INFLIGHT.clear()


def test_outcomes_from_text():
    r2 = EVENTS[5]["rules"]["rules"]
    assert extract_outcome(r2[0]["text"]) == {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": True}
    assert extract_outcome(r2[1]["text"]) == {"decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False, "stop": False}
    assert extract_outcome(EVENTS[1]["config"]["rules"]["rules"][0]["text"])["stop"] is True


def test_verifier_accepts_official_and_catches_perturbation():
    text = EVENTS[5]["rules"]["rules"][0]["text"]
    assert verify(text, ATO02) == []
    bad = json.loads(json.dumps(ATO02).replace("50000", "5000"))
    assert any("5000" in p for p in verify(text, bad))
    bad2 = json.loads(json.dumps(ATO02).replace("f.out_count_10m", "f.out_count_15m"))
    assert any("10" in p for p in verify(text, bad2))


def test_night0_seq6_end_to_end(monkeypatch):
    ask, calls = scripted([("failed to log in", ATO03), ("SIM swap was", ATO02)])
    monkeypatch.setattr(comp, "ASK", ask)
    rs = asyncio.run(comp.compile_ruleset(EVENTS[5]["rules"]))
    hist = [EVENTS[s] for s in (1, 2, 3, 4, 5)]
    res = evaluate(rs, EVENTS[6], RuleCtx(hist, 80000, frozenset()))
    exp = next(d["body"] for d in NIGHT0["deliveries"] if d["event"]["seq"] == 6)
    assert res.decision == exp["decision"]
    assert res.reason_codes == exp["reason_codes"]
    assert res.matched_rules == exp["matched_rules"]
    assert res.freeze is False
    assert res.facts == exp["facts"]
    assert list(res.facts) == list(exp["facts"])  # same key order as the reference


def test_retry_with_feedback_then_cache(monkeypatch):
    replies = iter([json.dumps({"when": {"fact": "f.failed_logins_45m", "op": "gte", "value": 3}}),
                    json.dumps({"when": ATO03})])

    async def ask(text, feedback=None):
        ask.n += 1
        return next(replies)
    ask.n = 0
    monkeypatch.setattr(comp, "ASK", ask)
    text = EVENTS[5]["rules"]["rules"][1]["text"]
    parts = asyncio.run(comp.compile_text(text))
    assert parts["when"] == ATO03 and parts["verified"] and ask.n == 2
    asyncio.run(comp.compile_text(text))
    assert ask.n == 2  # cache hit


def test_partial_failure_and_total_failure(monkeypatch):
    ask, _ = scripted([("failed to log in", ATO03)])
    monkeypatch.setattr(comp, "ASK", ask)
    rs = asyncio.run(comp.compile_ruleset(EVENTS[5]["rules"]))
    by_id = {r.id: r for r in rs.rules}
    assert by_id["R-ATO-02"].when == {"any": []}  # failed rule never matches
    assert by_id["R-ATO-03"].decision == "HOLD"
    with pytest.raises(CompilationError):
        asyncio.run(comp.compile_ruleset(EVENTS[1]["config"]["rules"]))
