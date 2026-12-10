"""Groq port of rules/compiler/llm.py, exercised through the real groq SDK with a fake
HTTP transport (no network, no key)."""
import asyncio
import json

import httpx
import pytest

groq = pytest.importorskip("groq")

from rules import keywords as K  # noqa: E402
from rules.compiler import compact_table, llm  # noqa: E402

REPLY = {"when": {"fact": "event.amount", "op": "gte", "value": 5}, "decision": "HOLD",
         "reason": "NONE", "freeze": False, "stop": False}


def _install(handler, monkeypatch, models="m-a,m-b"):
    monkeypatch.setenv("COMPILER_MODELS", models)
    client = groq.AsyncGroq(api_key="test", max_retries=0,
                            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    monkeypatch.setattr(llm, "_CLIENT", client)
    monkeypatch.setattr(llm, "_COOLDOWN", {})
    monkeypatch.setattr(llm, "_SYSTEM", None)


def _ok(model, content):
    return httpx.Response(200, json={
        "id": "x", "object": "chat.completion", "created": 0, "model": model,
        "choices": [{"index": 0, "finish_reason": "stop",
                     "message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})


def test_request_shape_and_reply(monkeypatch):
    seen = []

    def handler(req):
        body = json.loads(req.content)
        seen.append(body)
        return _ok(body["model"], json.dumps(REPLY))

    _install(handler, monkeypatch, models="openai/gpt-oss-120b")
    out = asyncio.run(llm.ask("hold it if the amount is 5 or more ..."))
    assert llm.parse_json_object(out) == REPLY
    b = seen[0]
    assert b["model"] == "openai/gpt-oss-120b" and b["temperature"] == 0
    assert b["response_format"] == {"type": "json_object"}
    assert b["reasoning_effort"] == "low"
    assert b["messages"][0]["role"] == "system" and "f.mins_since_sim_swap" in b["messages"][0]["content"]
    assert "JSON" in b["messages"][1]["content"]  # Groq json mode needs the word JSON


def test_rate_limited_model_rotates_to_next(monkeypatch):
    calls = []

    def handler(req):
        m = json.loads(req.content)["model"]
        calls.append(m)
        if m == "m-a":
            return httpx.Response(429, headers={"retry-after": "30"},
                                  json={"error": {"message": "rate limit", "type": "tokens"}})
        return _ok(m, json.dumps(REPLY))

    _install(handler, monkeypatch)
    asyncio.run(llm.ask("t"))
    asyncio.run(llm.ask("t2"))  # m-a is cooling down: not called again
    assert calls == ["m-a", "m-b", "m-b"]


def test_all_rate_limited_raises_fast(monkeypatch):
    def handler(req):
        return httpx.Response(429, headers={"retry-after": "60"}, json={"error": {"message": "rl"}})

    _install(handler, monkeypatch)
    with pytest.raises(RuntimeError, match="rate-limited"):
        asyncio.run(llm.ask("t"))


def test_unknown_model_is_skipped(monkeypatch):
    def handler(req):
        m = json.loads(req.content)["model"]
        if m == "m-a":
            return httpx.Response(404, json={"error": {"message": "The model `m-a` does not exist"}})
        return _ok(m, json.dumps(REPLY))

    _install(handler, monkeypatch)
    assert llm.parse_json_object(asyncio.run(llm.ask("t"))) == REPLY


def test_optional_params_rejected_falls_back_to_plain(monkeypatch):
    bodies = []

    def handler(req):
        b = json.loads(req.content)
        bodies.append(b)
        if "response_format" in b:
            return httpx.Response(400, json={"error": {"message": "response_format unsupported"}})
        return _ok(b["model"], json.dumps(REPLY))

    _install(handler, monkeypatch, models="m-a")
    asyncio.run(llm.ask("t"))
    assert "response_format" in bodies[0] and "response_format" not in bodies[1]


def test_compact_table_covers_every_keyword_and_is_small():
    t = compact_table.table()
    for name in list(K.FEATURES) + sorted(K.BUILTIN_KEYS) + list(K.EVENT_FIELDS):
        assert name + ":" in t or name + "\n" in t or t.endswith(name), name
    prompt = llm.system_prompt()
    assert "{{RULE_LANGUAGE}}" not in prompt
    assert len(prompt) < 16000  # about 4K tokens; the full text is about 34K characters
