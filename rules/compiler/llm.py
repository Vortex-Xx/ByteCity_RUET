"""Thin async Groq client for rule compilation (team decision 10 Dec 2026: Groq free tier
instead of the Claude API). Key comes from GROQ_API_KEY.

Free-tier limits are per organization AND per model (requests and tokens, per minute and
per day). So:
  * the prompt is compact by default (COMPILER_PROMPT=compact; "full" = the whole Rule
    Language text, about 2.5x the tokens);
  * COMPILER_MODELS is a comma-separated list tried in order: a model that answers 429 is
    put on cooldown (its retry-after) and the next model is used;
  * if every model is cooling down, wait for the soonest one, at most MAX_WAIT_S.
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
DEFAULT_MODELS = "openai/gpt-oss-120b,llama-3.3-70b-versatile,openai/gpt-oss-20b"
MAX_WAIT_S = float(os.environ.get("COMPILER_MAX_WAIT_S", "4"))
BAD_MODEL_COOLDOWN_S = 600.0  # unknown or decommissioned model: skip it for 10 min


def models() -> list[str]:
    raw = os.environ.get("COMPILER_MODELS") or os.environ.get("COMPILER_MODEL") or DEFAULT_MODELS
    return [m.strip() for m in raw.split(",") if m.strip()]


def model_name() -> str:
    """Primary model; part of the compile-cache key."""
    return models()[0]


def system_prompt() -> str:
    tpl = (_HERE / "prompt.md").read_text(encoding="utf-8")
    if os.environ.get("COMPILER_PROMPT", "compact") == "full":
        table = (_HERE / "rule_language.txt").read_text(encoding="utf-8")
    else:
        from .compact_table import table as compact

        table = compact()
    return tpl.replace("{{RULE_LANGUAGE}}", table)


_SYSTEM: str | None = None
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


async def _call(model: str, system: str, user: str) -> str:
    """One chat completion. Injectable for tests."""
    base = dict(
        model=model,
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        temperature=0,
        max_tokens=1500,
    )
    extra: dict = {"response_format": {"type": "json_object"}}
    if "gpt-oss" in model:  # reasoning models: keep reasoning short and out of the reply
        extra.update(reasoning_effort="low", include_reasoning=False)
    try:
        r = await _client().chat.completions.create(**base, **extra)
    except Exception as exc:
        if _status(exc) != 400:
            raise
        log.info("model %s rejected optional params (%s); retrying plain", model, exc)
        r = await _client().chat.completions.create(**base)
    return r.choices[0].message.content or ""


async def ask(text: str, feedback: list[str] | None = None, model: str | None = None) -> str:
    """One compilation call (with model rotation on rate limits). Returns the raw reply text.

    `model` pins one model (dual-model agreement in __init__.py); no rotation then.
    """
    global _SYSTEM
    if _SYSTEM is None:
        _SYSTEM = system_prompt()
    user = f"TEXT: {text}\nReply with the JSON object only.\nJSON:"
    if feedback:
        user = (
            f"TEXT: {text}\n\nYour previous JSON had these problems:\n- "
            + "\n- ".join(feedback)
            + "\nFix them and reply with the corrected JSON object only.\nJSON:"
        )
    deadline = time.monotonic() + MAX_WAIT_S
    last_exc: BaseException | None = None
    pool = [model] if model else models()
    while True:
        now = time.monotonic()
        ready = [m for m in pool if _COOLDOWN.get(m, 0.0) <= now]
        for m in ready:
            try:
                return await _call(m, _SYSTEM, user)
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
        soonest = min((_COOLDOWN.get(m, 0.0) for m in pool), default=0.0)
        if soonest > deadline:
            raise RuntimeError(f"all compiler models rate-limited or unusable: {last_exc}")
        await asyncio.sleep(max(0.05, soonest - time.monotonic()))
