"""Replay a Night file (fixtures/Night_Watch_Night_0.json format) and compare every response.

Waves are honoured: deliveries of an out-of-order wave are sent concurrently, in the wave's
`order`, with a 50 ms stagger (the grader staggers by at most 100 ms). `explanation` is not
compared (it is not scored).

    python tools/replay.py fixtures/Night_Watch_Night_0.json --url https://your-service
    python tools/replay.py fixtures/Night_Watch_Night_0.json          # in-process app
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import os
import sys
import uuid
from typing import Awaitable, Callable

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import httpx  # noqa: E402

Post = Callable[[dict], Awaitable[tuple[int, dict]]]
STAGGER_S = 0.05


def _diff(expected: dict, got: dict) -> list[str]:
    out = []
    for k in sorted(set(expected) | set(got)):
        if k == "explanation":
            continue
        if expected.get(k) != got.get(k):
            out.append(f"{k}: expected {json.dumps(expected.get(k))} got {json.dumps(got.get(k))}")
    return out


def _groups(night: dict) -> list[list[dict]]:
    """Consecutive deliveries of one ooo block form one group, sent in the wave's order."""
    groups: list[list[dict]] = []
    cur_block = None
    for d in night["deliveries"]:
        if d.get("wave") == "ooo":
            if cur_block == d.get("block") and groups:
                groups[-1].append(d)
            else:
                groups.append([d])
            cur_block = d.get("block")
        else:
            groups.append([d])
            cur_block = None
    waves = night.get("waves", [])
    for g in groups:
        if g[0].get("wave") == "ooo" and g[0].get("block") is not None:
            order = waves[g[0]["block"]].get("order", [])
            rank = {s: i for i, s in enumerate(order)}
            g.sort(key=lambda d: rank.get(d["event"]["seq"], 1 << 30))
    return groups


async def replay(night: dict, post: Post, fresh_session: bool = True) -> list[tuple[int, list[str]]]:
    sid = f"{night.get('night', 'N')}-{uuid.uuid4().hex[:8]}" if fresh_session else None
    results: list[tuple[int, list[str]]] = []
    for g in _groups(night):
        evs = []
        for d in g:
            ev = copy.deepcopy(d["event"])
            if sid:
                ev["session_id"] = sid
            evs.append(ev)

        async def send(i: int, ev: dict):
            await asyncio.sleep(i * STAGGER_S)
            return await post(ev)

        got = await asyncio.gather(*(send(i, ev) for i, ev in enumerate(evs)))
        for d, (status, body) in zip(g, got):
            diffs = _diff(d["body"], body)
            if status != d["status"]:
                diffs.insert(0, f"status: expected {d['status']} got {status}")
            results.append((d["event"]["seq"], diffs))
    return results


def report(results: list[tuple[int, list[str]]]) -> bool:
    ok = 0
    for seq, diffs in results:
        if diffs:
            print(f"seq {seq}: FAIL")
            for x in diffs:
                print("    " + x)
        else:
            ok += 1
            print(f"seq {seq}: ok")
    print(f"{ok}/{len(results)} deliveries match")
    return ok == len(results)


async def _main(path: str, url: str | None) -> bool:
    with open(path, encoding="utf-8") as f:
        night = json.load(f)
    if url:
        client = httpx.AsyncClient(base_url=url.rstrip("/"), timeout=10)
    else:
        from app.main import app
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://local")
    async with client:
        async def post(ev):
            r = await client.post("/decide", json=ev)
            return r.status_code, r.json()
        return report(await replay(night, post))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("night")
    ap.add_argument("--url", help="base URL of a deployed service; default: in-process app")
    a = ap.parse_args()
    sys.exit(0 if asyncio.run(_main(a.night, a.url)) else 1)
