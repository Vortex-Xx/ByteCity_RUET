"""Fuzz harness for the runtime (BLUEPRINT D6 / P1-4).

Generates random nights, then delivers each night twice:
  * clean:  every kept event once, in seq order, one at a time;
  * messy:  out-of-order waves, duplicates, 30-request bursts, several nights at once.
The same events are dropped in both deliveries. Invariants checked:
  1. every messy answer equals the clean answer for the same seq (order restoration is exact);
  2. every copy of a duplicate gets the identical answer;
  3. no balance_after is ever negative;
  4. a late copy of a dropped event gets 409 STALE_SEQ.

Runs in-process with the TEST stub rules (tests/runtime/stub_rules.py), so it exercises the
runtime only.

    python tools/fuzz.py --nights 200 --seed 7
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import os
import random
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

from tests.runtime import helpers as H  # noqa: E402  (installs the stub rules)
from app.main import app  # noqa: E402

RULESETS = [H.ruleset(), H.ruleset("T-HOLD-BIG"), H.ruleset("T-DECLINE-HUGE", "T-HOLD-BIG"),
            H.ruleset("T-DECLINE-FRAUDPAYEE", "T-HOLD-BIG")]


def gen_night(rng: random.Random, n_events: int) -> tuple[list[dict], set[int]]:
    accounts = [{"account_id": "A-1", "customer_id": "C-1", "balance": rng.randint(0, 120000)},
                {"account_id": "A-2", "customer_id": "C-2", "balance": rng.randint(0, 50000)}]
    sid = "FUZZ"
    evs = [H.start(sid, rules=rng.choice(RULESETS), accounts=accounts,
                   cap=rng.randint(0, 3), gap_ms=400)]
    seq = 1
    for i in range(n_events):
        seq += 1
        minute = seq * rng.choice([1, 2, 7])
        k = rng.random()
        if k < 0.35:
            ev = H.transfer(sid, seq, rng.choice([100, 5000, 12000, 60000]),
                            rail=rng.choice(["NPSB", "INTERNAL"]), payee=rng.choice(["A-2", "X-BAD"]),
                            minute=minute)
            if ev["rail"] == "INTERNAL":
                ev["counterparty"]["account_id"] = "A-2"
        elif k < 0.55:
            ev = H.cashout(sid, seq, rng.choice([500, 3000, 15000]), minute=minute)
        elif k < 0.65:
            ev = H.salary(sid, seq, rng.choice([1000, 40000]), account=rng.choice(["A-1", "A-2"]),
                          minute=minute)
        elif k < 0.8:
            ev = H.verdict(sid, seq, rng.randint(1, seq + 2), rng.choice(["FRAUD", "LEGIT"]),
                           minute=minute)
        elif k < 0.85:
            ev = H.rules_update(sid, seq, rng.choice(RULESETS), minute=minute)
        else:
            ev = H.login(sid, seq, success=rng.random() < 0.5, minute=minute)
        evs.append(ev)
    seq += 1
    evs.append(H.end(sid, seq, minute=seq * 7 + 1))
    # never drop SESSION_START (grader waits for it) or the last event (nothing would wait on it)
    drops = {e["seq"] for e in evs[1:-1] if rng.random() < 0.07}
    return evs, drops


def with_sid(evs: list[dict], sid: str) -> list[dict]:
    out = copy.deepcopy(evs)
    for e in out:
        e["session_id"] = sid
    return out


async def clean_run(c: H.Client, evs, drops, sid) -> dict[int, tuple]:
    res = {}
    for e in with_sid(evs, sid):
        if e["seq"] in drops:
            continue
        res[e["seq"]] = await c.post(e)
    return res


async def messy_run(c: H.Client, evs, drops, sid, rng: random.Random) -> tuple[dict, list[str]]:
    evs = [e for e in with_sid(evs, sid) if e["seq"] not in drops]
    errors: list[str] = []
    res: dict[int, tuple] = {}
    res[1] = await c.post(evs[0])  # grader sends SESSION_START alone first
    rest = evs[1:]
    i = 0
    while i < len(rest):
        size = rng.choice([1, 1, 2, 3, 5, 30])
        wave = rest[i:i + size]
        i += size
        sends = list(wave)
        sends += [copy.deepcopy(rng.choice(wave)) for _ in range(rng.randint(0, 2))]  # duplicates
        rng.shuffle(sends)

        async def one(j, e):
            await asyncio.sleep(rng.uniform(0, 0.1))  # grader: <= 100 ms stagger
            return e["seq"], await c.post(e)

        for seq, r in await asyncio.gather(*(one(j, e) for j, e in enumerate(sends))):
            if seq in res and res[seq] != r:
                errors.append(f"{sid} seq {seq}: duplicate answered differently {res[seq]} vs {r}")
            res.setdefault(seq, r)
    return res, errors


async def check_night(c: H.Client, idx: int, rng: random.Random, n_events: int) -> list[str]:
    evs, drops = gen_night(rng, n_events)
    clean_sid, messy_sid = f"F{idx}-clean", f"F{idx}-messy"
    clean = await clean_run(c, evs, drops, clean_sid)
    messy, errors = await messy_run(c, evs, drops, messy_sid, random.Random(rng.random()))
    for seq, want in clean.items():
        got = messy.get(seq)
        if got != want:
            errors.append(f"night {idx} seq {seq}: messy {got} != clean {want}")
        status, body = want
        if status == 200 and body.get("balance_after") is not None and body["balance_after"] < 0:
            errors.append(f"night {idx} seq {seq}: negative balance {body['balance_after']}")
    for d in sorted(drops):
        late = with_sid([e for e in evs if e["seq"] == d], messy_sid)[0]
        r = await c.post(late)
        if r != (409, {"error": "STALE_SEQ"}):
            errors.append(f"night {idx} late copy of seq {d}: {r}")
    return errors


async def main(nights: int, seed: int, parallel: int, n_events: int) -> int:
    rng = random.Random(seed)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://fuzz") as hc:
        c = H.Client(hc)
        errors: list[str] = []
        for base in range(0, nights, parallel):
            batch = range(base, min(nights, base + parallel))
            rngs = [random.Random(rng.random()) for _ in batch]
            for errs in await asyncio.gather(*(check_night(c, i, r, n_events)
                                               for i, r in zip(batch, rngs))):
                errors += errs
    for e in errors[:30]:
        print(e)
    print(f"{nights} nights, {len(errors)} invariant violations")
    return 1 if errors else 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--nights", type=int, default=200)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--parallel", type=int, default=8, help="nights run at the same time")
    ap.add_argument("--events", type=int, default=40, help="events per night")
    a = ap.parse_args()
    sys.exit(asyncio.run(main(a.nights, a.seed, a.parallel, a.events)))
