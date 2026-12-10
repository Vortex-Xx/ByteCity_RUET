"""Numbers in rule texts (regression for Antigravity's xfail_verify_comma_numbers.py)."""
from rules.compiler.verify import _nums, verify


def test_comma_grouped_taka_amount():
    text = "If the amount is 50,000 Taka or more, decline it as mule activity and don't check any further rules."
    assert verify(text, {"fact": "event.amount", "op": "gte", "value": 50000}) == []
    bad = verify(text, {"fact": "event.amount", "op": "gte", "value": 50})
    assert bad  # 50 is not the number in the text


def test_number_extraction():
    assert _nums("50,000 and 1,250,000 Taka") == [50000, 1250000]
    assert _nums("one of 1, 2 or 3") == [1, 2, 3]
    assert _nums("in the 10 minutes, 5 or more") == [10, 5]
    assert _nums("12,34 is not grouped") == [12, 34]
