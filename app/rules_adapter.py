"""The single integration point with Dev 2's rules package.

If `rules.compiler.compile_ruleset` / `rules.evaluator.evaluate` are importable they are used.
Otherwise a TEMPORARY default-only stub is used and a loud warning is logged: every money-out
event that reaches the rule engine then gets the ruleset's default decision. This stub exists
only so the runtime can run before Dev 2's package is merged. It is never correct for scoring.

Tests can swap the implementation with `install(compile_fn, evaluate_fn)`.
"""
from __future__ import annotations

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


def empty_ruleset(raw_default: dict) -> CompiledRuleset:
    """Ruleset used after a failed SESSION_START (RL 1.8): no rules, only the default."""
    return CompiledRuleset(
        version="",
        default_decision=raw_default["decision"],
        default_reason=raw_default["reason"],
        rules=[],
    )


async def compile_safe(raw: dict) -> CompiledRuleset | None:
    """compile_ruleset, with every failure (including bugs) mapped to None (-> 422)."""
    try:
        return await compile_ruleset(raw)
    except CompilationError as exc:
        log.warning("compilation failed: %s", exc)
    except Exception:  # a bug in the compiler must not hang or crash the night
        log.exception("compiler raised unexpectedly")
    return None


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
