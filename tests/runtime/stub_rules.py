"""TEST-ONLY stand-in for Dev 2's rules package. Not used in production.

It "compiles" by looking up hand-written ASTs (the Night 0 ASTs from Rule Language 1.7) by rule
id, and evaluates with a small evaluator that knows only the facts Night 0 reads. It lets the
runtime be tested end to end before Dev 2's package is merged.
"""
from __future__ import annotations

from typing import Any

from contracts import (
    MONEY_OUT, CompilationError, CompiledRule, CompiledRuleset, EvalResult, Event, RuleCtx,
)

MISSING = object()

NIGHT0_ASTS: dict[str, dict] = {
    "R-ATO-02": {
        "when": {"all": [
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
            {"fact": "counterparty.is_new", "op": "eq", "value": True},
            {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
                     {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
        "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True, "stop": True},
    "R-ATO-03": {
        "when": {"all": [
            {"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
            {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]},
        "decision": "HOLD", "reason": "ACCOUNT_TAKEOVER", "freeze": False, "stop": False},
}
# Extra ASTs tests may register by rule id.
EXTRA_ASTS: dict[str, dict] = {}


def _keys(c: dict, out: list[str]) -> None:
    if "fact" in c:
        if c["fact"] not in out:
            out.append(c["fact"])
    for k in ("all", "any"):
        for ch in c.get(k, []):
            _keys(ch, out)
    if "not" in c:
        _keys(c["not"], out)


FACT_ORDER: dict[str, list[str]] = {}


async def compile_ruleset(raw: dict) -> CompiledRuleset:
    rules = []
    for r in raw["rules"]:
        ast = EXTRA_ASTS.get(r["id"]) or NIGHT0_ASTS.get(r["id"])
        if ast is None:
            raise CompilationError(f"no hand-written AST for {r['id']}")
        keys: list[str] = []
        _keys(ast["when"], keys)
        FACT_ORDER[r["id"]] = keys
        rules.append(CompiledRule(
            id=r["id"], priority=r["priority"], enabled=r["enabled"], when=ast["when"],
            decision=ast["decision"], reason=ast["reason"], freeze=ast["freeze"], stop=ast["stop"],
            fact_keys=frozenset(keys)))
    rules.sort(key=lambda x: (x.priority, x.id))
    d = raw["default"]
    return CompiledRuleset(str(raw.get("version", "")), d["decision"], d["reason"], rules)


# ---- facts (only what the test nights read) ----

def _same_customer(h: Event, ev: Event) -> bool:
    return "customer" in h and h["customer"]["id"] == ev["customer"]["id"]


def _fact(name: str, ev: Event, ctx: RuleCtx) -> Any:
    t = ev["_t"]
    if name.startswith("event."):
        cur: Any = ev
        for part in name[6:].split("."):
            if type(cur) is not dict or cur.get(part) is None:
                return MISSING
            cur = cur[part]
        return cur
    if name == "counterparty.is_new":
        return ev["counterparty"]["first_seen"] is None if ev["type"] == "TRANSFER" else MISSING
    if name == "counterparty.confirmed_fraud":
        if ev["type"] != "TRANSFER":
            return MISSING
        return ev["counterparty"]["account_id"] in ctx.confirmed_fraud_payees
    if name == "account.balance":
        return ctx.balance_before
    if name == "f.mins_since_sim_swap":
        prev = [h["_t"] for h in ctx.history if h["type"] == "SIM_SWAP" and _same_customer(h, ev)]
        return (t - prev[-1]) // 60 if prev else MISSING
    if name.startswith("f.failed_logins_") and name.endswith("m"):
        w = int(name[len("f.failed_logins_"):-1]) * 60
        return sum(1 for h in ctx.history if h["type"] == "LOGIN" and _same_customer(h, ev)
                   and h["success"] is False and t - w <= h["_t"] <= t)
    if name.startswith("f.out_count_") and name.endswith("m"):
        w = int(name[len("f.out_count_"):-1]) * 60
        return sum(1 for h in ctx.history if h["type"] in MONEY_OUT
                   and h.get("account_id") == ev.get("account_id") and t - w <= h["_t"] <= t)
    return MISSING


def _leaf(c: dict, ev: Event, ctx: RuleCtx) -> bool:
    v = _fact(c["fact"], ev, ctx)
    op, x = c["op"], c["value"]
    if op == "is_missing":
        return v is MISSING or v is None
    if v is MISSING or v is None:
        return False
    if op in ("eq", "neq"):
        same = type(v) is type(x) and v == x
        return same if op == "eq" else (type(v) is type(x) and v != x)
    if op in ("gt", "gte", "lt", "lte"):
        if type(v) is not int or type(x) is not int:
            return False
        return {"gt": v > x, "gte": v >= x, "lt": v < x, "lte": v <= x}[op]
    if op == "in":
        return any(type(e) is type(v) and e == v for e in x)
    if op == "not_in":
        return not any(type(e) is type(v) and e == v for e in x)
    return False


def _cond(c: dict, ev: Event, ctx: RuleCtx) -> bool:
    if "all" in c:
        return all(_cond(ch, ev, ctx) for ch in c["all"])
    if "any" in c:
        return any(_cond(ch, ev, ctx) for ch in c["any"])
    if "not" in c:
        return not _cond(c["not"], ev, ctx)
    return _leaf(c, ev, ctx)


SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


def evaluate(rs: CompiledRuleset | None, ev: Event, ctx: RuleCtx) -> EvalResult:
    assert rs is not None
    facts: dict[str, Any] = {}
    for r in rs.rules:
        if not r.enabled:
            continue
        for k in FACT_ORDER.get(r.id, sorted(r.fact_keys)):
            if not k.startswith("event.") and k not in facts:
                v = _fact(k, ev, ctx)
                facts[k] = None if v is MISSING else v
    matched: list[CompiledRule] = []
    for r in rs.rules:
        if r.enabled and _cond(r.when, ev, ctx):
            matched.append(r)
            if r.stop:
                break
    if not matched:
        return EvalResult(rs.default_decision, [rs.default_reason], [], False, facts)
    decision = max((r.decision for r in matched), key=SEVERITY.__getitem__)
    reasons: list[str] = []
    for r in matched:
        if r.reason != "NONE" and r.reason not in reasons:
            reasons.append(r.reason)
    return EvalResult(decision, reasons or ["NONE"], [r.id for r in matched],
                      any(r.freeze for r in matched if r.decision == "DECLINE"), facts)
