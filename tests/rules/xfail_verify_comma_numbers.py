"""Bug report: rules/compiler/verify.py splits comma-grouped numbers (e.g. '50,000 Taka').

`_NUM = re.compile(r"(?<![\\w.])-?\\d+")` extracts [50, 0] from "50,000 Taka" instead
of [50000], causing `verify()` to reject valid ASTs with `value: 50000`.
"""
import pytest

from rules.compiler.verify import verify


@pytest.mark.xfail(
    strict=True,
    reason="rules/compiler/verify.py:_NUM splits comma-grouped integers like '50,000' into 50 and 0",
)
def test_verify_accepts_comma_grouped_taka_amount():
    text = (
        "If the amount is 50,000 Taka or more, decline it as mule activity "
        "and don't check any further rules."
    )
    when = {"fact": "event.amount", "op": "gte", "value": 50000}
    assert verify(text, when) == []
