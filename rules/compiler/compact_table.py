"""A compact keyword table for the compiler prompt, generated from the feature registry.

The full Rule Language text (rule_language.txt) is about 9K tokens per call. Groq's free tier
limits tokens per minute and per day, so by default the prompt carries this table instead
(about a third of the size). The rules of how the desk speaks are already in prompt.md.
Generated from rules/keywords.py, so it can never disagree with what the evaluator computes.
"""
from __future__ import annotations

import re

from .. import keywords as K

_TYPE_NAMES = {
    "TRANSFER": "transfers", "MFS_CASHOUT": "MFS cash-outs", "CARD_TXN": "card payments",
    "BILL_PAY": "bill payments", "LOGIN": "logins", "SIM_SWAP": "SIM swaps",
    "DEVICE_CHANGE": "device changes", "PASSWORD_RESET": "password resets",
}
_ORDER = ["TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "LOGIN", "SIM_SWAP",
          "DEVICE_CHANGE", "PASSWORD_RESET"]
_KEYS = {
    K.ACC: "same account (account_id)", K.CUST: "same customer (customer.id)",
    K.CARD: "same card (card_id)", K.DEV: "same device (device_id)",
    K.CP: "same payee account (counterparty.account_id)",
}
_FILTERS = {
    K._fail: "whose success is false",
    K._ok: "whose success is true",
    K._amt_gte_10000: "whose amount is at least 10000",
    K._amt_lte_100: "whose amount is at most 100",
    K._first_seen_missing: "whose counterparty.first_seen is missing or null",
}


def _types(f: K.Feature) -> str:
    if f.types == K.OUT_TYPES:  # the desk always says these with their four kinds
        return "outgoing payments (transfers, MFS cash-outs, card payments or bill payments)"
    return " or ".join(_TYPE_NAMES[t] for t in _ORDER if t in f.types)


def _line(f: K.Feature) -> str:
    who = f"earlier {_types(f)} of the {_KEYS[f.key]}"
    if f.filter is not None:
        who += " " + _FILTERS[f.filter]
    win = f", in the {f.window} min before this event" if f.window else ""
    cur = "; current event also counts" if f.include_current else ""
    empty = "0 if none" if f.empty_zero else "missing if none"
    if f.kind == "count":
        body = f"number of {who}{win}"
    elif f.kind == "distinct":
        body = f"number of different {f.value} among {who}{win}"
    elif f.kind == "sum":
        body = f"sum of amount over {who}{win}"
    elif f.kind == "max":
        body = f"largest amount among {who}{win}"
    elif f.kind == "latest":
        body = f"{f.value} of the latest {who}"
    elif f.kind == "mins_since":
        body = f"whole minutes since the latest {who}"
    else:  # pragma: no cover - registry only has the kinds above
        raise ValueError(f.kind)
    return f"{f.name}: {body}{cur}; {empty}"


_BUILTINS = """account.balance: what the customer could still spend from account_id just before this event (money-out)
txn.hour: hour on a Dhaka clock when the event happened, 0-23 (money-out)
txn.geo_is_home: geo is exactly customer.home_geo (money-out events with a geo)
txn.amount_pct_of_monthly_avg: floor(amount x 100 / max(1, avg_monthly_out)) (money-out)
counterparty.is_new: transfer to a payee this customer never paid before (first_seen is null) (transfers)
counterparty.first_seen_days: days ago, Dhaka calendar, the customer first paid this payee; missing if never (transfers)
counterparty.confirmed_fraud: analysts confirmed this payee as a fraudster (transfers)
counterparty.mins_since_beneficiary_add: whole minutes since this customer last added this payee as a beneficiary; missing if never (transfers)"""

_EVENT_NOTES = {
    "event.type": "event type", "event.amount": "amount in Taka",
    "event.customer.segment": "STUDENT|SALARIED|BUSINESS|ELDERLY|EXPAT_FAMILY|GENERAL",
    "event.customer.age_band": "18-25|26-35|36-45|46-59|60+",
    "event.geo": "where the event was made", "event.rail": "NPSB|BEFTN|RTGS|INTERNAL",
    "event.entry_mode": "ONLINE|POS", "event.success": "login worked (boolean)",
    "event.method": "password reset method, e.g. SMS_OTP", "event.verdict": "FRAUD|LEGIT",
    "event.counterparty.first_seen": "date first paid, or null",
    "event.memo": "free text, may be missing",
}


# Words that show a rule text is about an event type. A feature is offered to the model only
# if the text mentions one of its event types (fewer tokens per call on Groq's 8K tokens/min
# free tier). The compiler's retry sends the full table, so a wrong guess here costs one
# retry, not a wrong rule.
_TOPICS = {
    "LOGIN": r"log ?in|login",
    "SIM_SWAP": r"\bsim\b",
    "DEVICE_CHANGE": r"device",
    "PASSWORD_RESET": r"password|reset",
    "CARD_TXN": r"card",
    "MFS_CASHOUT": r"cash-? ?out|\bmfs\b|agent",
    "BILL_PAY": r"\bbill",
    "TRANSFER": r"transfer|payee|sender|sent|send|memo|paid",
}


def relevant_types(text: str) -> set[str]:
    low = text.lower()
    found = {t for t, rx in _TOPICS.items() if re.search(rx, low)}
    if "outgoing" in low:
        found |= set(K.OUT_TYPES)
    return found


def table(text: str | None = None) -> str:
    """The keyword table; with `text`, only the features whose event types the text mentions."""
    feats_all = list(K.FEATURES.values())
    if text is not None:
        topics = relevant_types(text)
        feats_all = [f for f in feats_all if f.types & topics]
    events ="\n".join(f"{k}: {_EVENT_NOTES[k]}" if k in _EVENT_NOTES else k for k in K.EVENT_FIELDS)
    feats = "\n".join(_line(f) for f in feats_all) or "(none relevant to this text)"
    return (
        "Facts are missing when absent, null, or not applicable to the event; anything not in this table is missing.\n"
        "Windows include both ends [t-W, t]. 'Earlier' = already processed tonight.\n\n"
        "EVENT FIELDS (current event; any event.<path> is allowed):\n" + events
        + "\n\nBUILT-IN FACTS:\n" + _BUILTINS
        + "\n\nFEATURES (only these exist; use the one whose meaning, key, filter, window and current-event rule all fit):\n"
        + feats
    )
