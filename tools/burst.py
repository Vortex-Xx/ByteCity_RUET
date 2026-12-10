"""Burst load test against a running service (BLUEPRINT M5): N sessions at once, each with a
30-request rush of withdrawals on one account, sent in reverse seq order. Works with any
ruleset that approves small cash-outs (the default APPROVE ruleset is used).

    python tools/burst.py --url https://your-service --sessions 3 --rush 30
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

CUST = {"id": "C-1", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 1000,
        "last_active_days": 1, "avg_monthly_out": 30000, "home_geo": "Rajshahi"}


def ts(m: int) -> str:
    return f"2026-12-10T{22 + m // 60:02d}:{m % 60:02d}:00+06:00"


async def one_session(c: httpx.AsyncClient, rush: int, lat: list[float]) -> list[str]:
    sid = f"BURST-{uuid.uuid4().hex[:8]}"
    start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": ts(0), "received_at": ts(0),
             "config": {"night_start": ts(0), "night_end": ts(59), "hold_capacity_per_hour": 5,
                        "gap_timeout_ms": 1500,
                        "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 10000}],
                        "rules": {"version": "B", "default": {"decision": "APPROVE", "reason": "NONE"},
                                  "rules": []}}}
    r = await c.post("/decide", json=start)
    if r.status_code != 200:
        return [f"{sid} start: {r.status_code} {r.text}"]
    evs = [{"session_id": sid, "seq": s, "type": "MFS_CASHOUT", "ts": ts(1), "received_at": ts(1),
            "customer": CUST, "account_id": "A-1", "amount": 1000, "agent_id": "AG", "geo": "Dhaka"}
           for s in range(2, rush + 2)]

    async def send(ev):
        t0 = time.monotonic()
        resp = await c.post("/decide", json=ev)
        lat.append(time.monotonic() - t0)
        return ev["seq"], resp.status_code, resp.json()

    res = await asyncio.gather(*(send(e) for e in reversed(evs)))
    errs = []
    for seq, status, body in sorted(res):
        want = "APPROVE" if seq <= 11 else "DECLINE"
        if status != 200 or body.get("decision") != want or body.get("balance_after", -1) < 0:
            errs.append(f"{sid} seq {seq}: {status} {body}")
    return errs


async def main(url: str, sessions: int, rush: int) -> int:
    lat: list[float] = []
    async with httpx.AsyncClient(base_url=url.rstrip("/"), timeout=10) as c:
        out = await asyncio.gather(*(one_session(c, rush, lat) for _ in range(sessions)))
    errs = [e for o in out for e in o]
    for e in errs[:20]:
        print(e)
    lat.sort()
    if lat:
        print(f"{len(lat)} requests: p50 {lat[len(lat) // 2] * 1000:.0f} ms, "
              f"p95 {lat[int(len(lat) * 0.95)] * 1000:.0f} ms, max {lat[-1] * 1000:.0f} ms")
    print("OK" if not errs else f"{len(errs)} errors")
    return 1 if errs else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--sessions", type=int, default=3)
    ap.add_argument("--rush", type=int, default=30)
    a = ap.parse_args()
    sys.exit(asyncio.run(main(a.url, a.sessions, a.rush)))
