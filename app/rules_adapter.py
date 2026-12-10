"""The single integration point with Dev 2's rules package.

If `rules.compiler.compile_ruleset` / `rules.evaluator.evaluate` are importable they are used.
Otherwise a TEMPORARY default-only stub is used and a loud warning is logged: every money-out
event that reaches the rule engine then gets the ruleset's default decision. This stub exists
only so the runtime can run before Dev 2's package is merged. It is never correct for scoring.

Tests can swap the implementation with `install(compile_fn, evaluate_fn)`.
"""
from __future__ import annotations

import asyncio
import json
import logging

from contracts import (
    CompilationError,
    CompiledRuleset,
    CompileFn,
    EvalResult,
    EvaluateFn,
    Event,
    RuleCtx,
)

log = logging.getLogger("nightwatch.rules")


async def _stub_compile(raw: dict) -> CompiledRuleset:
    d = raw["default"]
    return CompiledRuleset(
        version=str(raw.get("version", "")),
        default_decision=d["decision"],
        default_reason=d["reason"],
        rules=[],
    )


def _stub_evaluate(rs: CompiledRuleset | None, ev: Event, ctx: RuleCtx) -> EvalResult:
    assert rs is not None
    return EvalResult(
        decision=rs.default_decision,
        reason_codes=[rs.default_reason],
        matched_rules=[],
        freeze=False,
        facts={},
    )


compile_ruleset: CompileFn = _stub_compile
evaluate: EvaluateFn = _stub_evaluate
USING_STUB = True

try:  # Dev 2's real implementation
    from rules.compiler import compile_ruleset as _real_compile  # type: ignore
    from rules.evaluator import evaluate as _real_evaluate  # type: ignore

    compile_ruleset = _real_compile
    evaluate = _real_evaluate
    USING_STUB = False
except ImportError as exc:  # pragma: no cover - depends on what is merged
    log.warning("rules package not available (%s); USING DEFAULT-ONLY STUB EVALUATOR", exc)


def install(compile_fn: CompileFn, evaluate_fn: EvaluateFn) -> None:
    """Replace the rules implementation (tests, replay with hand-written ASTs)."""
    global compile_ruleset, evaluate, USING_STUB
    compile_ruleset = compile_fn
    evaluate = evaluate_fn
    USING_STUB = False
    clear_cache()


def empty_ruleset(raw_default: dict) -> CompiledRuleset:
    """Ruleset used after a failed SESSION_START (RL 1.8): no rules, only the default."""
    return CompiledRuleset(
        version="",
        default_decision=raw_default["decision"],
        default_reason=raw_default["reason"],
        rules=[],
    )


async def _compile_once(raw: dict) -> CompiledRuleset | None:
    try:
        return await compile_ruleset(raw)
    except CompilationError as exc:
        log.warning("compilation failed: %s", exc)
    except Exception:  # a bug in the compiler must not hang or crash the night
        log.exception("compiler raised unexpectedly")
    return None


# Identical rulesets are compiled once for the whole process: concurrent nights that send
# the same ruleset share one in-flight compile, and successes are kept. This saves LLM calls
# against free-tier rate limits (Groq). Failures are not kept, so a later copy retries.
# Compiled rulesets are shared between sessions, so evaluate() must never mutate them.
_MAX_KEPT = 2000
_done: dict[str, CompiledRuleset] = {}
_inflight: dict[str, asyncio.Task] = {}


def _key(raw: dict) -> str:
    return json.dumps(raw, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


async def compile_safe(raw: dict) -> CompiledRuleset | None:
    """compile_ruleset, deduplicated, with every failure (including bugs) mapped to None (-> 422).

    The caller may cancel (deadline); the shared compile keeps running for the other waiters.
    """
    key = _key(raw)
    hit = _done.get(key)
    if hit is not None:
        return hit
    task = _inflight.get(key)
    if task is None:
        task = asyncio.ensure_future(_compile_once(raw))
        _inflight[key] = task

        def _finish(t: asyncio.Task, key: str = key) -> None:
            _inflight.pop(key, None)
            if not t.cancelled() and t.exception() is None and t.result() is not None                     and not incomplete(t.result()):  # partial: a later copy must retry it
                if len(_done) >= _MAX_KEPT:
                    _done.pop(next(iter(_done)))
                _done[key] = t.result()
        task.add_done_callback(_finish)
    return await asyncio.shield(task)


def _never() -> object | None:
    try:
        from rules.compiler import NEVER  # the condition Dev 2 gives a rule that failed
        return NEVER
    except Exception:  # noqa: BLE001 - stub or older rules package
        return None


def failed_rules(rs: CompiledRuleset | None) -> int:
    """Enabled rules that failed to compile (Dev 2 gives them the shared NEVER condition,
    matched by identity so a genuine empty `any` from the LLM is never counted)."""
    never = _never()
    if rs is None or never is None:
        return 0
    return sum(1 for r in rs.rules if r.enabled and r.when is never)


def incomplete(rs: CompiledRuleset | None) -> bool:
    return failed_rules(rs) > 0


REPAIR_DELAYS_S = (15.0, 30.0, 60.0, 120.0)


async def repair(raw: dict, current: CompiledRuleset | None, apply) -> None:
    """Background: recompile a ruleset that was installed incomplete (rate limits, timeout)
    or failed outright, and hand each strictly better result to `apply(rs) -> bool`.
    Texts that already compiled come from the compiler's per-text cache, so a retry only
    spends LLM calls on the failed ones. Stops when complete, when apply() returns False
    (the night moved on to a newer ruleset or ended), or after the last delay."""
    best = failed_rules(current) if current is not None else None
    for delay in REPAIR_DELAYS_S:
        await asyncio.sleep(delay)
        try:
            rs = await asyncio.wait_for(compile_safe(raw), 30.0)
        except Exception as exc:  # noqa: BLE001 - keep trying on the next delay
            log.warning("ruleset repair attempt failed: %s", exc)
            continue
        if rs is None:
            continue
        n = failed_rules(rs)
        if best is None or n < best:
            if not apply(rs):
                return
            log.info("ruleset %s repaired: %d rule(s) still failing", rs.version, n)
            best = n
        if n == 0:
            return


def clear_cache() -> None:
    _done.clear()
    _inflight.clear()


def evaluate_safe(rs: CompiledRuleset, ev: Event, ctx: RuleCtx) -> EvalResult:
    """evaluate, falling back to the default if the evaluator raises (never expected)."""
    try:
        return evaluate(rs, ev, ctx)
    except Exception:
        log.exception("evaluator raised on seq %s; using default", ev.get("seq"))
        return EvalResult(
            decision=rs.default_decision,
            reason_codes=[rs.default_reason],
            matched_rules=[],
            freeze=False,
            facts={},
        )
