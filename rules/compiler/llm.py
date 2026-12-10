"""Thin async Groq client for rule compilation (team decision 10 Dec 2026: Groq free tier
instead of the Claude API). Key comes from GROQ_API_KEY.

Free-tier limits are per organization AND per model (requests and tokens, per minute and
per day). So:
  * the prompt is compact by default (COMPILER_PROMPT=compact; "full" = the whole Rule
    Language text, about 2.5x the tokens);
  * COMPILER_MODELS is a comma-separated list tried in order: a model that answers 429 is
    put on cooldown (its retry-after) and the next model is used;
  * if every model is cooling down, wait for the soonest one, at most MAX_WAIT_S;
  * first attempts that arrive together (a ruleset's rules) go in ONE call, up to BATCH_MAX
    texts, so the long system prompt is paid once, not once per rule; the table offered is
    only the features relevant to the texts. Retries (with feedback) go one by one with the
    full table.
The interface (ask, parse_json_object, model_name, system_prompt) is unchanged for __init__.py.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path

log = logging.getLogger("rules.compiler.llm")

_HERE = Path(__file__).parent
# Text models available to the team key on 10 Dec (each: 8K tokens/min, 1K requests/day).
DEFAULT_MODELS = "openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b"
MAX_WAIT_S = float(os.environ.get("COMPILER_MAX_WAIT_S", "4"))
BAD_MODEL_COOLDOWN_S = 600.0  # unknown or decommissioned model: skip it for 10 min
TPM_LIMIT = int(os.environ.get("COMPILER_TPM_LIMIT", "7000"))  # free tier: 8K (gpt-oss), 7K input (qwen)
OUT_TOKENS_ONE = 450  # reply budget for one rule (gpt-oss reasoning included)
OUT_TOKENS_EACH = 170  # extra reply budget per rule in a batch
QWEN_MAX_OUT = int(os.environ.get("COMPILER_QWEN_MAX_OUT", "900"))  # qwen free tier: 1000 output tokens/min
BATCH_WINDOW_S = float(os.environ.get("COMPILER_BATCH_WINDOW_S", "0.02"))
BATCH_MAX = int(os.environ.get("COMPILER_BATCH_MAX", "8"))  # 1 = no batching


def models() -> list[str]:
    raw = os.environ.get("COMPILER_MODELS") or os.environ.get("COMPILER_MODEL") or DEFAULT_MODELS
    return [m.strip() for m in raw.split(",") if m.strip()]


def model_name() -> str:
    """Primary model; part of the compile-cache key."""
    return models()[0]


def system_prompt(text: str | None = None) -> str:
    """Compact mode: with `text`, only the features relevant to it (fewer tokens per call)."""
    tpl = (_HERE / "prompt.md").read_text(encoding="utf-8")
    if os.environ.get("COMPILER_PROMPT", "compact") == "full":
        table = (_HERE / "rule_language.txt").read_text(encoding="utf-8")
    else:
        from .compact_table import table as compact

        table = compact(text)
    return tpl.replace("{{RULE_LANGUAGE}}", table)


_RR = 0  # round-robin start, so parallel rule compiles go to different models
_CLIENT = None
_COOLDOWN: dict[str, float] = {}  # model -> monotonic time it may be used again


def _client():
    global _CLIENT
    if _CLIENT is None:
        from groq import AsyncGroq  # imported lazily so tests run without it

        _CLIENT = AsyncGroq(max_retries=0, timeout=float(os.environ.get("COMPILER_CALL_TIMEOUT_S", "5.5")))
    return _CLIENT


def parse_json_object(raw: str) -> dict:
    """First '{' to last '}' -> dict. Raises ValueError."""
    a, b = raw.find("{"), raw.rfind("}")
    if a < 0 or b <= a:
        raise ValueError("no JSON object in reply")
    obj = json.loads(raw[a : b + 1])
    if type(obj) is not dict:
        raise ValueError("reply is not a JSON object")
    return obj


def _status(exc: BaseException) -> int | None:
    s = getattr(exc, "status_code", None)
    return s if type(s) is int else None


def _retry_after(exc: BaseException, default: float = 10.0) -> float:
    resp = getattr(exc, "response", None)
    headers = getattr(resp, "headers", None) or {}
    try:
        return max(0.5, float(headers.get("retry-after")))
    except (TypeError, ValueError):
        return default


class RateLimited(RuntimeError):
    """Every usable model is cooling down past MAX_WAIT_S: retrying now only burns quota."""


async def _call(model: str, system: str, user: str, max_tokens: int = 450) -> str:
    """One chat completion."""
    base = dict(
        model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0,
        max_tokens=max_tokens,
    )
    extra: dict = {"response_format": {"type": "json_object"}}
    if "gpt-oss" in model:  # reasoning models: keep reasoning short and out of the reply
        extra.update(reasoning_effort="low", include_reasoning=False)
    elif "qwen" in model:  # qwen3: no thinking, nothing but the answer in the reply
        extra.update(reasoning_effort="none", reasoning_format="hidden")
        # Free tier: qwen also has 1000 OUTPUT tokens/min, and a request whose max_tokens
        # exceeds it is refused outright ("Request too large"). Its replies have no
        # reasoning (~90 tokens per rule), so a batch of 8 fits in this cap.
        base["max_tokens"] = min(max_tokens, QWEN_MAX_OUT)
    try:
        r = await _client().chat.completions.create(**base, **extra)
    except Exception as exc:
        if _status(exc) != 400 or "model" in str(exc).lower():
            raise
        log.info("model %s rejected optional params (%s); retrying plain", model, exc)
        r = await _client().chat.completions.create(**base)
    u = getattr(r, "usage", None)
    if u is not None:
        log.info("groq %s tokens in=%s out=%s", model, getattr(u, "prompt_tokens", "?"),
                 getattr(u, "completion_tokens", "?"))
    return r.choices[0].message.content or ""


def _out_budget(system: str, user: str, want: int) -> int:
    """Groq counts prompt + max_tokens against tokens/minute: never ask for more than fits."""
    prompt_tokens = (len(system) + len(user)) // 3 + 50  # conservative (~3.5-4 chars per token)
    return max(200, min(want, TPM_LIMIT - prompt_tokens))


async def _rotate(system: str, user: str, want_tokens: int, model: str | None = None) -> str:
    """One call, trying models round-robin; rate-limited ones cool down (retry-after).
    `model` pins one model (dual-model agreement in __init__.py): no rotation then."""
    global _RR
    max_tokens = _out_budget(system, user, want_tokens)
    deadline = time.monotonic() + MAX_WAIT_S
    last_exc: BaseException | None = None
    while True:
        now = time.monotonic()
        ms = [model] if model else models()
        _RR = (_RR + 1) % len(ms) if not model else _RR
        order = ms if model else ms[_RR:] + ms[:_RR]
        ready = [m for m in order if _COOLDOWN.get(m, 0.0) <= now]
        for m in ready:
            try:
                return await _call(m, system, user, max_tokens)
            except Exception as exc:
                last_exc = exc
                st = _status(exc)
                if st == 429:
                    _COOLDOWN[m] = time.monotonic() + _retry_after(exc)
                    log.warning("model %s rate-limited; cooling %.0fs", m, _COOLDOWN[m] - time.monotonic())
                elif st in (400, 404) and "model" in str(exc).lower():
                    _COOLDOWN[m] = time.monotonic() + BAD_MODEL_COOLDOWN_S
                    log.error("model %s unusable (%s); skipping it", m, exc)
                else:
                    raise
        soonest = min((_COOLDOWN.get(m, 0.0) for m in ms), default=0.0)
        if soonest > deadline:
            raise RateLimited(f"all compiler models rate-limited or unusable: {last_exc}")
        await asyncio.sleep(max(0.05, soonest - time.monotonic()))


async def _ask_one(text: str, feedback: list[str] | None, model: str | None = None) -> str:
    # first attempt: only the relevant features; a retry (feedback) gets the full table
    system = system_prompt(None if feedback else text)
    user = f"TEXT: {text}\nReply with the JSON object only.\nJSON:"
    if feedback:
        user = (
            f"TEXT: {text}\n\nYour previous JSON had these problems:\n- "
            + "\n- ".join(feedback)
            + "\nFix them and reply with the corrected JSON object only.\nJSON:"
        )
    return await _rotate(system, user, OUT_TOKENS_ONE, model)


# ---- batching: first attempts that arrive together share one call (one system prompt) ----
_PENDING: dict[str | None, list[tuple[str, asyncio.Future]]] = {}  # pinned model -> waiting


def _flush(model: str | None) -> None:
    batch = _PENDING.pop(model, [])
    if batch:
        asyncio.ensure_future(_run_batch(batch, model))


async def _run_batch(batch: list[tuple[str, asyncio.Future]], model: str | None) -> None:
    texts = [t for t, _ in batch]
    try:
        if len(batch) == 1:
            replies = [await _ask_one(texts[0], None, model)]
        else:
            replies = await _ask_many(texts, model)
    except Exception as exc:
        for _, fut in batch:
            if not fut.done():
                fut.set_exception(exc)
        return
    for (_, fut), reply in zip(batch, replies):
        if not fut.done():
            if isinstance(reply, BaseException):
                fut.set_exception(reply)
            else:
                fut.set_result(reply)


async def _ask_many(texts: list[str], model: str | None = None) -> list:
    """Several texts in one call. A text the batch reply lacks gets its own call."""
    system = system_prompt("\n".join(texts))
    user = (
        "Compile each TEXT below separately, exactly as you would compile it alone.\n\n"
        + "\n".join(f"TEXT {i + 1}: {t}" for i, t in enumerate(texts))
        + '\n\nReply with one JSON object only: {"rules": [ ... ]} with one object per TEXT, in order, '
        'each {"id": <TEXT number>, "when": ..., "decision": ..., "reason": ..., "freeze": ..., "stop": ...}.\nJSON:'
    )
    raw = await _rotate(system, user, OUT_TOKENS_ONE + OUT_TOKENS_EACH * len(texts), model)
    got: dict[int, dict] = {}
    try:
        items = parse_json_object(raw).get("rules")
        for pos, item in enumerate(items if type(items) is list else []):
            if type(item) is not dict:
                continue
            i = item.pop("id", None)
            i = i - 1 if type(i) is int and 1 <= i <= len(texts) else pos
            got.setdefault(i, item)
    except ValueError as exc:
        log.warning("batch reply unusable (%s); compiling %d texts one by one", exc, len(texts))
    out: list = []
    for i, t in enumerate(texts):
        if i in got:
            out.append(json.dumps(got[i]))
        else:
            try:
                out.append(await _ask_one(t, None, model))
            except Exception as exc:  # noqa: BLE001 - delivered to that text's caller
                out.append(exc)
    return out


async def ask(text: str, feedback: list[str] | None = None, model: str | None = None) -> str:
    """One compilation (first attempts are batched with others for the same `model` arriving
    within BATCH_WINDOW_S). `model` pins one model (no rotation). Returns the raw reply text."""
    if feedback or BATCH_MAX <= 1:
        return await _ask_one(text, feedback, model)
    loop = asyncio.get_running_loop()
    fut: asyncio.Future = loop.create_future()
    waiting = _PENDING.setdefault(model, [])
    waiting.append((text, fut))
    if len(waiting) >= BATCH_MAX:
        _flush(model)
    elif len(waiting) == 1:
        loop.call_later(BATCH_WINDOW_S, _flush, model)
    return await fut
