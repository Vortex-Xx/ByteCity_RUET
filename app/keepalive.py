"""Optional self-ping so a free host that sleeps when idle (Render free: 15 min without
inbound traffic) stays awake. A BACKUP for the external uptime monitor, not a replacement:
it cannot wake a service that is already asleep.

Enabled only when KEEPALIVE_URL is set, for example https://<app>.onrender.com/health.
It must be the PUBLIC URL, so the request comes in through the host's load balancer and
counts as inbound traffic. KEEPALIVE_INTERVAL_S defaults to 240 s (4 min).

Uses urllib in a worker thread: no extra dependency, and never blocks the event loop.
"""
from __future__ import annotations

import asyncio
import logging
import os
import urllib.request

log = logging.getLogger("nightwatch.keepalive")

TIMEOUT_S = 10


def _ping(url: str) -> int:
    req = urllib.request.Request(url, headers={"User-Agent": "nightwatch-keepalive"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as r:  # noqa: S310 (URL from our own env)
        return r.status


async def run(url: str, interval_s: float) -> None:
    failures = 0
    while True:
        await asyncio.sleep(interval_s)
        try:
            status = await asyncio.to_thread(_ping, url)
            if failures or status != 200:
                log.warning("keepalive %s -> %s", url, status)
            failures = 0
        except Exception as exc:  # network blip: keep trying, never crash the service
            failures += 1
            log.warning("keepalive %s failed (%d in a row): %s", url, failures, exc)


def start() -> asyncio.Task | None:
    url = os.environ.get("KEEPALIVE_URL", "").strip()
    if not url:
        return None
    if not url.startswith(("http://", "https://")):
        log.error("KEEPALIVE_URL must start with http:// or https://; keepalive disabled")
        return None
    try:
        interval = float(os.environ.get("KEEPALIVE_INTERVAL_S", "240"))
    except ValueError:
        interval = 240.0
    interval = max(30.0, interval)
    log.info("keepalive: GET %s every %.0f s", url, interval)
    return asyncio.create_task(run(url, interval))
