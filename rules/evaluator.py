"""Strictly typed rule evaluation (RL §1.2-1.5). Pure; never raises on data."""
from __future__ import annotations

import unicodedata
from typing import Any

import contracts
from contracts import CompiledRule, CompiledRuleset, EvalResult, RuleCtx

from .builtins import compute_builtin
from .features import compute_feature
from .keywords import BUILTIN_KEYS, FEATURES, get_path, is_int, is_reported_fact, same_value

_SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


class FactReader:
    """Lazily computes and caches every fact for one event."""

    def __init__(self, ev: dict, ctx: RuleCtx):
        self.ev, self.ctx, self.cache = ev, ctx, {}

    def get(self, key: Any) -> Any:
        if type(key) is not str:
            return None
        if key not in self.cache:
            self.cache[key] = self._compute(key)
        return self.cache[key]

    def _compute(self, key: str) -> Any:
        try:
            if key.startswith("event."):
                path = key[6:]
                if not path or path.startswith("_"):
                    return None  # internal fields added by the runtime are not event fields
                return get_path(self.ev, path)
            if key in BUILTIN_KEYS:
                return compute_builtin(key, self.ev, self.ctx)
            if key in FEATURES:
                return compute_feature(key, self.ev, self.ctx.history)
        except Exception:  # a bad event must never crash a decision
            return None
        return None  # not in the keyword table -> missing


def _nfc_lower(s: str) -> str:
    return unicodedata.normalize("NFC", s).lower()


def eval_leaf(fact: Any, op: Any, value: Any) -> bool:
    if op == "is_missing":
        return fact is None
    if fact is None:
        return False
    if op == "eq":
        return same_value(fact, value)
    if op == "neq":
        # needs the same JSON type; a type mismatch is false, not "not equal"
        if not _same_json_type(fact, value):
            return False
        return not same_value(fact, value)
    if op in ("gt", "gte", "lt", "lte"):
        if not is_int(fact) or not is_int(value):
            return False
        return {"gt": fact > value, "gte": fact >= value, "lt": fact < value, "lte": fact <= value}[op]
    if op in ("in", "not_in"):
        if type(value) is not list:
            return False
        hit = any(same_value(fact, v) for v in value)
        return hit if op == "in" else not hit
    if op == "contains_any":
        if type(fact) is not str or type(value) is not list:
            return False
        hay = _nfc_lower(fact)
        return any(type(v) is str and _nfc_lower(v) in hay for v in value)
    return False  # unknown operator


def _same_json_type(a: Any, b: Any) -> bool:
    if type(a) is bool or type(b) is bool:
        return type(a) is bool and type(b) is bool
    if is_int(a) or is_int(b):
        return is_int(a) and is_int(b)
    return type(a) is type(b) and type(a) in (str, list, dict)


def eval_cond(cond: Any, facts: FactReader, depth: int = 0) -> bool:
    if type(cond) is not dict or depth > 64:
        return False
    if "all" in cond:
        kids = cond["all"]
        return type(kids) is list and all(eval_cond(c, facts, depth + 1) for c in kids)
    if "any" in cond:
        kids = cond["any"]
        return type(kids) is list and any(eval_cond(c, facts, depth + 1) for c in kids)
    if "not" in cond:
        return not eval_cond(cond["not"], facts, depth + 1)
    if "fact" in cond and "op" in cond:
        return eval_leaf(facts.get(cond["fact"]), cond["op"], cond.get("value"))
    return False


def leaf_facts(cond: Any) -> set[str]:
    """Every leaf fact key read by a condition."""
    out: set[str] = set()
    stack = [cond]
    while stack:
        c = stack.pop()
        if type(c) is not dict:
            continue
        for k in ("all", "any"):
            if type(c.get(k)) is list:
                stack.extend(c[k])
        if "not" in c:
            stack.append(c["not"])
        if type(c.get("fact")) is str:
            out.add(c["fact"])
    return out


def ordered_leaf_facts(cond: Any) -> list[str]:
    """Leaf fact keys in document order (pre-order), without duplicates."""
    out: list[str] = []

    def walk(c: Any) -> None:
        if type(c) is not dict:
            return
        if type(c.get("fact")) is str and c["fact"] not in out:
            out.append(c["fact"])
        for k in ("all", "any"):
            if type(c.get(k)) is list:
                for x in c[k]:
                    walk(x)
        if "not" in c:
            walk(c["not"])

    walk(cond)
    return out


def sorted_rules(rules: list[CompiledRule]) -> list[CompiledRule]:
    return sorted(rules, key=lambda r: (r.priority, r.id))


def evaluate(rs: CompiledRuleset | None, ev: dict, ctx: RuleCtx) -> EvalResult:
    if rs is None:
        return EvalResult("APPROVE", ["NONE"], [], False, {}, [])
    reader = FactReader(ev, ctx)
    enabled = [r for r in sorted_rules(rs.rules) if r.enabled]

    matched: list[CompiledRule] = []
    trace: list[dict] = []
    for r in enabled:
        ok = eval_cond(r.when, reader)
        trace.append({"id": r.id, "matched": ok, "decision": r.decision, "reason": r.reason, "stop": r.stop})
        if ok:
            matched.append(r)
            if r.stop:
                break

    # facts: every built-in/feature read by an enabled rule, matched or not (Night 0 seq 6)
    keys: list[str] = []
    seen: set[str] = set()
    for r in enabled:
        for k in ordered_leaf_facts(r.when) + sorted(r.fact_keys):
            if k not in seen and is_reported_fact(k):
                seen.add(k)
                keys.append(k)
    facts = {k: reader.get(k) for k in keys}

    if not matched:
        return EvalResult(rs.default_decision, [rs.default_reason or "NONE"], [], False, facts, trace)

    if getattr(contracts, "DECISION_POLICY", "severity") == "first_match":
        decision = matched[0].decision
    else:
        decision = max((r.decision for r in matched), key=lambda d: _SEVERITY[d])

    if getattr(contracts, "REASON_POLICY", "all_matched_dedup") == "deciding_only":
        src = [r for r in matched if r.decision == decision]
    else:
        src = matched
    reasons: list[str] = []
    for r in src:
        if r.reason != "NONE" and r.reason not in reasons:
            reasons.append(r.reason)
    if not reasons:
        reasons = ["NONE"]

    freeze = any(r.decision == "DECLINE" and r.freeze for r in matched)
    return EvalResult(decision, reasons, [r.id for r in matched], freeze, facts, trace)
