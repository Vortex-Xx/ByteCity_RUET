"""Human-readable explanation for money events (Problem Statement 8.2). Not scored, but must be
faithful: it is rendered only from what actually produced the decision."""
from __future__ import annotations

import json
from typing import Any


def _v(x: Any) -> str:
    return json.dumps(x, ensure_ascii=False)


def _facts(facts: dict[str, Any] | None) -> str:
    if not facts:
        return ""
    return "; facts: " + ", ".join(f"{k}={_v(v)}" for k, v in facts.items())


def money_in(ev: dict, balance_after: int) -> str:
    return (f"APPROVE: incoming {ev['type']} of {ev['amount']} credited to {ev['account_id']} "
            f"(NONE); balance {balance_after}.")


def frozen(ev: dict) -> str:
    return f"DECLINE: account {ev['account_id']} is frozen (ACCOUNT_FROZEN)."


def insufficient(ev: dict, available: int) -> str:
    return (f"DECLINE: available balance {available} is lower than amount {ev['amount']} "
            f"(INSUFFICIENT_FUNDS).")


def ruled(decision: str, reason_codes: list[str], matched: list[str],
          facts: dict[str, Any], capacity_exceeded: bool, froze: str | None,
          deciding: list[str] | None = None) -> str:
    reasons = ", ".join(reason_codes)
    by = deciding or matched
    others = [m for m in matched if m not in by]
    also = f"; also matched {', '.join(others)}" if others else ""
    if capacity_exceeded:
        head = (f"APPROVE: rules said HOLD by {', '.join(by)} but this hour's analyst "
                f"capacity is used up ({reasons})")
    elif matched:
        head = f"{decision} by {', '.join(by)} ({reasons}){also}"
    else:
        head = f"{decision} by default, no rule matched ({reasons})"
    tail = f"; account {froze} frozen" if froze else ""
    return head + _facts(facts) + tail + "."
