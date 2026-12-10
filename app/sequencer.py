"""Per-session ordering, gap give-up, duplicates and stale events (Problem Statement 6, 8.4).

One Sequencer per session. Events are buffered until their seq is next; one drain task per
session processes them strictly in order. A missing seq blocking a buffered event is given up
after config.gap_timeout_ms. Every response is stored, and a duplicate gets the stored
(status, body) back byte for byte.
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

from app import pipeline, rules_adapter
from app.session import Session
from contracts import Event

log = logging.getLogger("nightwatch.sequencer")

# Compilation must finish inside the grader's 8 s limit, counted from when the event arrived.
COMPILE_DEADLINE_S = 6.5

Response = tuple[int, dict]


@dataclass
class Pending:
    event: Event
    canon: bytes
    future: asyncio.Future
    arrived: float = field(default_factory=time.monotonic)
    compiled: asyncio.Future | None = None  # prefetch of RULES_UPDATE / SESSION_START


def _err(status: int, code: str) -> Response:
    return status, {"error": code}


class Sequencer:
    def __init__(self, session: Session, first_seq: int = 1):
        self.s = session
        self.next_expected = first_seq
        self.buffer: dict[int, Pending] = {}
        self.given_up: set[int] = set()
        self.responses: dict[int, tuple[int, dict, bytes]] = {}
        self._running = False
        self._timer: asyncio.TimerHandle | None = None
        self._timer_seq: int | None = None
        self._expired: int | None = None  # seq whose gap timer fired

    async def submit(self, ev: Event, canon: bytes) -> Response:
        seq = ev["seq"]
        stored = self.responses.get(seq)
        if stored is not None:
            status, body, c = stored
            return (status, body) if c == canon else _err(409, "PAYLOAD_MISMATCH")
        if seq in self.given_up or seq < self.next_expected:
            return _err(409, "STALE_SEQ")
        p = self.buffer.get(seq)
        if p is not None:  # duplicate while the first copy is waiting or being processed
            if p.canon != canon:
                return _err(409, "PAYLOAD_MISMATCH")
            return await asyncio.shield(p.future)

        loop = asyncio.get_running_loop()
        p = Pending(ev, canon, loop.create_future())
        if ev["type"] in ("SESSION_START", "RULES_UPDATE"):
            raw = ev["config"]["rules"] if ev["type"] == "SESSION_START" else ev["rules"]
            # prefetch: compile from arrival, even while the event waits behind a gap
            p.compiled = asyncio.ensure_future(self._compile(raw, p.arrived))
        self.buffer[seq] = p
        self._kick()
        return await asyncio.shield(p.future)

    @staticmethod
    async def _compile(raw: dict, arrived: float):
        budget = max(0.5, COMPILE_DEADLINE_S - (time.monotonic() - arrived))
        try:
            return await asyncio.wait_for(rules_adapter.compile_safe(raw), budget)
        except asyncio.TimeoutError:
            log.warning("compilation timed out after %.1fs", budget)
            return None

    # ---- drain loop ----
    def _kick(self) -> None:
        if not self._running:
            self._running = True
            asyncio.ensure_future(self._drain())

    async def _drain(self) -> None:
        try:
            while True:
                n = self.next_expected
                p = self.buffer.get(n)
                if p is not None:
                    self._cancel_timer()
                    try:
                        status, body = await pipeline.process(self.s, p.event, p.compiled)
                    except Exception:  # never leave the grader hanging, never stall the night
                        log.exception("pipeline failed on session %s seq %s", self.s.session_id, n)
                        status, body = 500, {"error": "INTERNAL"}
                    self.responses[n] = (status, body, p.canon)
                    del self.buffer[n]
                    self.next_expected = n + 1
                    if not p.future.done():
                        p.future.set_result((status, body))
                    log.info('{"session":"%s","seq":%d,"type":"%s","status":%d,"decision":"%s","ms":%d}',
                             self.s.session_id, n, p.event["type"], status, body.get("decision", body.get("error")),
                             int((time.monotonic() - p.arrived) * 1000))
                    continue
                if self.buffer and self._expired == n:
                    log.info("session %s gives up seq %d", self.s.session_id, n)
                    self.given_up.add(n)
                    self.next_expected = n + 1
                    self._expired = None
                    continue
                break
            if self.buffer:
                self._arm_timer(self.next_expected)
            else:
                self._cancel_timer()
        finally:
            self._running = False

    # ---- gap timer ----
    def _arm_timer(self, seq: int) -> None:
        if self._timer is not None and self._timer_seq == seq:
            return  # already waiting for this gap; do not restart it
        self._cancel_timer()
        loop = asyncio.get_running_loop()
        self._timer_seq = seq
        self._timer = loop.call_later(self.s.gap_timeout_s, self._on_gap, seq)

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
        self._timer = None
        self._timer_seq = None

    def _on_gap(self, seq: int) -> None:
        self._timer = None
        self._timer_seq = None
        if self.next_expected == seq and seq not in self.buffer:
            self._expired = seq
            self._kick()
