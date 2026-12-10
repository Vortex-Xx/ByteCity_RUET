"""Exhaustive line-by-line audit of RL §2 keyword table vs rules/keywords.py,
rules/features.py, and rules/builtins.py.

Covers every built-in fact (8) and every expanded feature key (49):
- exact window edges at t-W-1s (out), t-W (in), t (in), t+1s (out)
- include_current True vs False (including non-qualifying current event)
- empty result (0 vs missing/None)
- qualifying vs non-qualifying event types
- amount filters (<=100, >=10000), boolean filters, first_seen missing filter
- missing key on current event -> None
- Dhaka (+06:00) calendar day and clock hour boundaries
- strict-type distinctness (1 vs "1" vs True)
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from contracts import RuleCtx
from rules.builtins import compute_builtin
from rules.features import compute_feature
from rules.keywords import BUILTIN_KEYS, EVENT_FIELDS, FEATURES

DHAKA = timezone(timedelta(hours=6))
BASE_DT = datetime(2026, 12, 10, 23, 0, 0, tzinfo=DHAKA)

CUST_1 = {"id": "C-1", "home_geo": "Dhaka", "avg_monthly_out": 30000}
CUST_2 = {"id": "C-2", "home_geo": "Rajshahi", "avg_monthly_out": 10000}


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def at_offset(minutes: int = 0, seconds: int = 0) -> str:
    return iso(BASE_DT + timedelta(minutes=minutes, seconds=seconds))


def make_event(
    typ: str,
    ts: str,
    *,
    account_id: str | None = "A-1",
    cust: dict | None = CUST_1,
    amount: int | None = 1000,
    card_id: str | None = "K-1",
    device_id: str | None = "D-1",
    cp_acct: str | None = "CP-1",
    first_seen: str | None = None,
    agent_id: str | None = "AG-1",
    geo: str | None = "Dhaka",
    memo: str | None = "note",
    success: bool | None = True,
    method: str | None = "SMS_OTP",
    new_device_id: str | None = "D-NEW",
    beneficiary_acct: str | None = "CP-1",
) -> dict:
    ev: dict = {"type": typ, "ts": ts}
    if cust is not None:
        ev["customer"] = cust
    if typ in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "SALARY_CREDIT", "REMITTANCE_IN"):
        if account_id is not None:
            ev["account_id"] = account_id
        if amount is not None:
            ev["amount"] = amount
    if typ == "TRANSFER":
        if device_id is not None:
            ev["device_id"] = device_id
        if geo is not None:
            ev["geo"] = geo
        if memo is not None:
            ev["memo"] = memo
        if cp_acct is not None:
            ev["counterparty"] = {"account_id": cp_acct, "first_seen": first_seen}
    elif typ == "MFS_CASHOUT":
        if agent_id is not None:
            ev["agent_id"] = agent_id
        if device_id is not None:
            ev["device_id"] = device_id
        if geo is not None:
            ev["geo"] = geo
        if memo is not None:
            ev["memo"] = memo
    elif typ == "CARD_TXN":
        if card_id is not None:
            ev["card_id"] = card_id
    elif typ == "LOGIN":
        if device_id is not None:
            ev["device_id"] = device_id
        if geo is not None:
            ev["geo"] = geo
        if success is not None:
            ev["success"] = success
    elif typ == "PASSWORD_RESET":
        if device_id is not None:
            ev["device_id"] = device_id
        if method is not None:
            ev["method"] = method
    elif typ == "DEVICE_CHANGE":
        if new_device_id is not None:
            ev["new_device_id"] = new_device_id
    elif typ == "BENEFICIARY_ADD":
        if beneficiary_acct is not None:
            ev["beneficiary"] = {"account_id": beneficiary_acct}
    return ev


# ---------------------------------------------------------------------------
# 0. Registry completeness against RL §2 keyword table
# ---------------------------------------------------------------------------

EXPECTED_BUILTINS = {
    "account.balance",
    "txn.hour",
    "txn.geo_is_home",
    "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new",
    "counterparty.first_seen_days",
    "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}

EXPECTED_FEATURES = {
    "f.agents_90m",
    "f.bills_20m",
    "f.card_30m",
    "f.card_cnt_5m",
    "f.card_count_10m",
    "f.card_max_120m",
    "f.card_max_30m",
    "f.card_txn_15m",
    "f.cash_count_60m",
    "f.cash_max_45m",
    "f.cashouts_10m",
    "f.cp_senders_30m",
    "f.cust_amt_60m",
    "f.dev_big_60m",
    "f.dev_fail_30m",
    "f.dev_people_60m",
    "f.devices_60m",
    "f.failed_25m",
    "f.failed_logins_20m",
    "f.failed_logins_30m",
    "f.failed_logins_45m",
    "f.failed_logins_60m",
    "f.last_memo",
    "f.last_out_memo",
    "f.last_reset_method",
    "f.mins_since_device_change",
    "f.mins_since_fail",
    "f.mins_since_login",
    "f.mins_since_out",
    "f.mins_since_reset",
    "f.mins_since_sim_swap",
    "f.new_device",
    "f.out_cnt_60m",
    "f.out_count_10m",
    "f.out_count_15m",
    "f.out_count_20m",
    "f.out_count_25m",
    "f.out_count_30m",
    "f.out_new_sum_90m",
    "f.out_sum_30m_inc",
    "f.out_sum_15m",
    "f.out_sum_30m",
    "f.out_sum_60m",
    "f.out_sum_90m",
    "f.payers_60m",
    "f.senders_15m",
    "f.senders_to_cp_60m",
    "f.small_card_10m",
    "f.tr_max_60m",
}


def test_audit_registry_matches_rl_section2():
    assert BUILTIN_KEYS == EXPECTED_BUILTINS
    assert set(FEATURES) == EXPECTED_FEATURES
    assert len(EVENT_FIELDS) == 36
    cur = make_event("TRANSFER", at_offset(0))
    for undefined_window in (
        "f.failed_logins_10m",
        "f.failed_logins_15m",
        "f.failed_logins_90m",
        "f.out_count_5m",
        "f.out_count_45m",
        "f.out_sum_10m",
        "f.out_sum_120m",
    ):
        assert undefined_window not in FEATURES
        assert compute_feature(undefined_window, cur, []) is None


# ---------------------------------------------------------------------------
# 1. Built-in facts audit (all 8 rows of RL §2 Built-in facts)
# ---------------------------------------------------------------------------


def test_audit_builtin_account_balance():
    ctx = RuleCtx([], 75000, frozenset())
    for typ in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"):
        assert compute_builtin("account.balance", make_event(typ, at_offset(0)), ctx) == 75000
    for non_out in ("SALARY_CREDIT", "REMITTANCE_IN", "LOGIN", "SIM_SWAP"):
        assert compute_builtin("account.balance", make_event(non_out, at_offset(0)), ctx) is None
    # Strict typing: bool is not an integer
    bad_ctx = RuleCtx([], True, frozenset())  # type: ignore[arg-type]
    assert compute_builtin("account.balance", make_event("TRANSFER", at_offset(0)), bad_ctx) is None


def test_audit_builtin_txn_hour_dhaka_boundaries():
    ctx = RuleCtx([], 10000, frozenset())
    cases = [
        ("2026-12-10T00:00:00+06:00", 0),
        ("2026-12-10T05:59:59+06:00", 5),
        ("2026-12-10T18:00:00+06:00", 18),
        ("2026-12-10T23:59:59+06:00", 23),
        # Midnight crossover in Dhaka (+06:00): still 2026-12-10 18:00 UTC, but 00:00 Dhaka
        ("2026-12-11T00:00:00+06:00", 0),
    ]
    for ts_str, expected_hour in cases:
        for typ in ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"):
            assert compute_builtin("txn.hour", make_event(typ, ts_str), ctx) == expected_hour
    assert compute_builtin("txn.hour", make_event("LOGIN", "2026-12-11T00:00:00+06:00"), ctx) is None
    assert compute_builtin("txn.hour", make_event("SALARY_CREDIT", "2026-12-11T00:00:00+06:00"), ctx) is None


def test_audit_builtin_txn_geo_is_home():
    ctx = RuleCtx([], 10000, frozenset())
    assert compute_builtin("txn.geo_is_home", make_event("TRANSFER", at_offset(0), geo="Dhaka"), ctx) is True
    assert compute_builtin("txn.geo_is_home", make_event("TRANSFER", at_offset(0), geo="dhaka"), ctx) is False
    assert compute_builtin("txn.geo_is_home", make_event("MFS_CASHOUT", at_offset(0), geo="Dhaka"), ctx) is True
    assert compute_builtin("txn.geo_is_home", make_event("MFS_CASHOUT", at_offset(0), geo="Chattogram"), ctx) is False
    # Money-out without geo -> missing
    assert compute_builtin("txn.geo_is_home", make_event("CARD_TXN", at_offset(0)), ctx) is None
    assert compute_builtin("txn.geo_is_home", make_event("BILL_PAY", at_offset(0)), ctx) is None
    # Non-money-out with geo -> missing
    assert compute_builtin("txn.geo_is_home", make_event("LOGIN", at_offset(0), geo="Dhaka"), ctx) is None


def test_audit_builtin_txn_amount_pct_of_monthly_avg():
    ctx = RuleCtx([], 10000, frozenset())
    # Exact floor: 100 * 100 / 300 = 33.33 -> 33
    c300 = {"id": "C-1", "home_geo": "Dhaka", "avg_monthly_out": 300}
    assert compute_builtin("txn.amount_pct_of_monthly_avg", make_event("TRANSFER", at_offset(0), amount=100, cust=c300), ctx) == 33
    # Zero avg -> max(1, 0) = 1
    c0 = {"id": "C-1", "home_geo": "Dhaka", "avg_monthly_out": 0}
    assert compute_builtin("txn.amount_pct_of_monthly_avg", make_event("BILL_PAY", at_offset(0), amount=25, cust=c0), ctx) == 2500
    # Non-money-out -> None
    assert compute_builtin("txn.amount_pct_of_monthly_avg", make_event("SALARY_CREDIT", at_offset(0), amount=1000), ctx) is None
    # Bool amount -> None
    bad_ev = make_event("TRANSFER", at_offset(0))
    bad_ev["amount"] = True
    assert compute_builtin("txn.amount_pct_of_monthly_avg", bad_ev, ctx) is None


def test_audit_builtin_counterparty_is_new():
    ctx = RuleCtx([], 10000, frozenset())
    assert compute_builtin("counterparty.is_new", make_event("TRANSFER", at_offset(0), first_seen=None), ctx) is True
    assert compute_builtin("counterparty.is_new", make_event("TRANSFER", at_offset(0), first_seen="2026-12-01"), ctx) is False
    for other in ("MFS_CASHOUT", "CARD_TXN", "BILL_PAY", "LOGIN"):
        assert compute_builtin("counterparty.is_new", make_event(other, at_offset(0)), ctx) is None


def test_audit_builtin_counterparty_first_seen_days_dhaka_calendar():
    ctx = RuleCtx([], 10000, frozenset())
    # 2026-12-10 23:59:59+06:00 vs 2026-12-11 00:00:00+06:00 (both are 2026-12-10 in UTC!)
    before_midnight = make_event("TRANSFER", "2026-12-10T23:59:59+06:00", first_seen="2026-12-10")
    at_midnight = make_event("TRANSFER", "2026-12-11T00:00:00+06:00", first_seen="2026-12-10")
    early_morning = make_event("TRANSFER", "2026-12-11T05:59:59+06:00", first_seen="2026-12-10")
    assert compute_builtin("counterparty.first_seen_days", before_midnight, ctx) == 0
    assert compute_builtin("counterparty.first_seen_days", at_midnight, ctx) == 1
    assert compute_builtin("counterparty.first_seen_days", early_morning, ctx) == 1
    assert compute_builtin("counterparty.first_seen_days", make_event("TRANSFER", at_offset(0), first_seen=None), ctx) is None
    assert compute_builtin("counterparty.first_seen_days", make_event("CARD_TXN", at_offset(0)), ctx) is None


def test_audit_builtin_counterparty_confirmed_fraud():
    ctx = RuleCtx([], 10000, frozenset({"CP-BAD"}))
    assert compute_builtin("counterparty.confirmed_fraud", make_event("TRANSFER", at_offset(0), cp_acct="CP-BAD"), ctx) is True
    assert compute_builtin("counterparty.confirmed_fraud", make_event("TRANSFER", at_offset(0), cp_acct="CP-OK"), ctx) is False
    assert compute_builtin("counterparty.confirmed_fraud", make_event("MFS_CASHOUT", at_offset(0)), ctx) is None


def test_audit_builtin_counterparty_mins_since_beneficiary_add():
    hist = [
        make_event("BENEFICIARY_ADD", at_offset(-20), cust=CUST_1, beneficiary_acct="CP-1"),
        make_event("BENEFICIARY_ADD", at_offset(-5), cust=CUST_2, beneficiary_acct="CP-1"),  # wrong customer
        make_event("BENEFICIARY_ADD", at_offset(-3), cust=CUST_1, beneficiary_acct="CP-OTHER"),  # wrong payee
        make_event("BENEFICIARY_ADD", at_offset(-2, -1), cust=CUST_1, beneficiary_acct="CP-1"),  # 121s ago -> 2 mins
    ]
    ctx = RuleCtx(hist, 10000, frozenset())
    assert compute_builtin("counterparty.mins_since_beneficiary_add", make_event("TRANSFER", at_offset(0), cp_acct="CP-1"), ctx) == 2
    # 59s -> 0, 60s -> 1
    ctx_edge = RuleCtx([make_event("BENEFICIARY_ADD", at_offset(0, -59), cust=CUST_1, beneficiary_acct="CP-1")], 10000, frozenset())
    assert compute_builtin("counterparty.mins_since_beneficiary_add", make_event("TRANSFER", at_offset(0), cp_acct="CP-1"), ctx_edge) == 0
    ctx_60 = RuleCtx([make_event("BENEFICIARY_ADD", at_offset(0, -60), cust=CUST_1, beneficiary_acct="CP-1")], 10000, frozenset())
    assert compute_builtin("counterparty.mins_since_beneficiary_add", make_event("TRANSFER", at_offset(0), cp_acct="CP-1"), ctx_60) == 1
    # Never added -> None
    assert compute_builtin("counterparty.mins_since_beneficiary_add", make_event("TRANSFER", at_offset(0), cp_acct="CP-NEVER"), ctx) is None
    # Non-transfer -> None
    assert compute_builtin("counterparty.mins_since_beneficiary_add", make_event("MFS_CASHOUT", at_offset(0)), ctx) is None


# ---------------------------------------------------------------------------
# 2. Features audit — one comprehensive test per row of RL §2 (all 49 keys)
# ---------------------------------------------------------------------------


def _event_missing_key(key: str, ts: str) -> dict:
    """Return an event that is missing `key`."""
    if key == "account_id":
        return make_event("LOGIN", ts)
    if key == "card_id":
        return make_event("TRANSFER", ts)
    if key == "device_id":
        return make_event("CARD_TXN", ts)
    if key == "counterparty.account_id":
        return make_event("CARD_TXN", ts)
    if key == "customer.id":
        return {"type": "TRANSFER", "ts": ts, "account_id": "A-1", "amount": 100}
    raise AssertionError(f"unhandled key {key}")


# --- 2a. Count features (21 keys) ---

@pytest.mark.parametrize(
    "name,types,key,window",
    [
        ("f.bills_20m", ("BILL_PAY",), "account_id", 20),
        ("f.card_30m", ("CARD_TXN",), "card_id", 30),
        ("f.card_cnt_5m", ("CARD_TXN",), "card_id", 5),
        ("f.card_count_10m", ("CARD_TXN",), "card_id", 10),
        ("f.card_txn_15m", ("CARD_TXN",), "card_id", 15),
        ("f.cash_count_60m", ("MFS_CASHOUT",), "customer.id", 60),
        ("f.cashouts_10m", ("MFS_CASHOUT",), "account_id", 10),
        ("f.out_cnt_60m", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", 60),
        ("f.out_count_10m", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", 10),
        ("f.out_count_15m", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", 15),
        ("f.out_count_20m", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", 20),
        ("f.out_count_25m", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", 25),
        ("f.out_count_30m", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", 30),
    ],
)
def test_audit_count_feature_unfiltered(name, types, key, window):
    t_cur = at_offset(0)
    primary = types[0]
    cur = make_event(primary, t_cur)
    # Empty history -> 0
    assert compute_feature(name, cur, []) == 0
    # Missing key on current event -> None
    assert compute_feature(name, _event_missing_key(key, t_cur), [make_event(primary, at_offset(-1))]) is None

    # Build history with exact window edges, all qualifying types, distractors, wrong keys
    hist = [
        make_event(primary, at_offset(-window, -1)),  # t-W-1s: OUTSIDE
        make_event(primary, at_offset(-window, 0)),   # t-W: IN
        make_event(primary, at_offset(0, 0)),         # t: IN
        make_event(primary, at_offset(0, 1)),         # t+1s: OUTSIDE
        # Wrong key
        make_event(primary, at_offset(-1), account_id="A-OTHER", cust=CUST_2, card_id="K-OTHER"),
        # Non-qualifying event type (SALARY_CREDIT has account_id & customer.id)
        make_event("SALARY_CREDIT", at_offset(-1)),
        make_event("LOGIN", at_offset(-1)),
    ]
    # Add one event of every additional qualifying type inside window
    for extra_t in types[1:]:
        hist.append(make_event(extra_t, at_offset(-1)))

    # Expected: 2 boundary hits (t-W, t) + len(types) - 1 extra qualifying types; current excluded
    assert compute_feature(name, cur, hist) == 2 + (len(types) - 1)


@pytest.mark.parametrize(
    "name,key,window",
    [
        ("f.dev_fail_30m", "device_id", 30),
        ("f.failed_25m", "customer.id", 25),
        ("f.failed_logins_20m", "customer.id", 20),
        ("f.failed_logins_30m", "customer.id", 30),
        ("f.failed_logins_45m", "customer.id", 45),
        ("f.failed_logins_60m", "customer.id", 60),
    ],
)
def test_audit_count_feature_failed_logins(name, key, window):
    t_cur = at_offset(0)
    cur = make_event("TRANSFER", t_cur)
    assert compute_feature(name, cur, []) == 0
    assert compute_feature(name, _event_missing_key(key, t_cur), [make_event("LOGIN", at_offset(-1), success=False)]) is None

    non_bool_fail = make_event("LOGIN", at_offset(-1), success=False)
    non_bool_fail["success"] = 0  # strict bool check: 0 is not False
    hist = [
        make_event("LOGIN", at_offset(-window, -1), success=False),  # OUTSIDE
        make_event("LOGIN", at_offset(-window, 0), success=False),   # IN (t-W)
        make_event("LOGIN", at_offset(0, 0), success=False),         # IN (t)
        make_event("LOGIN", at_offset(0, 1), success=False),         # OUTSIDE (t+1s)
        make_event("LOGIN", at_offset(-1), success=True),            # filtered out
        non_bool_fail,                                               # filtered out (not bool False)
        make_event("LOGIN", at_offset(-1), success=False, cust=CUST_2, device_id="D-OTHER"),  # wrong key
        make_event("TRANSFER", at_offset(-1)),                       # wrong type
    ]
    # Current event is a LOGIN with success=False -> must NOT count (include_current=False)
    cur_login_fail = make_event("LOGIN", t_cur, success=False)
    assert compute_feature(name, cur, hist) == 2
    assert compute_feature(name, cur_login_fail, hist) == 2


def test_audit_f_dev_big_60m():
    t_cur = at_offset(0)
    cur = make_event("TRANSFER", t_cur, amount=50000)
    assert compute_feature("f.dev_big_60m", cur, []) == 0
    assert compute_feature("f.dev_big_60m", _event_missing_key("device_id", t_cur), [make_event("TRANSFER", at_offset(-1), amount=10000)]) is None

    bool_amt = make_event("TRANSFER", at_offset(-1))
    bool_amt["amount"] = True
    hist = [
        make_event("TRANSFER", at_offset(-60, -1), amount=10000),      # OUTSIDE
        make_event("TRANSFER", at_offset(-60, 0), amount=10000),       # IN (exact >=10000 at t-60m)
        make_event("MFS_CASHOUT", at_offset(0, 0), amount=10001),      # IN (MFS_CASHOUT at t)
        make_event("TRANSFER", at_offset(0, 1), amount=20000),         # OUTSIDE (t+1s)
        make_event("TRANSFER", at_offset(-5), amount=9999),            # filtered out (<10000)
        make_event("MFS_CASHOUT", at_offset(-5), amount=9999),         # filtered out (<10000)
        make_event("TRANSFER", at_offset(-5), amount=10000, device_id="D-OTHER"),  # wrong key
        make_event("CARD_TXN", at_offset(-5), amount=20000),           # wrong type
        bool_amt,                                                      # strict int check
    ]
    # Current event (amount 50000) does NOT count
    assert compute_feature("f.dev_big_60m", cur, hist) == 2


def test_audit_f_small_card_10m():
    t_cur = at_offset(0)
    cur = make_event("CARD_TXN", t_cur, amount=50)
    assert compute_feature("f.small_card_10m", cur, []) == 0
    assert compute_feature("f.small_card_10m", _event_missing_key("card_id", t_cur), [make_event("CARD_TXN", at_offset(-1), amount=50)]) is None

    bool_amt = make_event("CARD_TXN", at_offset(-1))
    bool_amt["amount"] = True  # True <= 100 in Python, must NOT count!
    hist = [
        make_event("CARD_TXN", at_offset(-10, -1), amount=100),        # OUTSIDE
        make_event("CARD_TXN", at_offset(-10, 0), amount=100),         # IN (exact <=100 at t-10m)
        make_event("CARD_TXN", at_offset(0, 0), amount=1),             # IN (at t)
        make_event("CARD_TXN", at_offset(0, 1), amount=50),            # OUTSIDE (t+1s)
        make_event("CARD_TXN", at_offset(-2), amount=101),             # filtered out (>100)
        make_event("CARD_TXN", at_offset(-2), amount=50, card_id="K-OTHER"),  # wrong key
        make_event("TRANSFER", at_offset(-2), amount=50),              # wrong type
        bool_amt,                                                      # strict int check
    ]
    # Current event (amount 50) does NOT count
    assert compute_feature("f.small_card_10m", cur, hist) == 2


# --- 2b. Distinct features (7 keys) ---

@pytest.mark.parametrize(
    "name,types,key,window,include_current,val_field",
    [
        ("f.agents_90m", ("MFS_CASHOUT",), "account_id", 90, True, "agent_id"),
        ("f.cp_senders_30m", ("TRANSFER",), "counterparty.account_id", 30, True, "account_id"),
        ("f.dev_people_60m", ("LOGIN", "TRANSFER"), "device_id", 60, False, "customer.id"),
        ("f.devices_60m", ("LOGIN",), "customer.id", 60, False, "device_id"),
        ("f.payers_60m", ("TRANSFER",), "counterparty.account_id", 60, False, "account_id"),
        ("f.senders_15m", ("TRANSFER",), "counterparty.account_id", 15, True, "account_id"),
        ("f.senders_to_cp_60m", ("TRANSFER",), "counterparty.account_id", 60, True, "account_id"),
    ],
)
def test_audit_distinct_feature(name, types, key, window, include_current, val_field):
    t_cur = at_offset(0)
    primary = types[0]

    def mk_val(typ, ts_s, val, wrong_key=False):
        kw = {}
        if wrong_key:
            kw.update(account_id="A-WRONG", cust=CUST_2, device_id="D-WRONG", cp_acct="CP-WRONG")
        if val_field == "agent_id":
            kw["agent_id"] = val
        elif val_field == "account_id":
            kw["account_id"] = val
        elif val_field == "customer.id":
            kw["cust"] = {"id": val, "home_geo": "Dhaka", "avg_monthly_out": 1000}
        elif val_field == "device_id":
            kw["device_id"] = val
        return make_event(typ, ts_s, **kw)

    cur = mk_val(primary, t_cur, "V-CUR")
    # Empty history: 1 if include_current (since cur qualifies), else 0
    assert compute_feature(name, cur, []) == (1 if include_current else 0)
    # Missing key on current -> None
    assert compute_feature(name, _event_missing_key(key, t_cur), [mk_val(primary, at_offset(-1), "V-1")]) is None

    # Include-current with a non-qualifying current event type (for account_id key)
    if include_current and key == "account_id":
        non_qual = make_event("TRANSFER", t_cur, account_id="A-1")
        assert compute_feature(name, non_qual, []) == 0

    hist = [
        mk_val(primary, at_offset(-window, -1), "V-OUT"),     # OUTSIDE
        mk_val(primary, at_offset(-window, 0), "V-1"),        # IN (t-W)
        mk_val(primary, at_offset(-1), "V-1"),                # duplicate value
        mk_val(primary, at_offset(0, 0), "V-2"),              # IN (t)
        mk_val(primary, at_offset(0, 1), "V-LATE"),           # OUTSIDE (t+1s)
        mk_val(primary, at_offset(-1), "V-WRONGKEY", wrong_key=True),
        make_event("SALARY_CREDIT", at_offset(-1)),           # wrong type
    ]
    if len(types) > 1:
        hist.append(mk_val(types[1], at_offset(-2), "V-TYPE2"))

    expected = 2 + (1 if len(types) > 1 else 0) + (1 if include_current else 0)
    assert compute_feature(name, cur, hist) == expected

    # Strict type distinctness: "1", 1, and True are 3 distinct values
    strict_hist = [
        mk_val(primary, at_offset(-3), "1"),
        mk_val(primary, at_offset(-2), 1),
        mk_val(primary, at_offset(-1), True),
    ]
    assert compute_feature(name, cur, strict_hist) == (4 if include_current else 3)


# --- 2c. Sum features (7 keys) ---

@pytest.mark.parametrize(
    "name,window,include_current",
    [
        ("f.out_sum_15m", 15, False),
        ("f.out_sum_30m", 30, False),
        ("f.out_sum_60m", 60, False),
        ("f.out_sum_90m", 90, False),
        ("f.out_sum_30m_inc", 30, True),
    ],
)
def test_audit_sum_feature_out_money(name, window, include_current):
    t_cur = at_offset(0)
    cur = make_event("TRANSFER", t_cur, amount=500)
    assert compute_feature(name, cur, []) == (500 if include_current else 0)
    assert compute_feature(name, _event_missing_key("account_id", t_cur), [make_event("TRANSFER", at_offset(-1), amount=100)]) is None

    if include_current:
        # Non-qualifying current event type with same account_id does NOT add its amount
        assert compute_feature(name, make_event("SALARY_CREDIT", t_cur, amount=999), []) == 0

    no_amt = make_event("TRANSFER", at_offset(-2), amount=None)
    hist = [
        make_event("TRANSFER", at_offset(-window, -1), amount=1000),  # OUTSIDE
        make_event("TRANSFER", at_offset(-window, 0), amount=100),    # IN (t-W)
        make_event("MFS_CASHOUT", at_offset(-5), amount=200),         # IN
        make_event("CARD_TXN", at_offset(-3), amount=300),            # IN
        make_event("BILL_PAY", at_offset(0, 0), amount=400),          # IN (t)
        make_event("TRANSFER", at_offset(0, 1), amount=9999),         # OUTSIDE (t+1s)
        make_event("TRANSFER", at_offset(-1), amount=777, account_id="A-OTHER"),
        make_event("SALARY_CREDIT", at_offset(-1), amount=888),       # wrong type
        no_amt,                                                       # missing amount skipped
    ]
    assert compute_feature(name, cur, hist) == 1000 + (500 if include_current else 0)


def test_audit_f_cust_amt_60m():
    t_cur = at_offset(0)
    cur = make_event("TRANSFER", t_cur, amount=500)
    assert compute_feature("f.cust_amt_60m", cur, []) == 0
    assert compute_feature("f.cust_amt_60m", _event_missing_key("customer.id", t_cur), [make_event("TRANSFER", at_offset(-1), amount=100)]) is None

    login_with_amt = make_event("LOGIN", at_offset(-2))
    login_with_amt["amount"] = 50
    hist = [
        make_event("TRANSFER", at_offset(-60, -1), amount=999),            # OUTSIDE
        make_event("TRANSFER", at_offset(-60, 0), amount=100),             # IN (t-60m)
        make_event("LOGIN", at_offset(-5)),                                # LOGIN without amount -> skipped
        login_with_amt,                                                    # LOGIN with amount -> summed
        make_event("TRANSFER", at_offset(0, 0), amount=200, account_id="A-OTHER"),  # same customer! IN (t)
        make_event("TRANSFER", at_offset(0, 1), amount=999),               # OUTSIDE (t+1s)
        make_event("MFS_CASHOUT", at_offset(-1), amount=400),              # wrong type (only TRANSFER, LOGIN)
        make_event("TRANSFER", at_offset(-1), amount=300, cust=CUST_2),    # wrong customer
    ]
    # Current event excluded
    assert compute_feature("f.cust_amt_60m", cur, hist) == 350


def test_audit_f_out_new_sum_90m():
    t_cur = at_offset(0)
    cur = make_event("TRANSFER", t_cur, amount=500, first_seen=None)
    assert compute_feature("f.out_new_sum_90m", cur, []) == 0
    assert compute_feature("f.out_new_sum_90m", _event_missing_key("account_id", t_cur), [make_event("TRANSFER", at_offset(-1), amount=100)]) is None

    hist = [
        make_event("TRANSFER", at_offset(-90, -1), amount=999, first_seen=None),       # OUTSIDE
        make_event("TRANSFER", at_offset(-90, 0), amount=100, first_seen=None),        # IN (t-90m)
        make_event("TRANSFER", at_offset(0, 0), amount=250, first_seen=None),          # IN (t)
        make_event("TRANSFER", at_offset(0, 1), amount=999, first_seen=None),          # OUTSIDE (t+1s)
        make_event("TRANSFER", at_offset(-5), amount=700, first_seen="2026-01-01"),    # filtered out (not new)
        make_event("MFS_CASHOUT", at_offset(-5), amount=600),                          # wrong type
        make_event("TRANSFER", at_offset(-5), amount=400, account_id="A-OTHER"),       # wrong key
    ]
    # Current event excluded
    assert compute_feature("f.out_new_sum_90m", cur, hist) == 350


# --- 2d. Max features (4 keys) ---

@pytest.mark.parametrize(
    "name,typ,key,window,include_current",
    [
        ("f.card_max_120m", "CARD_TXN", "card_id", 120, True),
        ("f.card_max_30m", "CARD_TXN", "card_id", 30, False),
        ("f.cash_max_45m", "MFS_CASHOUT", "account_id", 45, False),
        ("f.tr_max_60m", "TRANSFER", "account_id", 60, False),
    ],
)
def test_audit_max_feature(name, typ, key, window, include_current):
    t_cur = at_offset(0)
    cur = make_event(typ, t_cur, amount=500)
    # Empty history: current amount if include_current, else None (missing!)
    assert compute_feature(name, cur, []) == (500 if include_current else None)
    assert compute_feature(name, _event_missing_key(key, t_cur), [make_event(typ, at_offset(-1), amount=100)]) is None

    other_typ = "BILL_PAY" if typ != "BILL_PAY" else "TRANSFER"
    hist = [
        make_event(typ, at_offset(-window, -1), amount=99999),  # OUTSIDE
        make_event(typ, at_offset(-window, 0), amount=300),     # IN (t-W)
        make_event(typ, at_offset(0, 0), amount=400),           # IN (t)
        make_event(typ, at_offset(0, 1), amount=88888),         # OUTSIDE (t+1s)
        make_event(typ, at_offset(-1), amount=77777, account_id="A-OTHER", card_id="K-OTHER"),
        make_event(other_typ, at_offset(-1), amount=66666),     # wrong type
    ]
    assert compute_feature(name, cur, hist) == (500 if include_current else 400)


# --- 2e. Latest-value features (4 keys) ---

@pytest.mark.parametrize(
    "name,types,key,field,good_val",
    [
        ("f.last_memo", ("TRANSFER",), "account_id", "memo", "rent"),
        ("f.last_out_memo", ("TRANSFER", "MFS_CASHOUT"), "account_id", "memo", "cash"),
        ("f.last_reset_method", ("PASSWORD_RESET",), "customer.id", "method", "CALL_CENTER"),
        ("f.new_device", ("DEVICE_CHANGE",), "customer.id", "new_device_id", "D-99"),
    ],
)
def test_audit_latest_feature(name, types, key, field, good_val):
    t_cur = at_offset(0)
    cur = make_event("TRANSFER", t_cur)
    # Empty -> None
    assert compute_feature(name, cur, []) is None
    # Missing key -> None
    assert compute_feature(name, _event_missing_key(key, t_cur), [make_event(types[0], at_offset(-5), **{field: good_val})]) is None

    # Latest qualifying event across the whole night (no window limit!)
    e_old = make_event(types[0], at_offset(-300), **{field: "older"})
    e_latest = make_event(types[-1], at_offset(-10), **{field: good_val})
    e_wrong_key = make_event(types[0], at_offset(-5), account_id="A-OTHER", cust=CUST_2, **{field: "wrong"})
    e_wrong_type = make_event("BILL_PAY", at_offset(-1))
    assert compute_feature(name, cur, [e_old, e_latest, e_wrong_key, e_wrong_type]) == good_val

    # Empty string "" is present (not missing)
    e_empty_str = make_event(types[0], at_offset(-2), **{field: ""})
    assert compute_feature(name, cur, [e_old, e_empty_str]) == ""

    # If the LATEST qualifying event lacks the field -> missing (None), even if an older one had it!
    e_missing_field = make_event(types[0], at_offset(-1), **{field: None})
    assert compute_feature(name, cur, [e_old, e_latest, e_missing_field]) is None


# --- 2f. Mins-since features (6 keys) ---

@pytest.mark.parametrize(
    "name,types,key,extra_kw,bad_kw",
    [
        ("f.mins_since_device_change", ("DEVICE_CHANGE",), "customer.id", {}, None),
        ("f.mins_since_fail", ("LOGIN",), "customer.id", {"success": False}, {"success": True}),
        ("f.mins_since_login", ("LOGIN",), "customer.id", {"success": True}, {"success": False}),
        ("f.mins_since_out", ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"), "account_id", {}, None),
        ("f.mins_since_reset", ("PASSWORD_RESET",), "customer.id", {}, None),
        ("f.mins_since_sim_swap", ("SIM_SWAP",), "customer.id", {}, None),
    ],
)
def test_audit_mins_since_feature(name, types, key, extra_kw, bad_kw):
    t_cur = at_offset(0)
    cur = make_event("TRANSFER", t_cur)
    # Empty -> None
    assert compute_feature(name, cur, []) is None
    # Missing key -> None
    assert compute_feature(name, _event_missing_key(key, t_cur), [make_event(types[0], at_offset(-5), **extra_kw)]) is None

    # Floor rounding: 0s -> 0, 59s -> 0, 60s -> 1, 119s -> 1, 120s -> 2
    for secs, expected_mins in ((0, 0), (59, 0), (60, 1), (119, 1), (120, 2)):
        h = [make_event(types[0], at_offset(0, -secs), **extra_kw)]
        assert compute_feature(name, cur, h) == expected_mins

    # Latest qualifying event wins; filter & wrong key & wrong type ignored
    hist = [
        make_event(types[0], at_offset(-50), **extra_kw),
        make_event(types[-1], at_offset(-12, -30), **extra_kw),  # 12m30s -> 12
        make_event(types[0], at_offset(-1), account_id="A-OTHER", cust=CUST_2, **extra_kw),
        make_event("SALARY_CREDIT", at_offset(-1)),
    ]
    if bad_kw is not None:
        hist.append(make_event(types[0], at_offset(-1), **bad_kw))
    assert compute_feature(name, cur, hist) == 12

    # Across Dhaka midnight (+06:00): 23:55:00 -> 00:05:30 = 10 full minutes
    hist_midnight = [make_event(types[0], "2026-12-10T23:55:00+06:00", **extra_kw)]
    cur_midnight = make_event("TRANSFER", "2026-12-11T00:05:30+06:00")
    assert compute_feature(name, cur_midnight, hist_midnight) == 10
