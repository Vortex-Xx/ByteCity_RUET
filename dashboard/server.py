"""Night Watch test dashboard: a local page that exercises a running service and explains
every result in plain language. It is a checking tool for the team, not part of the graded
service, and it never changes the service.

    python dashboard/server.py                                   # checks production
    python dashboard/server.py --url http://127.0.0.1:8000       # checks a local server
    then open http://127.0.0.1:8800

Every check talks to the service only through its public API (GET /health, POST /decide).
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import pathlib
import sys
import time
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402

from tools.replay import _groups  # noqa: E402  (read-only reuse of Dev 1's replay order)

DEFAULT_URL = "https://bytecity-ruet.onrender.com"
NIGHT0 = json.loads((ROOT / "fixtures" / "Night_Watch_Night_0.json").read_text(encoding="utf-8"))
CUST = {"id": "C-9", "segment": "SALARIED", "age_band": "26-35", "avg_monthly_out": 30000,
        "home_geo": "Rajshahi", "account_age_days": 1460, "last_active_days": 1}

app = FastAPI(title="Night Watch dashboard")
TARGET = {"url": DEFAULT_URL}


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(base_url=TARGET["url"].rstrip("/"), timeout=15)


async def _post(c: httpx.AsyncClient, ev: dict | str) -> dict:
    t0 = time.monotonic()
    if isinstance(ev, str):
        r = await c.post("/decide", content=ev, headers={"content-type": "application/json"})
    else:
        r = await c.post("/decide", json=ev)
    ms = round((time.monotonic() - t0) * 1000)
    try:
        body = r.json()
    except ValueError:
        body = {"raw": r.text[:300]}
    return {"status": r.status_code, "body": body, "ms": ms}


def _ts(minute: int) -> str:
    """Minutes after 22:00 Dhaka time on the demo night."""
    h, m = divmod(22 * 60 + minute, 60)
    day = 10 + h // 24
    return f"2026-12-{day:02d}T{h % 24:02d}:{m:02d}:00+06:00"


def describe(ev: dict) -> str:
    """One plain-English line for an event."""
    t = ev.get("type")
    if t == "SESSION_START":
        rules = ev["config"]["rules"]["rules"]
        accts = ", ".join(f"{a['account_id']} with {a['balance']:,} Taka" for a in ev["config"]["accounts"])
        return f"The night starts. Account {accts}. {len(rules)} fraud rule(s) are loaded and compiled from English."
    if t == "RULES_UPDATE":
        return f"The risk desk replaces the rules with version {ev['rules']['version']} ({len(ev['rules']['rules'])} rule(s), compiled from English)."
    if t == "LOGIN":
        return f"Customer {ev['customer']['id']} tries to log in from {ev.get('geo')}: {'success' if ev.get('success') else 'FAILED'}."
    if t == "SIM_SWAP":
        return f"Customer {ev['customer']['id']}'s SIM card is swapped (a classic account-takeover sign)."
    if t == "TRANSFER":
        cp = ev.get("counterparty", {})
        new = "a payee never paid before" if cp.get("first_seen") is None else "a known payee"
        return f"Transfer of {ev['amount']:,} Taka from {ev['account_id']} to {cp.get('name')} ({new}). Memo: \"{ev.get('memo')}\"."
    if t == "MFS_CASHOUT":
        return f"Mobile cash-out of {ev['amount']:,} Taka from {ev['account_id']}."
    if t == "SESSION_END":
        return "The night ends."
    return t or "?"


def _diffs(expected: dict, got: dict) -> list[str]:
    out = []
    for k in sorted(set(expected) | set(got)):
        if k != "explanation" and expected.get(k) != got.get(k):
            out.append(f"{k}: expected {json.dumps(expected.get(k), ensure_ascii=False)}, got {json.dumps(got.get(k), ensure_ascii=False)}")
    return out


@app.get("/")
async def index():
    return FileResponse(pathlib.Path(__file__).parent / "index.html")


@app.get("/api/examples")
async def examples():
    """The official Night 0 rule texts, as starting points for the custom-rule check."""
    r2 = next(d["event"] for d in NIGHT0["deliveries"] if d["event"]["type"] == "RULES_UPDATE")["rules"]["rules"]
    return {"rules": [r["text"] for r in r2]}


@app.get("/api/target")
async def target():
    return TARGET


@app.post("/api/target")
async def set_target(body: dict):
    url = str(body.get("url", "")).strip()
    if url.startswith(("http://", "https://")):
        TARGET["url"] = url.rstrip("/")
    return TARGET


@app.get("/api/health")
async def health():
    t0 = time.monotonic()
    try:
        async with _client() as c:
            r = await c.get("/health")
        return {"ok": r.status_code == 200 and r.json().get("status") == "ok",
                "status": r.status_code, "ms": round((time.monotonic() - t0) * 1000)}
    except Exception as exc:  # noqa: BLE001 - shown to the user
        return {"ok": False, "error": str(exc), "ms": round((time.monotonic() - t0) * 1000)}


@app.post("/api/night0")
async def night0():
    """The official practice night, sent the way the grader sends it (seq 4 before 3)."""
    sid = f"DASH-N0-{uuid.uuid4().hex[:6]}"
    steps = []
    async with _client() as c:
        for g in _groups(NIGHT0):
            evs = []
            for d in g:
                ev = copy.deepcopy(d["event"])
                ev["session_id"] = sid
                evs.append(ev)

            async def send(i: int, ev: dict):
                await asyncio.sleep(i * 0.05)
                return await _post(c, ev)

            got = await asyncio.gather(*(send(i, e) for i, e in enumerate(evs)))
            for d, ev, res in zip(g, evs, got):
                diffs = _diffs(d["body"], res["body"])
                if res["status"] != d["status"]:
                    diffs.insert(0, f"status: expected {d['status']}, got {res['status']}")
                steps.append({
                    "seq": ev["seq"], "type": ev["type"], "text": describe(ev),
                    "out_of_order": d.get("wave") == "ooo", "sent_order": len(steps) + 1,
                    "expected": {"status": d["status"], "body": d["body"]},
                    "got": res, "pass": not diffs, "diffs": diffs, "event": ev,
                })
    return {"session": sid, "steps": steps, "passed": sum(s["pass"] for s in steps), "total": len(steps)}


@app.post("/api/scenario")
async def scenario(body: dict):
    """A custom night: your rules + a story (failed logins, SIM swap) + one transfer."""
    sid = f"DASH-SC-{uuid.uuid4().hex[:6]}"
    balance = int(body.get("balance", 80000))
    rules = [{"id": f"R-{i + 1}", "priority": 10 * (i + 1), "enabled": True, "text": t.strip()}
             for i, t in enumerate(body.get("rules", [])) if t.strip()]
    amount = int(body.get("amount", 15000))
    failed = max(0, min(10, int(body.get("failed_logins", 0))))
    swap = body.get("sim_swap_minutes_ago")
    new_payee = bool(body.get("new_payee", True))
    memo = body.get("memo") or None
    t_tx = 80  # transfer at 23:20
    evs: list[dict] = [{
        "session_id": sid, "seq": 1, "type": "SESSION_START", "ts": _ts(30), "received_at": _ts(30),
        "config": {"night_start": _ts(30), "night_end": _ts(360), "hold_capacity_per_hour": 5,
                   "gap_timeout_ms": 1500,
                   "accounts": [{"account_id": "A-9", "customer_id": "C-9", "balance": balance}],
                   "rules": {"version": "DASH", "default": {"decision": "APPROVE", "reason": "NONE"},
                             "rules": rules}}}]
    story = []
    for i in range(failed):
        story.append((t_tx - 30 + i, {"type": "LOGIN", "customer": CUST, "device_id": "D-1", "geo": "Dhaka", "success": False}))
    if swap not in (None, ""):
        story.append((t_tx - max(0, min(300, int(swap))), {"type": "SIM_SWAP", "customer": CUST}))
    story.sort(key=lambda x: x[0])
    for m, ev in story:
        evs.append({"session_id": sid, "seq": len(evs) + 1, "ts": _ts(m), "received_at": _ts(m), **ev})
    evs.append({"session_id": sid, "seq": len(evs) + 1, "type": "TRANSFER", "ts": _ts(t_tx), "received_at": _ts(t_tx),
                "customer": CUST, "account_id": "A-9", "rail": "NPSB", "device_id": "D-1", "geo": "Dhaka",
                "counterparty": {"account_id": "X-1", "bank": "Eastern Bank", "name": "Rakib Traders",
                                 "first_seen": None if new_payee else "2025-01-15"},
                "amount": amount, "memo": memo})
    steps = []
    async with _client() as c:
        for ev in evs:
            res = await _post(c, ev)
            steps.append({"seq": ev["seq"], "type": ev["type"], "text": describe(ev), "got": res, "event": ev})
    return {"session": sid, "steps": steps, "rules": rules}


@app.post("/api/burst")
async def burst(body: dict):
    """N nights at once; each gets 30 simultaneous cash-outs of 1,000 Taka on a 10,000 balance."""
    sessions = max(1, min(5, int(body.get("sessions", 3))))
    rush = max(5, min(40, int(body.get("rush", 30))))
    out = []
    async with _client() as c:
        async def night():
            sid = f"DASH-B-{uuid.uuid4().hex[:6]}"
            start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": _ts(0), "received_at": _ts(0),
                     "config": {"night_start": _ts(0), "night_end": _ts(59), "hold_capacity_per_hour": 5,
                                "gap_timeout_ms": 1500,
                                "accounts": [{"account_id": "A-1", "customer_id": "C-9", "balance": 10000}],
                                "rules": {"version": "B", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}}
            r0 = await _post(c, start)
            evs = [{"session_id": sid, "seq": s, "type": "MFS_CASHOUT", "ts": _ts(1), "received_at": _ts(1),
                    "customer": CUST, "account_id": "A-1", "amount": 1000, "agent_id": "AG", "geo": "Dhaka"}
                   for s in range(2, rush + 2)]
            res = await asyncio.gather(*(_post(c, e) for e in reversed(evs)))  # worst order: last seq first
            rows = sorted(({"seq": e["seq"], **r} for e, r in zip(reversed(evs), res)), key=lambda x: x["seq"])
            approved = sum(1 for x in rows if x["body"].get("decision") == "APPROVE")
            declined = sum(1 for x in rows if x["body"].get("decision") == "DECLINE")
            balances = [x["body"].get("balance_after") for x in rows]
            ok = (r0["status"] == 200 and approved == 10 and declined == rush - 10
                  and all(type(b) is int and b >= 0 for b in balances)
                  and all(x["body"].get("decision") == ("APPROVE" if x["seq"] <= 11 else "DECLINE") for x in rows))
            return {"session": sid, "approved": approved, "declined": declined, "final_balance": balances[-1] if balances else None,
                    "min_balance": min((b for b in balances if type(b) is int), default=None), "ok": ok,
                    "ms": [x["ms"] for x in rows]}

        out = await asyncio.gather(*(night() for _ in range(sessions)))
    lat = sorted(m for n in out for m in n["ms"])
    return {"nights": out, "requests": len(lat), "p50": lat[len(lat) // 2] if lat else None,
            "p95": lat[int(len(lat) * 0.95)] if lat else None, "max": lat[-1] if lat else None,
            "ok": all(n["ok"] for n in out)}


@app.post("/api/errors")
async def errors():
    """Bad and repeated requests: each must get its exact error code (or the same answer again)."""
    sid = f"DASH-E-{uuid.uuid4().hex[:6]}"
    start = {"session_id": sid, "seq": 1, "type": "SESSION_START", "ts": _ts(0), "received_at": _ts(0),
             "config": {"night_start": _ts(0), "night_end": _ts(59), "hold_capacity_per_hour": 5,
                        "gap_timeout_ms": 1500,
                        "accounts": [{"account_id": "A-1", "customer_id": "C-9", "balance": 5000}],
                        "rules": {"version": "E", "default": {"decision": "APPROVE", "reason": "NONE"}, "rules": []}}}
    login = {"session_id": sid, "seq": 2, "type": "LOGIN", "ts": _ts(1), "received_at": _ts(1),
             "customer": CUST, "device_id": "D-1", "geo": "Dhaka", "success": True}
    cash = {"session_id": sid, "type": "MFS_CASHOUT", "ts": _ts(2), "received_at": _ts(2), "customer": CUST,
            "account_id": "A-1", "amount": 1000, "agent_id": "AG", "geo": "Dhaka"}
    checks = []

    def add(name, why, expect, res, ok):
        checks.append({"name": name, "why": why, "expected": expect, "got": res, "pass": ok})

    async with _client() as c:
        r = await _post(c, "{not json")
        add("Broken JSON", "The body is not valid JSON.", "400 MALFORMED_JSON", r,
            r["status"] == 400 and r["body"].get("error") == "MALFORMED_JSON")
        r = await _post(c, {**login, "type": "PIZZA_ORDER"})
        add("Unknown event type", "type is not one of the known events.", "400 UNKNOWN_TYPE", r,
            r["status"] == 400 and r["body"].get("error") == "UNKNOWN_TYPE")
        r = await _post(c, {**login, "session_id": "NO-SUCH-NIGHT"})
        add("Unknown night", "An event for a session that never started.", "400 UNKNOWN_SESSION", r,
            r["status"] == 400 and r["body"].get("error") == "UNKNOWN_SESSION")
        r = await _post(c, start)
        add("Start a test night", "Setup for the checks below.", "200 ACK", r, r["status"] == 200)
        bad = {k: v for k, v in cash.items() if k != "amount"} | {"seq": 2}
        r = await _post(c, bad)
        add("Missing field", "A cash-out without an amount.", "400 MISSING_FIELD", r,
            r["status"] == 400 and r["body"].get("error") == "MISSING_FIELD")
        r = await _post(c, {**cash, "seq": 2, "amount": "1000"})
        add("Wrong type", "amount is the text \"1000\", not the number 1000.", "400 INVALID_FIELD", r,
            r["status"] == 400 and r["body"].get("error") == "INVALID_FIELD")
        r = await _post(c, {**cash, "seq": 2, "account_id": "A-404"})
        add("Unknown account", "A cash-out from an account this night does not have.", "400 UNKNOWN_ACCOUNT", r,
            r["status"] == 400 and r["body"].get("error") == "UNKNOWN_ACCOUNT")
        first = await _post(c, login)
        add("Normal event", "A valid login (seq 2). The bad requests above did not use up seq 2.", "200 ACK", first,
            first["status"] == 200)
        again = await _post(c, login)
        add("Exact duplicate", "The same login sent again: must get the identical answer, processed once.",
            "200, same body", again, again["status"] == first["status"] and again["body"] == first["body"])
        r = await _post(c, {**login, "geo": "Chittagong"})
        add("Duplicate with changed content", "Seq 2 again but with a different payload.", "409 PAYLOAD_MISMATCH", r,
            r["status"] == 409 and r["body"].get("error") == "PAYLOAD_MISMATCH")
        r4 = await _post(c, {**cash, "seq": 4})
        add("Gap: seq 3 never arrives", "Seq 4 waits for seq 3, gives up after 1.5 s, then is processed.",
            "200 APPROVE after ~1.5 s", r4, r4["status"] == 200 and r4["body"].get("decision") == "APPROVE" and r4["ms"] >= 1200)
        r = await _post(c, {**cash, "seq": 3})
        add("Late copy of seq 3", "Seq 3 finally arrives after its slot was given up.", "409 STALE_SEQ", r,
            r["status"] == 409 and r["body"].get("error") == "STALE_SEQ")
        r = await _post(c, {**cash, "seq": 5, "amount": 999999})
        add("Not enough money", "A cash-out bigger than the balance.", "200 DECLINE INSUFFICIENT_FUNDS", r,
            r["status"] == 200 and r["body"].get("decision") == "DECLINE"
            and r["body"].get("reason_codes") == ["INSUFFICIENT_FUNDS"])
    return {"session": sid, "checks": checks, "passed": sum(x["pass"] for x in checks), "total": len(checks)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL, help="service to check (default: production)")
    ap.add_argument("--port", type=int, default=8800)
    a = ap.parse_args()
    TARGET["url"] = a.url.rstrip("/")
    print(f"Night Watch dashboard: http://127.0.0.1:{a.port}  (checking {TARGET['url']})")
    uvicorn.run(app, host="127.0.0.1", port=a.port, log_level="warning")
