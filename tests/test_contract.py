"""Contract test (BLUEPRINT 12.2): Dev 2's package matches contracts.py. Runs at every merge.
Skipped until rules/ is merged."""
import asyncio
import inspect

import pytest

import contracts


def test_contract_constants():
    assert contracts.MONEY_IN == {"SALARY_CREDIT", "REMITTANCE_IN"}
    assert contracts.MONEY_OUT == {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}


def test_rules_package_matches_contract():
    compiler = pytest.importorskip("rules.compiler")
    evaluator = pytest.importorskip("rules.evaluator")
    assert inspect.iscoroutinefunction(compiler.compile_ruleset)
    assert len(inspect.signature(evaluator.evaluate).parameters) == 3

    raw = {"version": "C", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}
    rs = asyncio.run(compiler.compile_ruleset(raw))
    assert isinstance(rs, contracts.CompiledRuleset)
    ev = {"session_id": "S", "seq": 2, "type": "BILL_PAY", "ts": "2026-12-10T22:00:00+06:00",
          "received_at": "2026-12-10T22:00:00+06:00", "_t": 1765382400,
          "customer": {"id": "C-1", "segment": "GENERAL", "age_band": "26-35", "account_age_days": 1,
                       "last_active_days": 1, "avg_monthly_out": 0, "home_geo": "Dhaka"},
          "account_id": "A-1", "amount": 10, "biller_category": "GAS"}
    r = evaluator.evaluate(rs, ev, contracts.RuleCtx([], 100, frozenset()))
    assert isinstance(r, contracts.EvalResult)
    assert (r.decision, r.reason_codes, r.matched_rules, r.freeze) == ("APPROVE", ["NONE"], [], False)
