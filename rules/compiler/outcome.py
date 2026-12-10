"""Deterministic outcome extraction (RL §1.7: the outcome words are fixed).

Decision, reason, freeze and stop come from the text, not from the LLM.
Each returns None when the text is ambiguous, so the caller can fall back.
"""
from __future__ import annotations

import re

QUOTED = re.compile(r'"[^"]*"|“[^”]*”')

_DECISION = {
    "APPROVE": re.compile(r"\bapprov(?:e|es|ed|ing)\b"),
    "HOLD": re.compile(r"\b(?:hold|holds|holding)\b(?!er)"),
    "DECLINE": re.compile(r"\bdeclin(?:e|es|ed|ing)\b"),
}
_REASON = {
    "ACCOUNT_TAKEOVER": "account takeover",
    "MULE_ACTIVITY": "mule activity",
    "SOCIAL_ENGINEERING_SCAM": "social engineering scam",
    "CARD_TESTING": "card testing",
    "DORMANT_REACTIVATION": "dormant reactivation",
    "NONE": "no fraud reason",
}
_FREEZE = re.compile(r"\bfreez(?:e|es|ing)\b[^.;]{0,30}\baccount\b")
_STOP = re.compile(r"\b(?:further|more|other) rules?\b|\bstop checking\b")
_CONTINUE = re.compile(r"\bkeep (?:on )?checking\b|\bchecking the rest\b|\bcheck the rest\b")


def _plain(text: str) -> str:
    t = QUOTED.sub(" ", text)  # quoted open values are data, never outcome words
    return t.replace("’", "'").lower()


def _one(found: list[str]) -> str | None:
    return found[0] if len(found) == 1 else None


def extract_outcome(text: str) -> dict:
    t = _plain(text)
    decision = _one([d for d, rx in _DECISION.items() if rx.search(t)])
    reason = _one([r for r, phrase in _REASON.items() if phrase in t])
    freeze = bool(_FREEZE.search(t))
    stop_hit, cont_hit = bool(_STOP.search(t)), bool(_CONTINUE.search(t))
    stop = True if stop_hit and not cont_hit else False if cont_hit and not stop_hit else None
    return {"decision": decision, "reason": reason, "freeze": freeze, "stop": stop}
