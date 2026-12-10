"""session_id -> (Session, Sequencer). The only global mutable state in the service."""
from __future__ import annotations

import logging
import time

from app.sequencer import Response, Sequencer
from app.session import Session
from app.validation import ValidationError, canonical, check_accounts
from contracts import Event

log = logging.getLogger("nightwatch.registry")

ENDED_TTL_S = 30 * 60  # forget a night 30 min after its SESSION_END
IDLE_TTL_S = 6 * 60 * 60  # forget a night with no activity for 6 h
MAX_SESSIONS = 5000


class SessionRegistry:
    def __init__(self) -> None:
        self.sessions: dict[str, tuple[Session, Sequencer]] = {}

    async def handle(self, ev: Event) -> Response:
        """ev is already validated field by field (validation.validate_event)."""
        sid = ev["session_id"]
        entry = self.sessions.get(sid)
        if entry is None:
            if ev["type"] != "SESSION_START":
                raise ValidationError("UNKNOWN_SESSION", detail=sid)
            self._evict()
            s = Session.from_start(ev)
            entry = (s, Sequencer(s, first_seq=ev["seq"]))
            self.sessions[sid] = entry
        s, sq = entry
        check_accounts(ev, s.balances)
        s.last_activity = time.monotonic()
        return await sq.submit(ev, canonical(ev))

    def _evict(self) -> None:
        now = time.monotonic()
        dead = [sid for sid, (s, sq) in self.sessions.items()
                if not sq.buffer and (
                    (s.ended and now - s.last_activity > ENDED_TTL_S)
                    or now - s.last_activity > IDLE_TTL_S)]
        for sid in dead:
            del self.sessions[sid]
        if len(self.sessions) >= MAX_SESSIONS:  # hard cap: drop the least recently active
            oldest = sorted(self.sessions, key=lambda k: self.sessions[k][0].last_activity)
            for sid in oldest[: len(self.sessions) - MAX_SESSIONS + 1]:
                del self.sessions[sid]
        if dead:
            log.info("evicted %d sessions", len(dead))
