"""Dual-model agreement (BLUEPRINT P2-1) with scripted models (no network)."""
import asyncio
import json
import pathlib

import pytest

import rules.compiler as comp

ROOT = pathlib.Path(__file__).resolve().parents[2]
NIGHT0 = json.loads((ROOT / "fixtures" / "Night_Watch_Night_0.json").read_text(encoding="utf-8"))
TEXT = next(d["event"] for d in NIGHT0["deliveries"] if d["event"]["seq"] == 5)["rules"]["rules"][1]["text"]

A = {"all": [{"fact": "f.failed_logins_45m", "op": "gte", "value": 2},
             {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60}]}
B = {"all": [A["all"][1], A["all"][0]]}  # same meaning, different order: both verify, canon differs
BAD = {"fact": "f.failed_logins_45m", "op": "gte", "value": 3}  # wrong number: never verifies


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(comp, "CACHE", comp.CompileCache(None))
    monkeypatch.setattr(comp, "MODEL_B", "model-b")
    monkeypatch.setattr(comp, "MODEL_TIEBREAK", "model-c")
    monkeypatch.setenv("COMPILER_MODEL", "model-a")
    comp._INFLIGHT.clear()


def models(monkeypatch, answers):
    calls = []

    async def ask(text, feedback=None, model=None):
        calls.append(model)
        return json.dumps({"when": answers[model]})

    monkeypatch.setattr(comp, "ASK", ask)
    return calls


def run():
    return asyncio.run(comp.compile_text(TEXT))


def test_agree(monkeypatch):
    calls = models(monkeypatch, {"model-a": A, "model-b": A})
    p = run()
    assert p["when"] == A and p["verified"] and sorted(calls) == ["model-a", "model-b"]


def test_disagree_tiebreak_sides_with_b(monkeypatch):
    calls = models(monkeypatch, {"model-a": A, "model-b": B, "model-c": B})
    assert run()["when"] == B and calls[-1] == "model-c"


def test_disagree_tiebreak_sides_with_a(monkeypatch):
    models(monkeypatch, {"model-a": A, "model-b": B, "model-c": A})
    assert run()["when"] == A


def test_only_b_verifies(monkeypatch):
    models(monkeypatch, {"model-a": BAD, "model-b": B})
    p = run()
    assert p["when"] == B and p["verified"]


def test_neither_verifies_keeps_best_unverified(monkeypatch):
    models(monkeypatch, {"model-a": BAD, "model-b": BAD})
    p = run()
    assert p["when"] == BAD and p["verified"] is False


def test_cache_key_includes_both_models(monkeypatch):
    calls = models(monkeypatch, {"model-a": A, "model-b": A})
    run()
    n = len(calls)
    run()
    assert len(calls) == n  # hit
    monkeypatch.setattr(comp, "MODEL_B", None)

    async def ask(text, feedback=None):
        calls.append("single")
        return json.dumps({"when": A})

    monkeypatch.setattr(comp, "ASK", ask)
    run()
    assert calls[-1] == "single"  # single-model result is cached apart


def test_groq_ask_pins_model_without_rotation(monkeypatch):
    import rules.compiler.llm as llm
    seen = []

    async def call(model, system, user, max_tokens=450):
        seen.append(model)
        return "{}"

    monkeypatch.setattr(llm, "_call", call)
    monkeypatch.setattr(llm, "_RR", -1)  # Groq round-robin: the next unpinned call starts at m-1
    monkeypatch.setattr(llm, "_PENDING", {})
    monkeypatch.setenv("COMPILER_MODELS", "m-1,m-2")
    asyncio.run(llm.ask("t", model="m-2"))
    asyncio.run(llm.ask("t"))
    assert seen == ["m-2", "m-1"]
