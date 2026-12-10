"""Bug report: rules/compiler/verify.py:check_leaf accepts `eq`/`neq` with `value: null`.

In RL §1.4, `eq`/`neq` require a string, number, or boolean value; missing/null checks
must use `op: "is_missing"`. `verify.py` line 80 checks `type(val) in (list, dict)`
but forgets `val is None`, allowing LLM mistakes like `{"op": "eq", "value": null}`
(observed in live Groq corpus case #52) to pass verification without retry.
"""
import pytest

from rules.compiler.verify import check_leaf


@pytest.mark.xfail(
    strict=True,
    reason="rules/compiler/verify.py:check_leaf checks type(val) in (list, dict) and forgets val is None",
)
def test_verify_rejects_eq_and_neq_null():
    assert check_leaf({"fact": "event.counterparty.first_seen", "op": "eq", "value": None}) != []
    assert check_leaf({"fact": "event.counterparty.first_seen", "op": "neq", "value": None}) != []
