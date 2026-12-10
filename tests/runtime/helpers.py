"""Event builders and an in-process client for runtime tests."""
from __future__ import annotations

import asyncio
import copy
import itertools
from datetime import datetime, timedelta

import httpx

from app import rules_adapter
from app.main import app
from tests.runtime import stub_rules

rules_adapter.install(stub_rules.compile_ruleset, stub_rules.evaluate)

_ids = itertools.count(1)
BASE = datetime.fromisoformat("2026-12-10T22:00:00+06:00")

CUSTOMER = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000,
            "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}

# Test rules (by id) for the stub compiler.
stub_rules.EXTRA_ASTS.update({
    "T-HOLD-BIG": {"when": {"fact": "event.amount", "op": "gte", "value": 10000},
                   "decision": "HOLD", "reason": "MULE_ACTIVITY", "freeze": False, "stop": False},
    "T-DECLINE-HUGE": {"when": {"fact": "event.amount", "op": "gte", "value": 50000},
                       "decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": True,
                       "stop": True},
    "T-DECLINE-FRAUDPAYEE": {"when": {"fact": "counterparty.confirmed_fraud", "op": "eq",
                                      "value": True},
                             "decision": "DECLINE", "reason": "MULE_ACTIVITY", "freeze": False,
                             "stop": True},
})


def new_sid() -> str:
    return f"S-T{next(_ids)}"


def ts(minutes: float) -> str:
    return (BASE + timedelta(minutes=minutes)).isoformat()


def ruleset(*rule_ids: str, default=("APPROVE", "NONE"), version="R-T") -> dict:
    return {"version": version, "default": {"decision": default[0], "reason": default[1]},
            "rules": [{"id": r, "priority": 10 * (i + 1), "enabled": True, "text": f"text of {r}"}
                      for i, r in enumerate(rule_ids)]}


def start(sid: str, rules: dict | None = None, accounts=None, cap=5, gap_ms=300) -> dict:
    accounts = accounts or [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000}]
    return {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0),
            "config": {"night_start": ts(0), "night_end": ts(300), "hold_capacity_per_hour": cap,
                       "gap_timeout_ms": gap_ms, "accounts": accounts,
                       "rules": rules or ruleset()}}


def env(sid: str, seq: int, typ: str, minute: float | None = None, **fields) -> dict:
    m = seq if minute is None else minute
    return {"session_id": sid, "seq": seq, "type": typ, "ts": ts(m), "received_at": ts(m), **fields}


def transfer(sid, seq, amount, account="A-1", rail="NPSB", payee="X-9", first_seen=None,
             minute=None, customer=None, **extra) -> dict:
    return env(sid, seq, "TRANSFER", minute, customer=copy.deepcopy(customer or CUSTOMER),
               account_id=account, amount=amount, rail=rail, device_id="D-1", geo="Dhaka",
               counterparty={"account_id": payee, "bank": "B", "name": "N", "first_seen": first_seen},
               **extra)


def cashout(sid, seq, amount, account="A-1", minute=None) -> dict:
    return env(sid, seq, "MFS_CASHOUT", minute, customer=copy.deepcopy(CUSTOMER), account_id=account,
               amount=amount, agent_id="AG-1", geo="Dhaka")


def salary(sid, seq, amount, account="A-1", minute=None) -> dict:
    return env(sid, seq, "SALARY_CREDIT", minute, customer=copy.deepcopy(CUSTOMER),
               account_id=account, amount=amount, source="ACME")


def login(sid, seq, success=False, minute=None) -> dict:
    return env(sid, seq, "LOGIN", minute, customer=copy.deepcopy(CUSTOMER), device_id="D-1",
               geo="Dhaka", success=success)


def verdict(sid, seq, ref, v, minute=None) -> dict:
    return env(sid, seq, "ANALYST_VERDICT", minute, ref_seq=ref, verdict=v)


def rules_update(sid, seq, rules, minute=None) -> dict:
    return env(sid, seq, "RULES_UPDATE", minute, rules=rules)


def end(sid, seq, minute=None) -> dict:
    return env(sid, seq, "SESSION_END", minute)


ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}


class Client:
    def __init__(self, c: httpx.AsyncClient):
        self.c = c

    async def post(self, ev) -> tuple[int, dict]:
        if isinstance(ev, (bytes, str)):
            r = await self.c.post("/decide", content=ev,
                                  headers={"content-type": "application/json"})
        else:
            r = await self.c.post("/decide", json=ev)
        return r.status_code, r.json()

    async def post_raw(self, ev) -> tuple[int, bytes]:
        r = await self.c.post("/decide", json=ev)
        return r.status_code, r.content

    async def all(self, evs, stagger: float = 0.0):
        async def one(i, e):
            if stagger:
                await asyncio.sleep(i * stagger)
            return await self.post(e)
        return await asyncio.gather(*(one(i, e) for i, e in enumerate(evs)))


def run(test):
    """Run an async test body that takes a Client."""
    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            await test(Client(c))
    asyncio.run(main())
