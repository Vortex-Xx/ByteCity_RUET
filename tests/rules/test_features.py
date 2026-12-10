from contracts import RuleCtx
from rules.builtins import compute_builtin
from rules.features import compute_feature
from rules.keywords import FEATURES

CUST = {"id": "C-1", "home_geo": "Rajshahi", "avg_monthly_out": 30000}


def ts(h, m, s=0):
    return f"2026-12-10T{h:02d}:{m:02d}:{s:02d}+06:00"


def tr(t, amt=1000, acct="A-1", cp="X-1", dev="D-1", first_seen=None, memo=None, cust=CUST):
    e = {"type": "TRANSFER", "ts": t, "account_id": acct, "amount": amt, "device_id": dev, "geo": "Dhaka",
         "customer": cust, "counterparty": {"account_id": cp, "first_seen": first_seen}}
    if memo is not None:
        e["memo"] = memo
    return e


def login(t, ok, dev="D-1", cust=CUST):
    return {"type": "LOGIN", "ts": t, "customer": cust, "device_id": dev, "geo": "Dhaka", "success": ok}


def card(t, amt, card_id="K-1"):
    return {"type": "CARD_TXN", "ts": t, "account_id": "A-1", "amount": amt, "card_id": card_id, "customer": CUST}


def test_registry_complete():
    assert len(FEATURES) == 49  # 38 rows, {N} rows expanded


def test_window_edges_inclusive():
    hist = [tr(ts(22, 0)), tr(ts(22, 0, 1)), tr(ts(22, 9, 59))]
    cur = tr(ts(22, 10))
    assert compute_feature("f.out_count_10m", cur, hist) == 3  # 22:00:00 is exactly t-10m
    assert compute_feature("f.out_count_10m", tr(ts(22, 10, 1)), hist) == 2


def test_current_excluded_vs_included():
    cur = tr(ts(22, 10), amt=500)
    hist = [tr(ts(22, 5), amt=100)]
    assert compute_feature("f.out_sum_30m", cur, hist) == 100
    assert compute_feature("f.out_sum_30m_inc", cur, hist) == 600


def test_key_scoping_and_missing_key():
    hist = [tr(ts(22, 5), acct="A-2")]
    assert compute_feature("f.out_count_10m", tr(ts(22, 10)), hist) == 0
    assert compute_feature("f.card_30m", tr(ts(22, 10)), hist) is None  # transfer has no card_id


def test_failed_logins_and_mins_since():
    hist = [login(ts(22, 40), False), login(ts(23, 3), False), login(ts(23, 4), True),
            {"type": "SIM_SWAP", "ts": ts(23, 5), "customer": CUST}]
    cur = tr(ts(23, 20))
    assert compute_feature("f.failed_logins_45m", cur, hist) == 2
    assert compute_feature("f.failed_25m", cur, hist) == 1
    assert compute_feature("f.mins_since_sim_swap", cur, hist) == 15
    assert compute_feature("f.mins_since_fail", tr(ts(23, 5, 59)), hist) == 2
    assert compute_feature("f.mins_since_login", cur, hist) == 16
    assert compute_feature("f.mins_since_reset", cur, hist) is None
    assert compute_feature("f.failed_logins_15m", cur, hist) is None  # not in the table


def test_distinct_max_small_and_empty():
    hist = [tr(ts(22, 0), acct="A-1", cp="X-9"), tr(ts(22, 1), acct="A-2", cp="X-9"),
            tr(ts(22, 2), acct="A-2", cp="X-9")]
    cur = tr(ts(22, 10), acct="A-3", cp="X-9")
    assert compute_feature("f.payers_60m", cur, hist) == 2
    assert compute_feature("f.senders_to_cp_60m", cur, hist) == 3  # current counts
    cards = [card(ts(22, 0), 50), card(ts(22, 5), 101), card(ts(22, 6), 100)]
    assert compute_feature("f.small_card_10m", card(ts(22, 10), 1), cards) == 2
    assert compute_feature("f.card_max_30m", card(ts(22, 10), 999), cards) == 101
    assert compute_feature("f.card_max_120m", card(ts(22, 10), 999), cards) == 999
    assert compute_feature("f.card_max_30m", card(ts(22, 10), 5, "K-2"), cards) is None
    assert compute_feature("f.bills_20m", card(ts(22, 10), 5), cards) == 0


def test_latest_memo_and_cust_amt():
    hist = [tr(ts(22, 0), memo="first"), tr(ts(22, 5)), login(ts(22, 6), True)]
    assert compute_feature("f.last_memo", tr(ts(22, 10)), hist) is None  # latest has no memo
    assert compute_feature("f.last_memo", tr(ts(22, 10)), hist[:1]) == "first"
    assert compute_feature("f.cust_amt_60m", tr(ts(22, 10)), hist) == 2000  # login skipped


def test_out_new_sum_and_dev_big():
    hist = [tr(ts(22, 0), amt=10000), tr(ts(22, 1), amt=5000, first_seen="2026-01-01")]
    cur = tr(ts(22, 10))
    assert compute_feature("f.out_new_sum_90m", cur, hist) == 10000
    assert compute_feature("f.dev_big_60m", cur, hist) == 1


def test_builtins():
    ctx = RuleCtx([{"type": "BENEFICIARY_ADD", "ts": ts(22, 0), "customer": CUST,
                    "beneficiary": {"account_id": "X-1"}}], 80000, frozenset({"X-1"}))
    cur = tr("2026-12-11T00:30:59+06:00", amt=15000, first_seen="2026-12-01")
    assert compute_builtin("account.balance", cur, ctx) == 80000
    assert compute_builtin("txn.hour", cur, ctx) == 0
    assert compute_builtin("txn.geo_is_home", cur, ctx) is False
    assert compute_builtin("txn.amount_pct_of_monthly_avg", cur, ctx) == 50
    assert compute_builtin("counterparty.is_new", cur, ctx) is False
    assert compute_builtin("counterparty.first_seen_days", cur, ctx) == 10  # Dhaka calendar date
    assert compute_builtin("counterparty.confirmed_fraud", cur, ctx) is True
    assert compute_builtin("counterparty.mins_since_beneficiary_add", cur, ctx) == 150
    assert compute_builtin("counterparty.is_new", card(ts(22, 0), 5), ctx) is None
    assert compute_builtin("account.balance", login(ts(22, 0), True), ctx) is None
    zero_avg = tr(ts(22, 0), amt=7, cust={**CUST, "avg_monthly_out": 0})
    assert compute_builtin("txn.amount_pct_of_monthly_avg", zero_avg, ctx) == 700
