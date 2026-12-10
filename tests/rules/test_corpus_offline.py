"""Offline checks on the corpus: regex outcomes, verifier acceptance, and coverage."""
import json
import pathlib
import re

import pytest

from rules.compiler.outcome import extract_outcome
from rules.compiler.verify import verify
from rules.evaluator import leaf_facts
from rules.keywords import BUILTIN_KEYS, FEATURES

CORPUS = json.loads((pathlib.Path(__file__).parent / "corpus" / "corpus.json").read_text(encoding="utf-8"))
_COMMA_NUM = re.compile(r"\d,\d{3}")


def _verify_params():
    params = []
    for c in CORPUS:
        if "when" not in c:
            continue
        marks = ()
        if _COMMA_NUM.search(c["text"]):
            marks = pytest.mark.xfail(
                strict=True,
                reason="rules/compiler/verify.py splits comma-grouped numbers (see xfail_verify_comma_numbers.py)",
            )
        params.append(pytest.param(c, id=c["text"][:40], marks=marks))
    return params


@pytest.mark.parametrize("case", CORPUS, ids=[c["text"][:40] for c in CORPUS])
def test_outcome_regex(case):
    out = extract_outcome(case["text"])
    assert out == {k: case[k] for k in ("decision", "reason", "freeze", "stop")}


@pytest.mark.parametrize("case", _verify_params())
def test_verifier_accepts_expected(case):
    assert verify(case["text"], case["when"]) == []


def test_corpus_size_and_coverage():
    assert len(CORPUS) >= 45
    all_facts: set[str] = set()
    undefined_cases = 0
    for c in CORPUS:
        if "when" in c:
            facts = leaf_facts(c["when"])
            all_facts |= facts
            if any(f.startswith("undefined:") for f in facts):
                undefined_cases += 1
    assert undefined_cases >= 3
    assert any(f.startswith("event.") for f in all_facts)
    assert BUILTIN_KEYS <= all_facts
    assert set(FEATURES) <= all_facts
