"""Per-night state: config, live ruleset, ledger, history (BLUEPRINT 10.4). Owned by Dev 1.

All mutation happens inside the session's sequencer drain loop, one event at a time,
so no locks are needed (single asyncio thread, one uvicorn worker).
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from contracts import CompiledRuleset, Event


@dataclass
class Hold:
    account_id: str
    amount: int
    internal_to: str | None  # receiving A- account of an INTERNAL transfer
    open: bool = True


@dataclass
class Session:
    session_id: str
    config: dict
    raw_default: dict  # default of the SESSION_START ruleset, used if it fails to compile
    ruleset: CompiledRuleset | None = None
    balances: dict[str, int] = field(default_factory=dict)  # AVAILABLE balance per account
    holds: dict[int, Hold] = field(default_factory=dict)  # by seq of the held event
    frozen: set[str] = field(default_factory=set)
    hold_used: dict[str, int] = field(default_factory=dict)  # "YYYY-MM-DDTHH" (Dhaka) -> count
    confirmed_fraud: set[str] = field(default_factory=set)
    history: list[Event] = field(default_factory=list)  # processed events, seq order
    processed: dict[int, Event] = field(default_factory=dict)  # seq -> processed event
    decisions: dict[int, str] = field(default_factory=dict)  # seq -> stored decision
    ended: bool = False
    last_activity: float = field(default_factory=time.monotonic)
    rules_gen: int = 0  # bumped by every SESSION_START / RULES_UPDATE; guards background repairs
    repair_task: object | None = None  # keeps the background repair task referenced

    @classmethod
    def from_start(cls, ev: Event) -> "Session":
        cfg = ev["config"]
        s = cls(session_id=ev["session_id"], config=cfg, raw_default=dict(cfg["rules"]["default"]))
        for a in cfg["accounts"]:
            s.balances[a["account_id"]] = a["balance"]
        return s

    # ---- config ----
    @property
    def gap_timeout_s(self) -> float:
        return self.config["gap_timeout_ms"] / 1000.0

    @property
    def hold_capacity(self) -> int:
        return self.config["hold_capacity_per_hour"]

    # ---- ledger (Problem Statement 10.1) ----
    def available(self, account_id: str) -> int:
        return self.balances[account_id]

    def credit(self, account_id: str, amount: int) -> None:
        self.balances[account_id] += amount

    def debit(self, account_id: str, amount: int) -> None:
        self.balances[account_id] -= amount

    def reserve(self, seq: int, account_id: str, amount: int, internal_to: str | None) -> None:
        self.balances[account_id] -= amount
        self.holds[seq] = Hold(account_id, amount, internal_to)

    def release(self, seq: int) -> None:
        """FRAUD verdict on an open hold: the reserved amount goes back to the sender."""
        h = self.holds[seq]
        h.open = False
        self.balances[h.account_id] += h.amount

    def capture(self, seq: int) -> None:
        """LEGIT verdict on an open hold: reservation becomes a final debit."""
        h = self.holds[seq]
        h.open = False
        if h.internal_to is not None:
            self.balances[h.internal_to] += h.amount

    # ---- hold capacity (10.3), by the Dhaka clock hour the held event happened ----
    @staticmethod
    def hour_bucket(ev: Event) -> str:
        return ev["ts"][:13]  # ts is always +06:00, so its own date and hour are Dhaka's

    def capacity_left(self, ev: Event) -> bool:
        return self.hold_used.get(self.hour_bucket(ev), 0) < self.hold_capacity

    def use_capacity(self, ev: Event) -> None:
        b = self.hour_bucket(ev)
        self.hold_used[b] = self.hold_used.get(b, 0) + 1

    def record(self, ev: Event, decision: str | None) -> None:
        self.history.append(ev)
        self.processed[ev["seq"]] = ev
        if decision is not None:
            self.decisions[ev["seq"]] = decision
