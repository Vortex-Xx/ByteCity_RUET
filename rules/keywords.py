"""Keyword table (Rule Language §2) as data, plus shared helpers.

Everything here is pure: no session state, no I/O.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable

MONEY_IN = frozenset({"SALARY_CREDIT", "REMITTANCE_IN"})
MONEY_OUT = frozenset({"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"})
EVENT_TYPES = frozenset(
    {
        "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE",
        "LOGIN", "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE",
        "SALARY_CREDIT", "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
    }
)
DECISIONS = ("APPROVE", "HOLD", "DECLINE")
REASONS = frozenset(
    {
        "ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
        "CARD_TESTING", "DORMANT_REACTIVATION", "NONE",
    }
)
OPERATORS = frozenset(
    {"eq", "neq", "gt", "gte", "lt", "lte", "in", "not_in", "contains_any", "is_missing"}
)

# Event fields listed in the keyword table. event.<any path> is legal (RL §1.5),
# this list is only used to give the LLM and the verifier a vocabulary.
EVENT_FIELDS = (
    "event.type", "event.amount", "event.account_id", "event.customer.id",
    "event.customer.segment", "event.customer.age_band", "event.customer.account_age_days",
    "event.customer.last_active_days", "event.customer.avg_monthly_out",
    "event.customer.home_geo", "event.geo", "event.device_id", "event.rail", "event.memo",
    "event.counterparty.account_id", "event.counterparty.bank", "event.counterparty.name",
    "event.counterparty.first_seen", "event.agent_id", "event.card_id", "event.merchant.id",
    "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method",
    "event.beneficiary.account_id", "event.beneficiary.bank", "event.beneficiary.name",
    "event.ref_seq", "event.verdict",
)

BUILTIN_KEYS = frozenset(
    {
        "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
        "counterparty.is_new", "counterparty.first_seen_days",
        "counterparty.confirmed_fraud", "counterparty.mins_since_beneficiary_add",
    }
)

_MISSING = object()


def get_path(obj: Any, path: str) -> Any:
    """Dotted lookup. Absent, null, or through a non-object -> None (missing)."""
    cur = obj
    for part in path.split("."):
        if type(cur) is not dict or part not in cur:
            return None
        cur = cur[part]
    return cur


def is_int(x: Any) -> bool:
    """A JSON number that is not a boolean (RL §1.4: booleans are not numbers)."""
    return type(x) is int or type(x) is float


def same_value(a: Any, b: Any) -> bool:
    """JSON equality with strict types: True != 1, "1" != 1."""
    if a is None or b is None:
        return False
    if type(a) is bool or type(b) is bool:
        return type(a) is bool and type(b) is bool and a == b
    if is_int(a) and is_int(b):
        return a == b
    return type(a) is type(b) and a == b


def type_tag(x: Any) -> tuple[str, Any]:
    """Hashable key for 'different values of X (values of different types differ)'."""
    if type(x) is bool:
        return ("b", x)
    if is_int(x):
        return ("n", x)
    if type(x) is str:
        return ("s", x)
    return ("o", repr(x))


_TS_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+06:00$")


def event_time(ev: dict) -> int:
    """Epoch seconds of ev.ts. Uses Dev 1's pre-parsed `_t` when present."""
    t = ev.get("_t")
    if type(t) is int:
        return t
    return int(datetime.fromisoformat(ev["ts"]).timestamp())


def dhaka_hour(ev: dict) -> int:
    # ts is always +06:00 (validated), so the wall-clock hour is in the string.
    return int(ev["ts"][11:13])


def dhaka_date(ev: dict) -> str:
    return ev["ts"][:10]


# --------------------------------------------------------------------------
# Feature registry (RL §1.6 + §2). One row per keyword; features.py computes.
# --------------------------------------------------------------------------

OUT_TYPES = MONEY_OUT


def _fail(e: dict) -> bool:
    return e.get("success") is False


def _ok(e: dict) -> bool:
    return e.get("success") is True


def _amt_gte_10000(e: dict) -> bool:
    a = e.get("amount")
    return is_int(a) and a >= 10000


def _amt_lte_100(e: dict) -> bool:
    a = e.get("amount")
    return is_int(a) and a <= 100


def _first_seen_missing(e: dict) -> bool:
    return get_path(e, "counterparty.first_seen") is None


@dataclass(frozen=True)
class Feature:
    name: str
    kind: str  # count | distinct | sum | max | latest | mins_since
    types: frozenset[str]
    key: str  # path shared with the current event
    window: int | None = None  # minutes; None = whole night
    include_current: bool = False
    value: str | None = None  # path for distinct/sum/max/latest
    filter: Callable[[dict], bool] | None = None
    empty_zero: bool = True  # value when nothing counts: 0, else missing


def _f(name, kind, types, key, **kw) -> Feature:
    return Feature(name=name, kind=kind, types=frozenset(types), key=key, **kw)


