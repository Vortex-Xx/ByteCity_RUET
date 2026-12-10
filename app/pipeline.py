"""Processes one in-order event for a session (Problem Statement 10). Owned by Dev 1.

Called only by the sequencer, strictly in seq order, one event at a time per session.
Returns (http_status, body). The caller stores it under the seq.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from app import explain, rules_adapter
from app.session import Session
from contracts import MONEY_IN, MONEY_OUT, CompiledRuleset, Event, RuleCtx

log = logging.getLogger("nightwatch.pipeline")

COMPILATION_FAILED = (422, {"error": "COMPILATION_FAILED"})


def ack() -> dict[str, Any]:
    return {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


async def process(s: Session, ev: Event, compiled: "asyncio.Future | None") -> tuple[int, dict]:
    t = ev["type"]
    if t in MONEY_IN or t in MONEY_OUT:
        body = _money(s, ev)
        s.record(ev, body["decision"])
        return 200, body
    if t in ("SESSION_START", "RULES_UPDATE"):
        rs = await compiled if compiled is not None else None
        s.record(ev, None)
        s.rules_gen += 1
        if rs is None or rules_adapter.incomplete(rs):
            _schedule_repair(s, ev, rs)
        if rs is None:
            return COMPILATION_FAILED  # SESSION_START: ruleset stays None; UPDATE: previous stays
        s.ruleset = rs
        return 200, ack()
    if t == "ANALYST_VERDICT":
        _verdict(s, ev)
    elif t == "SESSION_END":
        s.ended = True
    s.record(ev, None)
    return 200, ack()


def _schedule_repair(s: Session, ev: Event, rs: CompiledRuleset | None) -> None:
    """A ruleset that missed the deadline (Groq free-tier rate limits) keeps compiling in the
    background; later events of this night use the repaired rules, as long as no newer
    ruleset has arrived. Better than leaving failed rules dead for the whole night."""
    raw = ev["config"]["rules"] if ev["type"] == "SESSION_START" else ev["rules"]
    gen = s.rules_gen

    def apply(new_rs: CompiledRuleset) -> bool:
        if s.ended or s.rules_gen != gen:
            return False
        s.ruleset = new_rs
        log.info('{"session":"%s","seq":%d,"ruleset_repaired":"%s"}', s.session_id, ev["seq"], new_rs.version)
        return True

    s.repair_task = asyncio.ensure_future(rules_adapter.repair(raw, rs, apply))


def _live_ruleset(s: Session) -> CompiledRuleset:
    return s.ruleset if s.ruleset is not None else rules_adapter.empty_ruleset(s.raw_default)


def _money(s: Session, ev: Event) -> dict[str, Any]:
    acct, amount, seq = ev["account_id"], ev["amount"], ev["seq"]

    # 1. money coming in: always credited, even into a frozen account
    if ev["type"] in MONEY_IN:
        s.credit(acct, amount)
        bal = s.available(acct)
        return _body("APPROVE", ["NONE"], [], [], bal, None, explain.money_in(ev, bal))

    # 2. frozen account
    if acct in s.frozen:
        bal = s.available(acct)
        return _body("DECLINE", ["ACCOUNT_FROZEN"], [], [], bal, None, explain.frozen(ev))

    # 3. funds
    available = s.available(acct)
    if available < amount:
        return _body("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], available, None,
                     explain.insufficient(ev, available))

    # 4. rule engine
    ctx = RuleCtx(
        history=list(s.history),
        balance_before=available,
        confirmed_fraud_payees=frozenset(s.confirmed_fraud),
    )
    r = rules_adapter.evaluate_safe(_live_ruleset(s), ev, ctx)
    decision = r.decision
    reasons = list(r.reason_codes)
    matched = list(r.matched_rules)

    # 5. hold capacity (a HOLD turned into APPROVE does not use capacity)
    capacity_exceeded = False
    if decision == "HOLD":
        if s.capacity_left(ev):
            s.use_capacity(ev)
        else:
            decision, reasons, capacity_exceeded = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"], True

    # 6. freeze
    actions: list[dict] = []
    froze = None
    if decision == "DECLINE" and r.freeze:
        actions = [{"type": "FREEZE", "account_id": acct}]
        s.frozen.add(acct)
        froze = acct

    # 7. apply the money effect
    internal_to = (ev["counterparty"]["account_id"]
                   if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL" else None)
    if decision == "APPROVE":
        s.debit(acct, amount)
        if internal_to is not None:
            s.credit(internal_to, amount)
    elif decision == "HOLD":
        s.reserve(seq, acct, amount, internal_to)

    bal = s.available(acct)
    facts = dict(r.facts)
    # rules whose decision won (organizers, 10 Dec); the trace may be empty (stub)
    deciding = [t["id"] for t in r.trace
                if t.get("matched") and t.get("decision") == r.decision and t.get("id") in matched]
    text = explain.ruled(decision, reasons, matched, facts, capacity_exceeded, froze,
                         deciding or None)
    return _body(decision, reasons, matched, actions, bal, facts, text)


def _body(decision: str, reasons: list[str], matched: list[str], actions: list[dict],
          balance_after: int, facts: dict | None, explanation: str) -> dict[str, Any]:
    body: dict[str, Any] = {
        "decision": decision,
        "reason_codes": reasons,
        "matched_rules": matched,
        "actions": actions,
        "balance_after": balance_after,
    }
    if facts is not None:  # only responses that reached the rule engine carry facts
        body["facts"] = facts
    body["explanation"] = explanation
    return body


def _verdict(s: Session, ev: Event) -> None:
    """Problem Statement 10.4."""
    ref = ev["ref_seq"]
    hold = s.holds.get(ref)
    if hold is not None and hold.open and s.decisions.get(ref) == "HOLD":
        if ev["verdict"] == "FRAUD":
            s.release(ref)
        else:
            s.capture(ref)
    if ev["verdict"] == "FRAUD":
        ref_ev = s.processed.get(ref)
        if ref_ev is not None and ref_ev["type"] == "TRANSFER":
            s.confirmed_fraud.add(ref_ev["counterparty"]["account_id"])
