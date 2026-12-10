"""Every error code, and the bool/int trap."""
import copy

import pytest

from tests.runtime.helpers import (
    cashout, env, login, new_sid, run, start, transfer, verdict,
)

SID = new_sid()


def _post_all(cases):
    """cases: list of (event_or_bytes, expected_status, expected_code)."""
    async def body(c):
        await c.post(start(SID))
        for ev, status, code in cases:
            assert await c.post(ev) == (status, {"error": code}), ev
    run(body)


def mutate(ev, path, value=..., delete=False):
    ev = copy.deepcopy(ev)
    cur = ev
    parts = path.split(".")
    for p in parts[:-1]:
        cur = cur[p]
    if delete:
        del cur[parts[-1]]
    else:
        cur[parts[-1]] = value
    return ev


def test_malformed_json():
    _post_all([(b"{not json", 400, "MALFORMED_JSON"), (b"[1,2]", 400, "MALFORMED_JSON"),
               (b'"x"', 400, "MALFORMED_JSON"), (b"", 400, "MALFORMED_JSON")])


def test_unknown_type():
    _post_all([(env(SID, 2, "WIRE"), 400, "UNKNOWN_TYPE"),
               (env(SID, 2, "transfer"), 400, "UNKNOWN_TYPE")])


T = transfer(SID, 2, 100)


@pytest.mark.parametrize("path", [
    "session_id", "seq", "ts", "received_at", "customer", "customer.id", "customer.segment",
    "customer.avg_monthly_out", "account_id", "amount", "rail", "device_id", "geo", "counterparty",
    "counterparty.account_id", "counterparty.first_seen", "type",
])
def test_missing_field_absent(path):
    _post_all([(mutate(T, path, delete=True), 400, "MISSING_FIELD")])


@pytest.mark.parametrize("path", ["amount", "rail", "customer.home_geo", "counterparty.bank"])
def test_missing_field_null(path):
    _post_all([(mutate(T, path, None), 400, "MISSING_FIELD")])


@pytest.mark.parametrize("path,value", [
    ("amount", 0), ("amount", -5), ("amount", 10.5), ("amount", "100"), ("amount", True),
    ("seq", 0), ("seq", True), ("seq", "2"), ("rail", "SWIFT"), ("rail", "npsb"),
    ("ts", "2026-12-10T22:00:00Z"), ("ts", "2026-12-10 22:00:00+06:00"),
    ("ts", "2026-02-30T22:00:00+06:00"), ("received_at", "yesterday"),
    ("customer.segment", "VIP"), ("customer.age_band", "60"), ("customer.account_age_days", "5"),
    ("customer.avg_monthly_out", False), ("counterparty.first_seen", "2026/01/01"),
    ("counterparty.first_seen", 20260101), ("memo", 5), ("session_id", 14), ("customer", "C-1"),
])
def test_invalid_field(path, value):
    _post_all([(mutate(T, path, value), 400, "INVALID_FIELD")])


def test_memo_optional_and_nullable_and_first_seen_date_ok():
    async def body(c):
        await c.post(start(SID2 := new_sid()))
        assert (await c.post(transfer(SID2, 2, 100, memo=None)))[0] == 200
        assert (await c.post(transfer(SID2, 3, 100, memo="টাকা")))[0] == 200
        assert (await c.post(transfer(SID2, 4, 100, first_seen="2025-01-31")))[0] == 200
        ev = transfer(SID2, 5, 100)
        ev["extra_unknown_field"] = {"x": 1}  # unknown fields are ignored
        assert (await c.post(ev))[0] == 200
    run(body)


def test_other_types():
    lg = login(SID, 2)
    v = verdict(SID, 2, 1, "FRAUD")
    co = cashout(SID, 2, 5)
    _post_all([
        (mutate(lg, "success", "false"), 400, "INVALID_FIELD"),
        (mutate(lg, "success", 0), 400, "INVALID_FIELD"),
        (mutate(lg, "success", delete=True), 400, "MISSING_FIELD"),
        (mutate(v, "verdict", "MAYBE"), 400, "INVALID_FIELD"),
        (mutate(v, "ref_seq", "1"), 400, "INVALID_FIELD"),
        (mutate(co, "agent_id", None), 400, "MISSING_FIELD"),
        (env(SID, 2, "CARD_TXN", customer=copy.deepcopy(T["customer"]), account_id="A-1",
             amount=5, card_id="K-1", merchant={"id": "M", "category": "G", "country": "BD"},
             entry_mode="WEB"), 400, "INVALID_FIELD"),
        (env(SID, 2, "RULES_UPDATE"), 400, "MISSING_FIELD"),
        (env(SID, 2, "BENEFICIARY_ADD", customer=copy.deepcopy(T["customer"]),
             beneficiary={"account_id": "X", "bank": "B"}), 400, "MISSING_FIELD"),
    ])


def test_session_start_config_validation():
    sid = new_sid()
    st = start(sid)
    _post_all([
        (mutate(st, "config.gap_timeout_ms", "1500"), 400, "INVALID_FIELD"),
        (mutate(st, "config.accounts", delete=True), 400, "MISSING_FIELD"),
        (mutate(st, "config.rules", delete=True), 400, "MISSING_FIELD"),
    ])
