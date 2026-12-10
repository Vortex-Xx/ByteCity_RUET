"""Rule compiler: English text -> CompiledRule.

Flow per enabled rule text (BLUEPRINT D1, D4, A6, A11):
  cache hit -> done
  else LLM (condition + its own outcome) -> deterministic verify -> retry with feedback
  outcome (decision/reason/freeze/stop) is taken from regexes on the text when unambiguous.
All rule texts compile in parallel within COMPILE_BUDGET_S. A rule that fails
never matches; CompilationError (422) only when every enabled rule failed.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from typing import Awaitable, Callable

from contracts import CompilationError, CompiledRule, CompiledRuleset

from ..evaluator import leaf_facts, sorted_rules
from ..keywords import DECISIONS, REASONS
from . import llm
from .cache import CompileCache, text_key
from .outcome import extract_outcome
from .verify import SOFT, verify

log = logging.getLogger("rules.compiler")

# Must stay below the runtime's app.sequencer.COMPILE_DEADLINE_S (6.5 s from arrival), or the
# runtime times out first and discards the partly compiled ruleset (-> 422).
BUDGET_S = float(os.environ.get("COMPILE_BUDGET_S", "5.8"))
MAX_ATTEMPTS = int(os.environ.get("COMPILER_MAX_ATTEMPTS", "3"))
CACHE = CompileCache(os.environ.get("COMPILER_CACHE_PATH") or None)
# Dual-model agreement (BLUEPRINT P2-1): off unless COMPILER_MODEL_B is set.
MODEL_B = os.environ.get("COMPILER_MODEL_B") or None
MODEL_TIEBREAK = os.environ.get("COMPILER_MODEL_TIEBREAK") or None  # default: the primary model

# Injectable for tests: async (text, feedback[, model=...]) -> raw reply string.
# `model` is passed only when agreement mode picks a model explicitly.
ASK: Callable[[str, list[str] | None], Awaitable[str]] = llm.ask

_INFLIGHT: dict[str, asyncio.Task] = {}
NEVER = {"any": []}  # a condition that is never true


def _merge_outcome(text: str, reply: dict) -> tuple[dict, list[str]]:
    """Regex outcome wins; LLM fills gaps. Returns (outcome, problems)."""
    rx = extract_outcome(text)
    out, problems = {}, []
    for k in ("decision", "reason", "stop"):
        out[k] = rx[k] if rx[k] is not None else reply.get(k)
    out["freeze"] = rx["freeze"]
    if out["decision"] not in DECISIONS:
        problems.append(f"decision must be one of {list(DECISIONS)}")
    if out["reason"] not in REASONS:
        problems.append(f"reason must be one of {sorted(REASONS)}")
    if type(out["stop"]) is not bool:
        problems.append("stop must be true or false")
    if out["decision"] != "DECLINE":
        out["freeze"] = False
    for k in ("decision", "reason", "stop"):
        if rx[k] is not None and reply.get(k) is not None and reply.get(k) != rx[k]:
            log.info("outcome %s: regex=%r llm=%r (regex kept)", k, rx[k], reply.get(k))
    return out, problems


def _cache_model() -> str:
    """Model identity for the cache key: agreement results are cached apart."""
    m = llm.model_name()
    return f"{m}+{MODEL_B}" if MODEL_B else m


def _canon(when) -> str:
    # dict keys sorted; list order kept (it decides the order of facts in the response)
    return json.dumps(when, sort_keys=True, ensure_ascii=False)


async def _ask(text: str, feedback: list[str] | None, model: str | None):
    return await (ASK(text, feedback) if model is None else ASK(text, feedback, model=model))


def _repairs() -> dict[str, str]:
    """event.<built-in> written for a built-in fact -> the built-in (only when that event
    path is not a real event field, so a correct answer is never changed)."""
    from ..keywords import BUILTIN_KEYS, EVENT_FIELDS, FEATURES

    out: dict[str, str] = {}
    for b in list(BUILTIN_KEYS) + list(FEATURES):
        for wrong in (f"event.{b}", f"event.{b.split('.', 1)[1]}"):
            if wrong not in EVENT_FIELDS and wrong not in BUILTIN_KEYS:
                out.setdefault(wrong, b)
    return out


_REPAIR = _repairs()


def _repair_fact(fact: str) -> str | None:
    """Exact event.<built-in> repair, or a near-miss spelling of a built-in written as an
    event field (seen live: event.amount_pct_of_monthly_out). Real event fields are kept."""
    if fact in _REPAIR:
        return _REPAIR[fact]
    from difflib import SequenceMatcher

    from ..keywords import BUILTIN_KEYS, EVENT_FIELDS

    if not fact.startswith("event.") or fact in EVENT_FIELDS:
        return None
    tail = fact[len("event."):]
    best, score = None, 0.0
    for b in BUILTIN_KEYS:
        r = SequenceMatcher(None, tail, b.split(".", 1)[1]).ratio()
        if r > score:
            best, score = b, r
    return best if score >= 0.85 else None


def _simplify(c):
    """{"all": [x]} and {"any": [x]} -> x (same truth value, same facts); event.<built-in>
    -> built-in (see _repairs). Recursive."""
    if type(c) is dict:
        fixed = _repair_fact(c["fact"]) if type(c.get("fact")) is str else None
        if fixed:
            log.info("repaired fact %s -> %s", c["fact"], fixed)
            return {**c, "fact": fixed}
        for g in ("all", "any"):
            if type(c.get(g)) is list and len(c) == 1:
                kids = [_simplify(k) for k in c[g]]
                return kids[0] if len(kids) == 1 else {g: kids}
        if len(c) == 1 and "not" in c:
            return {"not": _simplify(c["not"])}
    return c


async def _compile_text_uncached(text: str, model: str | None = None) -> dict | None:
    feedback: list[str] | None = None
    best: tuple[int, dict] | None = None
    soft_asked = False
    for attempt in range(MAX_ATTEMPTS):
        try:
            reply = llm.parse_json_object(await _ask(text, feedback, model))
        except llm.RateLimited as exc:
            log.warning("compile stopped, all models rate-limited: %s", exc)
            break
        except Exception as exc:
            log.warning("compile attempt %d failed: %s", attempt + 1, exc)
            feedback = [f"your reply was not a single valid JSON object ({exc})"]
            continue
        when = _simplify(reply.get("when"))
        outcome, problems = _merge_outcome(text, reply)
        problems = verify(text, when, soft=True) + problems
        if not problems or (soft_asked and all(p.startswith(SOFT) for p in problems)):
            return {"when": when, **outcome, "verified": True}  # soft checks: confirmed once
        soft_asked = soft_asked or any(p.startswith(SOFT) for p in problems)
        log.info("compile attempt %d problems: %s", attempt + 1, problems)
        structural = any("shape" in p or "not an object" in p for p in problems) or any(
            "must be" in p for p in problems
        )
        if not structural and (best is None or len(problems) < best[0]):
            best = (len(problems), {"when": when, **outcome, "verified": False, "problems": problems})
        feedback = problems
    return best[1] if best else None


async def _compile_agreed(text: str) -> dict | None:
    """One model, or two in parallel with a tie-break call when they disagree."""
    if not MODEL_B:
        return await _compile_text_uncached(text)
    a, b = await asyncio.gather(
        _compile_text_uncached(text, llm.model_name()), _compile_text_uncached(text, MODEL_B)
    )
    va = a is not None and a["verified"]
    vb = b is not None and b["verified"]
    if va and vb:
        if _canon(a["when"]) == _canon(b["when"]):
            return a
        log.info("models disagree on %r; tie-break", text[:60])
        c = await _compile_text_uncached(text, MODEL_TIEBREAK or llm.model_name())
        if c is not None and c["verified"] and _canon(c["when"]) == _canon(b["when"]):
            return b
        return a
    if va or vb:
        return a if va else b
    cands = [x for x in (a, b) if x is not None]
    return min(cands, key=lambda x: len(x.get("problems", []))) if cands else None


async def compile_text(text: str) -> dict | None:
    """Compiled parts for one rule text, or None. Deduplicates concurrent calls."""
    key = text_key(text, _cache_model())
    hit = CACHE.get(key)
    if hit is not None:
        return hit
    task = _INFLIGHT.get(key)
    if task is None:
        task = asyncio.ensure_future(_compile_agreed(text))
        _INFLIGHT[key] = task

        def _done(t: asyncio.Task, key: str = key) -> None:
            _INFLIGHT.pop(key, None)
            if not t.cancelled() and t.exception() is None and t.result() is not None:
                CACHE.put(key, t.result())  # cache unverified too: same text -> same rule

        task.add_done_callback(_done)
    return await asyncio.shield(task)


def prefetch(raw: dict) -> None:
    """Start compiling a ruleset's texts now (call on arrival, even if buffered)."""
    try:
        for r in raw.get("rules", []):
            if r.get("enabled") and type(r.get("text")) is str:
                key = text_key(r["text"], _cache_model())
                if CACHE.get(key) is None and key not in _INFLIGHT:
                    asyncio.ensure_future(compile_text(r["text"]))
    except Exception as exc:
        log.warning("prefetch failed: %s", exc)


