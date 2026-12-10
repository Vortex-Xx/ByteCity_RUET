"""Request validation (Problem Statement 7 and 8.4). Pure functions, no session state.

Every type check uses `type(x) is ...` because in Python `bool` is a subclass of `int`.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from typing import Any

import orjson

from contracts import MONEY_IN, MONEY_OUT

DHAKA = timezone(timedelta(hours=6))
TS_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d\d-\d\d$")

EVENT_TYPES = {
    "ANALYST_VERDICT", "BENEFICIARY_ADD", "BILL_PAY", "CARD_TXN", "DEVICE_CHANGE", "LOGIN",
    "MFS_CASHOUT", "PASSWORD_RESET", "REMITTANCE_IN", "RULES_UPDATE", "SALARY_CREDIT",
    "SESSION_END", "SESSION_START", "SIM_SWAP", "TRANSFER",
}
MONEY_TYPES = MONEY_IN | MONEY_OUT
SEGMENTS = {"STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"}
AGE_BANDS = {"18-25", "26-35", "36-45", "46-59", "60+"}
RAILS = {"NPSB", "BEFTN", "RTGS", "INTERNAL"}
ENTRY_MODES = {"ONLINE", "POS"}
VERDICTS = {"FRAUD", "LEGIT"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}


class ValidationError(Exception):
    def __init__(self, code: str, status: int = 400, detail: str = ""):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.status = status
        self.detail = detail


def _missing(path: str) -> ValidationError:
    return ValidationError("MISSING_FIELD", detail=path)


def _invalid(path: str) -> ValidationError:
    return ValidationError("INVALID_FIELD", detail=path)


def parse_body(raw: bytes) -> dict:
    """Bytes -> JSON object, or MALFORMED_JSON."""
    try:
        obj = orjson.loads(raw)
    except orjson.JSONDecodeError:
        # orjson rejects integers above 64 bits; the spec allows larger whole numbers.
        try:
            obj = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            raise ValidationError("MALFORMED_JSON") from None
    if type(obj) is not dict:
        raise ValidationError("MALFORMED_JSON")
    return obj


def parse_ts(value: str) -> int:
    """'YYYY-MM-DDTHH:MM:SS+06:00' -> epoch seconds. Raises ValueError."""
    if not TS_RE.match(value):
        raise ValueError(value)
    return int(datetime.fromisoformat(value).timestamp())


# ---- field helpers -----------------------------------------------------------------------

def _get(obj: dict, key: str, path: str) -> Any:
    v = obj.get(key)
    if v is None:
        raise _missing(path)
    return v


def _str(obj: dict, key: str, path: str) -> str:
    v = _get(obj, key, path)
    if type(v) is not str:
        raise _invalid(path)
    return v


def _int(obj: dict, key: str, path: str, minimum: int | None = None) -> int:
    v = _get(obj, key, path)
    if type(v) is not int or (minimum is not None and v < minimum):
        raise _invalid(path)
    return v


def _bool(obj: dict, key: str, path: str) -> bool:
    v = _get(obj, key, path)
    if type(v) is not bool:
        raise _invalid(path)
    return v


def _enum(obj: dict, key: str, path: str, allowed: set[str]) -> str:
    v = _str(obj, key, path)
    if v not in allowed:
        raise _invalid(path)
    return v


def _obj(obj: dict, key: str, path: str) -> dict:
    v = _get(obj, key, path)
    if type(v) is not dict:
        raise _invalid(path)
    return v


def _ts(obj: dict, key: str, path: str) -> int:
    v = _str(obj, key, path)
    try:
        return parse_ts(v)
    except ValueError:
        raise _invalid(path) from None


def _customer(ev: dict) -> None:
    c = _obj(ev, "customer", "customer")
    _str(c, "id", "customer.id")
    _enum(c, "segment", "customer.segment", SEGMENTS)
    _enum(c, "age_band", "customer.age_band", AGE_BANDS)
    _int(c, "account_age_days", "customer.account_age_days", 0)
    _int(c, "last_active_days", "customer.last_active_days", 0)
    _int(c, "avg_monthly_out", "customer.avg_monthly_out", 0)
    _str(c, "home_geo", "customer.home_geo")


def _optional_memo(ev: dict) -> None:
    v = ev.get("memo")
    if v is not None and type(v) is not str:
        raise _invalid("memo")


def _ruleset(obj: dict, key: str, path: str) -> dict:
    """Rulesets are always well-formed (RL 1.1); check only the shape we read."""
    rs = _obj(obj, key, path)
    d = _obj(rs, "default", f"{path}.default")
    _enum(d, "decision", f"{path}.default.decision", DECISIONS)
    _str(d, "reason", f"{path}.default.reason")
    rules = _get(rs, "rules", f"{path}.rules")
    if type(rules) is not list:
        raise _invalid(f"{path}.rules")
    return rs


def _config(ev: dict) -> None:
    cfg = _obj(ev, "config", "config")
    _ts(cfg, "night_start", "config.night_start")
    _ts(cfg, "night_end", "config.night_end")
    _int(cfg, "hold_capacity_per_hour", "config.hold_capacity_per_hour", 0)
    _int(cfg, "gap_timeout_ms", "config.gap_timeout_ms", 0)
    accounts = _get(cfg, "accounts", "config.accounts")
    if type(accounts) is not list:
        raise _invalid("config.accounts")
    for i, a in enumerate(accounts):
        p = f"config.accounts[{i}]"
        if type(a) is not dict:
            raise _invalid(p)
        _str(a, "account_id", f"{p}.account_id")
        _str(a, "customer_id", f"{p}.customer_id")
        _int(a, "balance", f"{p}.balance")
    _ruleset(cfg, "rules", "config.rules")


# ---- per-type field validation (Problem Statement 7.3) -------------------------------------

def _v_transfer(ev: dict) -> None:
    _customer(ev)
    _str(ev, "account_id", "account_id")
    _int(ev, "amount", "amount", 1)
    _enum(ev, "rail", "rail", RAILS)
    _str(ev, "device_id", "device_id")
    _str(ev, "geo", "geo")
    cp = _obj(ev, "counterparty", "counterparty")
    _str(cp, "account_id", "counterparty.account_id")
    _str(cp, "bank", "counterparty.bank")
    _str(cp, "name", "counterparty.name")
    if "first_seen" not in cp:  # key required, value may be null
        raise _missing("counterparty.first_seen")
    fs = cp["first_seen"]
    if fs is not None:
        if type(fs) is not str or not DATE_RE.match(fs):
            raise _invalid("counterparty.first_seen")
        try:
            datetime.strptime(fs, "%Y-%m-%d")
        except ValueError:
            raise _invalid("counterparty.first_seen") from None
    _optional_memo(ev)


def _v_card(ev: dict) -> None:
    _customer(ev)
    _str(ev, "account_id", "account_id")
    _int(ev, "amount", "amount", 1)
    _str(ev, "card_id", "card_id")
    m = _obj(ev, "merchant", "merchant")
    _str(m, "id", "merchant.id")
    _str(m, "category", "merchant.category")
    _str(m, "country", "merchant.country")
    _enum(ev, "entry_mode", "entry_mode", ENTRY_MODES)


def _v_cashout(ev: dict) -> None:
    _customer(ev)
    _str(ev, "account_id", "account_id")
    _int(ev, "amount", "amount", 1)
    _str(ev, "agent_id", "agent_id")
    _str(ev, "geo", "geo")
    _optional_memo(ev)


def _v_bill(ev: dict) -> None:
    _customer(ev)
    _str(ev, "account_id", "account_id")
    _int(ev, "amount", "amount", 1)
    _str(ev, "biller_category", "biller_category")


def _v_salary(ev: dict) -> None:
    _customer(ev)
    _str(ev, "account_id", "account_id")
    _int(ev, "amount", "amount", 1)
    _str(ev, "source", "source")


def _v_remit(ev: dict) -> None:
    _customer(ev)
    _str(ev, "account_id", "account_id")
    _int(ev, "amount", "amount", 1)
    _str(ev, "source_country", "source_country")


def _v_login(ev: dict) -> None:
    _customer(ev)
    _str(ev, "device_id", "device_id")
    _str(ev, "geo", "geo")
    _bool(ev, "success", "success")


def _v_device_change(ev: dict) -> None:
    _customer(ev)
    _str(ev, "old_device_id", "old_device_id")
    _str(ev, "new_device_id", "new_device_id")


def _v_reset(ev: dict) -> None:
    _customer(ev)
    _str(ev, "device_id", "device_id")
    _str(ev, "method", "method")


def _v_benef(ev: dict) -> None:
    _customer(ev)
    b = _obj(ev, "beneficiary", "beneficiary")
    _str(b, "account_id", "beneficiary.account_id")
    _str(b, "bank", "beneficiary.bank")
    _str(b, "name", "beneficiary.name")


def _v_verdict(ev: dict) -> None:
    _int(ev, "ref_seq", "ref_seq", 1)
    _enum(ev, "verdict", "verdict", VERDICTS)


VALIDATORS = {
    "TRANSFER": _v_transfer,
    "CARD_TXN": _v_card,
    "MFS_CASHOUT": _v_cashout,
    "BILL_PAY": _v_bill,
    "SALARY_CREDIT": _v_salary,
    "REMITTANCE_IN": _v_remit,
    "LOGIN": _v_login,
    "DEVICE_CHANGE": _v_device_change,
    "PASSWORD_RESET": _v_reset,
    "BENEFICIARY_ADD": _v_benef,
    "SIM_SWAP": _customer,
    "ANALYST_VERDICT": _v_verdict,
    "SESSION_START": _config,
    "RULES_UPDATE": lambda ev: _ruleset(ev, "rules", "rules"),
    "SESSION_END": lambda ev: None,
}


def validate_event(ev: dict) -> None:
    """Envelope + type fields. Session/account checks happen in the registry (they need state).

    On success sets ev["_t"] = epoch seconds of ts.
    """
    # type first: an unknown type cannot be checked field by field.
    t = ev.get("type")
    if t is None:
        raise _missing("type")
    if type(t) is not str or t not in EVENT_TYPES:
        raise ValidationError("UNKNOWN_TYPE", detail=str(t))
    _str(ev, "session_id", "session_id")
    _int(ev, "seq", "seq", 1)
    t_epoch = _ts(ev, "ts", "ts")
    _ts(ev, "received_at", "received_at")
    VALIDATORS[t](ev)
    ev["_t"] = t_epoch


def check_accounts(ev: dict, accounts: dict[str, int]) -> None:
    """UNKNOWN_ACCOUNT (8.4): a money event's account_id, or an INTERNAL transfer's payee."""
    if ev["type"] not in MONEY_TYPES:
        return
    if ev["account_id"] not in accounts:
        raise ValidationError("UNKNOWN_ACCOUNT", detail=ev["account_id"])
    if ev["type"] == "TRANSFER" and ev["rail"] == "INTERNAL":
        cp = ev["counterparty"]["account_id"]
        if cp not in accounts:
            raise ValidationError("UNKNOWN_ACCOUNT", detail=cp)


def canonical(ev: dict) -> bytes:
    """Payload identity for duplicate detection: everything except received_at (BLUEPRINT A4)."""
    body = {k: v for k, v in ev.items() if k not in ("received_at", "_t")}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
