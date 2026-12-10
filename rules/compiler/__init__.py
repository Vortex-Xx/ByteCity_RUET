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
from .verify import verify

log = logging.getLogger("rules.compiler")

# Must stay below the runtime's app.sequencer.COMPILE_DEADLINE_S (6.5 s from arrival), or the
# runtime times out first and discards the partly compiled ruleset (-> 422).
BUDGET_S = float(os.environ.get("COMPILE_BUDGET_S", "5.8"))
MAX_ATTEMPTS = int(os.environ.get("COMPILER_MAX_ATTEMPTS", "3"))
CACHE = CompileCache(os.environ.get("COMPILER_CACHE_PATH") or None)

# Injectable for tests: async (text, feedback) -> raw reply string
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


async def _compile_text_uncached(text: str) -> dict | None:
    feedback: list[str] | None = None
    best: tuple[int, dict] | None = None
    for attempt in range(MAX_ATTEMPTS):
        try:
            reply = llm.parse_json_object(await ASK(text, feedback))
        except Exception as exc:
            log.warning("compile attempt %d failed: %s", attempt + 1, exc)
            feedback = [f"your reply was not a single valid JSON object ({exc})"]
            continue
        when = reply.get("when")
        outcome, problems = _merge_outcome(text, reply)
        problems = verify(text, when) + problems
        if not problems:
            return {"when": when, **outcome, "verified": True}
        log.info("compile attempt %d problems: %s", attempt + 1, problems)
        structural = any("shape" in p or "not an object" in p for p in problems) or any(
            "must be" in p for p in problems
        )
        if not structural and (best is None or len(problems) < best[0]):
            best = (len(problems), {"when": when, **outcome, "verified": False, "problems": problems})
        feedback = problems
    return best[1] if best else None


async def compile_text(text: str) -> dict | None:
    """Compiled parts for one rule text, or None. Deduplicates concurrent calls."""
    key = text_key(text, llm.model_name())
    hit = CACHE.get(key)
    if hit is not None:
        return hit
    task = _INFLIGHT.get(key)
    if task is None:
        task = asyncio.ensure_future(_compile_text_uncached(text))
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
                key = text_key(r["text"], llm.model_name())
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