async def compile_ruleset(raw: dict) -> CompiledRuleset:
    t0 = time.monotonic()
    default = raw.get("default") or {}
    rules_in = raw.get("rules") or []
    enabled = [r for r in rules_in if r.get("enabled") is True]

    tasks = {r["id"]: asyncio.ensure_future(compile_text(r["text"])) for r in enabled}
    if tasks:
        await asyncio.wait(tasks.values(), timeout=BUDGET_S)

    rules: list[CompiledRule] = []
    failed = 0
    for r in rules_in:
        parts = None
        if r.get("enabled") is True:
            t = tasks[r["id"]]
            if t.done() and not t.cancelled() and t.exception() is None:
                parts = t.result()
            if parts is None:
                failed += 1
                log.error("rule %s failed to compile; it will never match", r.get("id"))
        when = parts["when"] if parts else NEVER
        rules.append(
            CompiledRule(
                id=r["id"],
                priority=r["priority"],
                enabled=r.get("enabled") is True,
                when=when,
                decision=parts["decision"] if parts else "APPROVE",
                reason=parts["reason"] if parts else "NONE",
                freeze=bool(parts and parts["freeze"]),
                stop=bool(parts and parts["stop"]),
                fact_keys=frozenset(leaf_facts(when)),
            )
        )
    log.info(
        "compiled ruleset %s: %d rules, %d enabled, %d failed in %.2fs",
        raw.get("version"), len(rules_in), len(enabled), failed, time.monotonic() - t0,
    )
    if enabled and failed == len(enabled):
        raise CompilationError(f"none of {len(enabled)} enabled rules compiled")
    return CompiledRuleset(
        version=str(raw.get("version", "")),
        default_decision=default.get("decision", "APPROVE"),
        default_reason=default.get("reason", "NONE"),
        rules=sorted_rules(rules),
    )
