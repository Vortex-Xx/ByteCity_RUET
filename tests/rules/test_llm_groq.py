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
    monkeypatch.setattr(llm, "_RR", -1)  # the next call starts at the first model
    monkeypatch.setattr(llm, "_PENDING", {})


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
    out = asyncio.run(llm.ask("hold it if the SIM was swapped 5 minutes ago or less ..."))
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


def test_relevant_features_only_then_full_table_on_retry(monkeypatch):
    systems = []

    def handler(req):
        b = json.loads(req.content)
        systems.append(b["messages"][0]["content"])
        return _ok(b["model"], json.dumps(REPLY))

    _install(handler, monkeypatch, models="m-a")
    text = "If the customer has failed to log in 2 or more times in the 45 minutes before this event, hold it"
    asyncio.run(llm.ask(text))
    asyncio.run(llm.ask(text, feedback=["unknown keyword"]))
    first, retry = systems
    assert "f.failed_logins_45m:" in first and "f.card_max_30m:" not in first
    assert "f.card_max_30m:" in retry  # the retry offers every feature
    assert len(first) < len(retry)


def _batch_reply(model, n, skip=()):
    rules = [{"id": i + 1, **REPLY, "when": {"fact": "event.amount", "op": "gte", "value": i + 1}}
             for i in range(n) if i + 1 not in skip]
    return _ok(model, json.dumps({"rules": rules[::-1]}))  # out of order: mapped back by id


def test_rules_arriving_together_share_one_call(monkeypatch):
    bodies = []

    def handler(req):
        b = json.loads(req.content)
        bodies.append(b)
        return _batch_reply(b["model"], 3)

    _install(handler, monkeypatch)

    async def three():
        return await asyncio.gather(*(llm.ask(f"hold it if the amount is {i + 1} or more") for i in range(3)))
    outs = [llm.parse_json_object(o) for o in asyncio.run(three())]
    assert len(bodies) == 1 and "TEXT 3:" in bodies[0]["messages"][1]["content"]
    assert [o["when"]["value"] for o in outs] == [1, 2, 3] and all("id" not in o for o in outs)
    assert bodies[0]["max_tokens"] > 450  # room for three replies


def test_batch_reply_missing_a_text_falls_back_to_own_call(monkeypatch):
    bodies = []

    def handler(req):
        b = json.loads(req.content)
        bodies.append(b)
        if "TEXT 1:" in b["messages"][1]["content"]:
            return _batch_reply(b["model"], 2, skip={2})
        return _ok(b["model"], json.dumps(REPLY))

    _install(handler, monkeypatch)

    async def two():
        return await asyncio.gather(llm.ask("rule one"), llm.ask("rule two"))
    first, second = (llm.parse_json_object(o) for o in asyncio.run(two()))
    assert first["when"]["value"] == 1 and second == REPLY and len(bodies) == 2


def test_batch_all_rate_limited_fails_every_caller(monkeypatch):
    def handler(req):
        return httpx.Response(429, headers={"retry-after": "60"}, json={"error": {"message": "rl"}})

    _install(handler, monkeypatch)

    async def two():
        return await asyncio.gather(llm.ask("a"), llm.ask("b"), return_exceptions=True)
    assert all(isinstance(r, RuntimeError) for r in asyncio.run(two()))


def test_output_budget_fits_tokens_per_minute():
    assert llm._out_budget("x" * 3000, "y", 10000) <= llm.TPM_LIMIT - 1000
    assert llm._out_budget("x" * 30, "y", 450) == 450


def test_topics_detected():
    from rules.compiler.compact_table import relevant_types
    t = relevant_types("the account already made 1 outgoing payment (a transfer, MFS cash-out, "
                       "card payment or bill payment)")
    assert {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"} <= t
    assert relevant_types("the customer's SIM was swapped") == {"SIM_SWAP"}


def test_compact_table_covers_every_keyword_and_is_small():
    t = compact_table.table()
    for name in list(K.FEATURES) + sorted(K.BUILTIN_KEYS) + list(K.EVENT_FIELDS):
        assert name + ":" in t or name + "\n" in t or t.endswith(name), name
    prompt = llm.system_prompt()
    assert "{{RULE_LANGUAGE}}" not in prompt
    assert len(prompt) < 16000  # about 4K tokens; the full text is about 34K characters


def test_pinned_model_is_used_alone(monkeypatch):
    calls = []

    def handler(req):
        m = json.loads(req.content)["model"]
        calls.append(m)
        return _ok(m, json.dumps(REPLY))

    _install(handler, monkeypatch, models="m-a,m-b")
    asyncio.run(llm.ask("t", model="m-b"))
    asyncio.run(llm.ask("t", ["fix"], model="m-b"))
    assert calls == ["m-b", "m-b"]


def test_qwen_output_reservation_stays_under_its_1000_per_minute_limit(monkeypatch):
    seen = []

    def handler(req):
        b = json.loads(req.content)
        seen.append(b["max_tokens"])
        return _batch_reply(b["model"], b["messages"][1]["content"].count("TEXT "))

    _install(handler, monkeypatch, models="qwen/qwen3.8-27b")

    async def eight():
        return await asyncio.gather(*(llm.ask(f"hold if the amount is {i} or more") for i in range(8)))
    asyncio.run(eight())
    assert seen and all(m <= 900 for m in seen)
