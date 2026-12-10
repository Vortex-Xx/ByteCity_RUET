"""FROZEN interface between Dev 1 (runtime, app/) and Dev 2 (rules, rules/).

Source: BLUEPRINT.md section 10.2. Do not change this file without agreement from both devs.

Dev 2 provides:
    rules/compiler/__init__.py  ->  async def compile_ruleset(raw: dict) -> CompiledRuleset
                                    (raises CompilationError when the ruleset cannot be compiled)
    rules/evaluator.py          ->  def evaluate(rs: CompiledRuleset | None, ev: Event, ctx: RuleCtx) -> EvalResult

Dev 1 calls them only through app/rules_adapter.py.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal

Event = dict[str, Any]  # validated raw JSON event (plus "_t": epoch seconds, set by validation)
Decision = Literal["APPROVE", "HOLD", "DECLINE"]
MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
DECISION_POLICY = "severity"  # organizers, 10 Dec: DECLINE > HOLD > APPROVE among matched rules
REASON_POLICY = "deciding_only"  # organizers, 10 Dec: reasons only from matched rules with the winning decision


@dataclass
class CompiledRule:
    id: str
    priority: int
    enabled: bool
    when: dict  # Rule Language 1.1 condition JSON
    decision: Decision
    reason: str
    freeze: bool
    stop: bool
    fact_keys: frozenset[str]  # every leaf fact the condition reads


@dataclass
class CompiledRuleset:
    version: str
    default_decision: Decision
    default_reason: str
    rules: list[CompiledRule]  # sorted by (priority, id); includes disabled


class CompilationError(Exception):
    ...


@dataclass
class RuleCtx:  # built by Dev 1, read by Dev 2
    history: list[Event]  # processed, valid, non-duplicate, seq order, EXCLUDING current
    balance_before: int  # available balance of account_id
    confirmed_fraud_payees: frozenset[str]


@dataclass
class EvalResult:
    decision: Decision
    reason_codes: list[str]
    matched_rules: list[str]
    freeze: bool  # a matched DECLINE rule had freeze=true
    facts: dict[str, Any]
    trace: list[dict] = field(default_factory=list)  # for explanation


# Signatures Dev 2 implements (see module docstring for locations).
CompileFn = Callable[[dict], Awaitable[CompiledRuleset]]
EvaluateFn = Callable[["CompiledRuleset | None", Event, RuleCtx], EvalResult]
# rs None (failed SESSION_START) -> Dev 1 passes the raw default via a ruleset with no rules.
