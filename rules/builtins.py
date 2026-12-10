"""Built-in facts (RL §1.5 item 2, §2)."""
from __future__ import annotations

from datetime import date
from typing import Any

from contracts import RuleCtx

from .keywords import MONEY_OUT, dhaka_date, dhaka_hour, event_time, get_path, is_int, same_value


def compute_builtin(name: str, ev: dict, ctx: RuleCtx) -> Any:
    """Value of built-in `name` for event `ev`; None means missing."""
    typ = ev.get("type")
    if typ not in MONEY_OUT:
        return None  # every built-in is money-out (or transfer) only

    if name == "account.balance":
        b = ctx.balance_before
        return b if is_int(b) else None
    if name == "txn.hour":
        return dhaka_hour(ev)
    if name == "txn.geo_is_home":
        geo, home = ev.get("geo"), get_path(ev, "customer.home_geo")
        if geo is None or home is None:
            return None
        return type(geo) is str and type(home) is str and geo == home
    if name == "txn.amount_pct_of_monthly_avg":
        amt, avg = ev.get("amount"), get_path(ev, "customer.avg_monthly_out")
        if not is_int(amt) or not is_int(avg):
            return None
        return int(amt * 100 // max(1, avg))

    if typ != "TRANSFER":
        return None
    cp = ev.get("counterparty")
    if type(cp) is not dict:
        return None
    if name == "counterparty.is_new":
        if "first_seen" not in cp:
            return None
        return cp["first_seen"] is None
    if name == "counterparty.first_seen_days":
        fs = cp.get("first_seen")
        if type(fs) is not str:
            return None
        try:
            return (date.fromisoformat(dhaka_date(ev)) - date.fromisoformat(fs)).days
        except ValueError:
            return None
    cp_acct = cp.get("account_id")
    if name == "counterparty.confirmed_fraud":
        if cp_acct is None:
            return None
        return cp_acct in ctx.confirmed_fraud_payees
    if name == "counterparty.mins_since_beneficiary_add":
        cust = get_path(ev, "customer.id")
        if cp_acct is None or cust is None:
            return None
        for e in reversed(ctx.history):
            if (
                e.get("type") == "BENEFICIARY_ADD"
                and same_value(get_path(e, "customer.id"), cust)
                and same_value(get_path(e, "beneficiary.account_id"), cp_acct)
            ):
                return (event_time(ev) - event_time(e)) // 60
        return None
    return None
