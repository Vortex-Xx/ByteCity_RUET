"""Generic feature computation over the night's history (RL §1.6).

One function evaluates any row of keywords.FEATURES. `history` is every
processed, valid, non-duplicate event BEFORE the current one, in seq order.
"""
from __future__ import annotations

from typing import Any

from .keywords import FEATURES, Feature, event_time, get_path, is_int, same_value, type_tag


def _qualifies(f: Feature, e: dict) -> bool:
    return e.get("type") in f.types and (f.filter is None or f.filter(e))


def compute_feature(name: str, ev: dict, history: list[dict]) -> Any:
    """Value of feature `name` for event `ev`; None means missing."""
    f = FEATURES.get(name)
    if f is None:
        return None  # not in the table -> missing (RL §1.6 item 5)
    key = get_path(ev, f.key)
    if key is None:
        return None  # current event has no value at the key -> missing
    t = event_time(ev)

    def shares_key(e: dict) -> bool:
        return same_value(get_path(e, f.key), key)

    if f.kind in ("latest", "mins_since"):
        for e in reversed(history):
            if _qualifies(f, e) and shares_key(e):
                if f.kind == "mins_since":
                    return (t - event_time(e)) // 60
                return get_path(e, f.value)  # None if that event has no value
        return None

    lo = t - f.window * 60
    pool = [e for e in history if _qualifies(f, e) and shares_key(e) and lo <= event_time(e) <= t]
    if f.include_current and _qualifies(f, ev):
        pool.append(ev)

    if f.kind == "count":
        return len(pool)
    if f.kind == "distinct":
        vals = {type_tag(v) for v in (get_path(e, f.value) for e in pool) if v is not None}
        return len(vals)
    nums = [v for v in (get_path(e, f.value) for e in pool) if is_int(v)]
    if f.kind == "sum":
        return sum(nums)
    if f.kind == "max":
        return max(nums) if nums else None
    raise ValueError(f"unknown feature kind {f.kind}")
