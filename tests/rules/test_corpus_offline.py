"""Offline checks on the corpus: regex outcomes and verifier accept the expected AST."""
import json
import pathlib

import pytest

from rules.compiler.outcome import extract_outcome
from rules.compiler.verify import verify

CORPUS = json.loads((pathlib.Path(__file__).parent / "corpus" / "corpus.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("case", CORPUS, ids=[c["text"][:40] for c in CORPUS])
def test_outcome_regex(case):
    out = extract_outcome(case["text"])
    assert out == {k: case[k] for k in ("decision", "reason", "freeze", "stop")}


@pytest.mark.parametrize("case", [c for c in CORPUS if "when" in c], ids=lambda c: c["text"][:40])
def test_verifier_accepts_expected(case):
    assert verify(case["text"], case["when"]) == []
