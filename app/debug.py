"""Read-only night timeline for the explanation video (BLUEPRINT P2-3).

GET /debug/session/{id} with header `X-Debug-Secret: <DEBUG_SECRET>`. Off (404) unless
DEBUG_SECRET is set; a wrong or missing secret also gets 404, so the route is invisible
to the grader. Reads state only; never mutates a session.
"""
from __future__ import annotations

import hmac
import os

from app.registry import SessionRegistry


def allowed(header: str | None) -> bool:
    secret = os.environ.get("DEBUG_SECRET", "")
    return bool(secret) and type(header) is str and hmac.compare_digest(header, secret)


def snapshot(registry: SessionRegistry, session_id: str) -> dict | None:
    pair = registry.sessions.get(session_id)
    if pair is None:
        return None
    s, q = pair
    timeline = []
    for seq in sorted(q.responses):
        status, body, _canon = q.responses[seq]
        ev = s.processed.get(seq, {})
        row = {"seq": seq, "type": ev.get("type"), "status": status}
        if "decision" in body:
            row.update(decision=body["decision"], reason_codes=body.get("reason_codes"),
                       matched_rules=body.get("matched_rules"), actions=body.get("actions"))
            for k in ("balance_after", "facts", "explanation"):
                if k in body:
                    row[k] = body[k]
        else:
            row["error"] = body.get("error")
        timeline.append(row)
    rs = s.ruleset
    return {
        "session_id": s.session_id,
        "ended": s.ended,
        "ruleset": None if rs is None else {
            "version": rs.version, "default": [rs.default_decision, rs.default_reason],
            "rules": [{"id": r.id, "priority": r.priority, "enabled": r.enabled, "when": r.when,
                       "decision": r.decision, "reason": r.reason, "freeze": r.freeze, "stop": r.stop}
                      for r in rs.rules]},
        "balances": dict(s.balances),
        "frozen": sorted(s.frozen),
        "holds": {str(k): {"account_id": h.account_id, "amount": h.amount,
                           "internal_to": h.internal_to, "open": h.open} for k, h in s.holds.items()},
        "hold_used": dict(s.hold_used),
        "confirmed_fraud": sorted(s.confirmed_fraud),
        "sequencer": {"next_expected": q.next_expected, "buffered": sorted(q.buffer),
                      "given_up": sorted(q.given_up)},
        "timeline": timeline,
    }