ACC, CUST, CARD, DEV, CP = "account_id", "customer.id", "card_id", "device_id", "counterparty.account_id"
CASH, BILL, CTXN, TR, LOGIN = {"MFS_CASHOUT"}, {"BILL_PAY"}, {"CARD_TXN"}, {"TRANSFER"}, {"LOGIN"}

_FEATURES: list[Feature] = [
    _f("f.agents_90m", "distinct", CASH, ACC, window=90, include_current=True, value="agent_id"),
    _f("f.bills_20m", "count", BILL, ACC, window=20),
    _f("f.card_30m", "count", CTXN, CARD, window=30),
    _f("f.card_cnt_5m", "count", CTXN, CARD, window=5),
    _f("f.card_count_10m", "count", CTXN, CARD, window=10),
    _f("f.card_max_120m", "max", CTXN, CARD, window=120, include_current=True, value="amount", empty_zero=False),
    _f("f.card_max_30m", "max", CTXN, CARD, window=30, value="amount", empty_zero=False),
    _f("f.card_txn_15m", "count", CTXN, CARD, window=15),
    _f("f.cash_count_60m", "count", CASH, CUST, window=60),
    _f("f.cash_max_45m", "max", CASH, ACC, window=45, value="amount", empty_zero=False),
    _f("f.cashouts_10m", "count", CASH, ACC, window=10),
    _f("f.cp_senders_30m", "distinct", TR, CP, window=30, include_current=True, value="account_id"),
    _f("f.cust_amt_60m", "sum", TR | LOGIN, CUST, window=60, value="amount"),
    _f("f.dev_big_60m", "count", TR | CASH, DEV, window=60, filter=_amt_gte_10000),
    _f("f.dev_fail_30m", "count", LOGIN, DEV, window=30, filter=_fail),
    _f("f.dev_people_60m", "distinct", LOGIN | TR, DEV, window=60, value="customer.id"),
    _f("f.devices_60m", "distinct", LOGIN, CUST, window=60, value="device_id"),
    _f("f.failed_25m", "count", LOGIN, CUST, window=25, filter=_fail),
    *[_f(f"f.failed_logins_{n}m", "count", LOGIN, CUST, window=n, filter=_fail) for n in (20, 30, 45, 60)],
    _f("f.last_memo", "latest", TR, ACC, value="memo", empty_zero=False),
    _f("f.last_out_memo", "latest", TR | CASH, ACC, value="memo", empty_zero=False),
    _f("f.last_reset_method", "latest", {"PASSWORD_RESET"}, CUST, value="method", empty_zero=False),
    _f("f.mins_since_device_change", "mins_since", {"DEVICE_CHANGE"}, CUST, empty_zero=False),
    _f("f.mins_since_fail", "mins_since", LOGIN, CUST, filter=_fail, empty_zero=False),
    _f("f.mins_since_login", "mins_since", LOGIN, CUST, filter=_ok, empty_zero=False),
    _f("f.mins_since_out", "mins_since", OUT_TYPES, ACC, empty_zero=False),
    _f("f.mins_since_reset", "mins_since", {"PASSWORD_RESET"}, CUST, empty_zero=False),
    _f("f.mins_since_sim_swap", "mins_since", {"SIM_SWAP"}, CUST, empty_zero=False),
    _f("f.new_device", "latest", {"DEVICE_CHANGE"}, CUST, value="new_device_id", empty_zero=False),
    _f("f.out_cnt_60m", "count", OUT_TYPES, ACC, window=60),
    *[_f(f"f.out_count_{n}m", "count", OUT_TYPES, ACC, window=n) for n in (10, 15, 20, 25, 30)],
    _f("f.out_new_sum_90m", "sum", TR, ACC, window=90, value="amount", filter=_first_seen_missing),
    _f("f.out_sum_30m_inc", "sum", OUT_TYPES, ACC, window=30, include_current=True, value="amount"),
    *[_f(f"f.out_sum_{n}m", "sum", OUT_TYPES, ACC, window=n, value="amount") for n in (15, 30, 60, 90)],
    _f("f.payers_60m", "distinct", TR, CP, window=60, value="account_id"),
    _f("f.senders_15m", "distinct", TR, CP, window=15, include_current=True, value="account_id"),
    _f("f.senders_to_cp_60m", "distinct", TR, CP, window=60, include_current=True, value="account_id"),
    _f("f.small_card_10m", "count", CTXN, CARD, window=10, filter=_amt_lte_100),
    _f("f.tr_max_60m", "max", TR, ACC, window=60, value="amount", empty_zero=False),
]

FEATURES: dict[str, Feature] = {f.name: f for f in _FEATURES}
assert len(FEATURES) == len(_FEATURES), "duplicate feature name"


def is_known_key(key: str) -> bool:
    """True if `key` is a keyword of the table (event.* paths always are)."""
    if type(key) is not str:
        return False
    if key.startswith("event.") and len(key) > 6 and not key.startswith("event._"):
        return True
    return key in BUILTIN_KEYS or key in FEATURES


def is_reported_fact(key: str) -> bool:
    """Keys echoed in `facts`: built-ins and features only (PS §8.2)."""
    return key in BUILTIN_KEYS or key in FEATURES
