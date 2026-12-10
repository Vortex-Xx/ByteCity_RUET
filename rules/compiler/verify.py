"""Deterministic checks on an LLM-produced condition (BLUEPRINT D1).

verify(text, when) -> list of problems; empty list means accepted.
"""
from __future__ import annotations

import re
from typing import Any

from ..keywords import OPERATORS, is_int, is_known_key
from .outcome import QUOTED

# "50,000" is one number (comma thousands groups); "1, 2" stays two numbers.
_NUM = re.compile(r"(?<![\w.,])-?\d{1,3}(?:,\d{3})+(?![\d,])|(?<![\w.])-?\d+")


def _nums(s: str) -> list[int]:
    return [int(m.replace(",", "")) for m in _NUM.findall(s)]
# numbers that are part of a feature's definition, not a value of the rule
_IMPLIED = {"f.small_card_10m": "100", "f.dev_big_60m": "10000"}
_FEATURE_PATTERN = re.compile(r"^f\.[a-z_]+_\d+m(?:_inc)?$")


def _walk(cond: Any, depth: int, problems: list[str], leaves: list[dict]) -> None:
    if depth > 8:
        problems.append("nesting deeper than 8 levels")
        return
    if type(cond) is not dict:
        problems.append(f"condition is not an object: {cond!r}")
        return
    keys = set(cond)
    if keys == {"all"} or keys == {"any"}:
        k = next(iter(keys))
        if type(cond[k]) is not list:
            problems.append(f"'{k}' must be a list")
            return
        for c in cond[k]:
            _walk(c, depth + 1, problems, leaves)
        return
    if keys == {"not"}:
        _walk(cond["not"], depth + 1, problems, leaves)
        return
    if "fact" in keys and "op" in keys and keys <= {"fact", "op", "value"}:
        leaves.append(cond)
        return
    problems.append(f"unknown condition shape with keys {sorted(keys)}")


def _strings(x: Any) -> list[str]:
    if type(x) is str:
        return [x]
    if type(x) is list:
        return [s for v in x for s in _strings(v)]
    return []


def _ints(x: Any) -> list[int]:
    if is_int(x):
        return [int(x)]
    if type(x) is list:
        return [n for v in x for n in _ints(v)]
    return []


def check_leaf(leaf: dict) -> list[str]:
    p: list[str] = []
    fact, op, val = leaf.get("fact"), leaf.get("op"), leaf.get("value")
    if type(fact) is not str or not fact:
        return [f"leaf fact must be a non-empty string: {leaf}"]
    if op not in OPERATORS:
        p.append(f"unknown operator {op!r} on {fact}")
    if not (is_known_key(fact) or fact.startswith("undefined:") or _FEATURE_PATTERN.match(fact)):
        p.append(f"'{fact}' is not a keyword of the table; use the exact keyword or 'undefined:<phrase>'")
    if op in ("gt", "gte", "lt", "lte") and not is_int(val):
        p.append(f"{op} on {fact} needs an integer value, got {val!r}")
    if op in ("in", "not_in", "contains_any") and type(val) is not list:
        p.append(f"{op} on {fact} needs an array value, got {val!r}")
    if op == "contains_any" and type(val) is list and any(type(v) is not str for v in val):
        p.append(f"contains_any on {fact} needs strings only")
    if op in ("eq", "neq") and type(val) in (list, dict):
        p.append(f"{op} on {fact} needs a string, number or boolean value, got {val!r}")
    return p


def verify(text: str, when: Any) -> list[str]:
    problems: list[str] = []
    leaves: list[dict] = []
    _walk(when, 0, problems, leaves)
    if problems:
        return problems
    for leaf in leaves:
        problems += check_leaf(leaf)

    ast_strings = [s for leaf in leaves for s in _strings(leaf.get("value"))]
    ast_ints = [n for leaf in leaves if leaf.get("op") != "is_missing" for n in _ints(leaf.get("value"))]
    fact_names = [leaf["fact"] for leaf in leaves if type(leaf.get("fact")) is str]

    # Quoted open values must appear exactly (RL §1.7 "Open text values").
    quoted = [q[1:-1] for q in QUOTED.findall(text)]
    for q in quoted:
        if q not in ast_strings:
            problems.append(f'the quoted value "{q}" from the text is not used exactly as a string value')

    # Numbers: every number in the text is a value, a window in a keyword, or inside a string value.
    unquoted = QUOTED.sub(" ", text)
    text_nums = _nums(unquoted)
    covered_text = " ".join(fact_names + ast_strings + [_IMPLIED.get(f, "") for f in fact_names])
    for n in text_nums:
        if n not in ast_ints and not re.search(rf"(?<!\d){abs(n)}(?!\d)", covered_text):
            problems.append(f"the number {n} in the text is not used in the condition")
    quoted_nums = [n for q in quoted for n in _nums(q)]
    for n in ast_ints:
        if n not in text_nums and n not in quoted_nums:
            problems.append(f"the value {n} does not appear in the text")
    return problems
