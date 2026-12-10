"""Thin async Claude client for rule compilation. Key comes from the environment."""
from __future__ import annotations

import json
import os
from pathlib import Path

_HERE = Path(__file__).parent
DEFAULT_MODEL = "claude-sonnet-5-5"


def model_name() -> str:
    return os.environ.get("COMPILER_MODEL", DEFAULT_MODEL)


def system_prompt() -> str:
    tpl = (_HERE / "prompt.md").read_text(encoding="utf-8")
    rl = (_HERE / "rule_language.txt").read_text(encoding="utf-8")
    return tpl.replace("{{RULE_LANGUAGE}}", rl)


_SYSTEM: str | None = None
_CLIENT = None


def _client():
    global _CLIENT
    if _CLIENT is None:
        from anthropic import AsyncAnthropic  # imported lazily so tests run without it

        _CLIENT = AsyncAnthropic(max_retries=0, timeout=float(os.environ.get("COMPILER_CALL_TIMEOUT_S", "5.5")))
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


async def ask(text: str, feedback: list[str] | None = None, model: str | None = None) -> str:
    """One compilation call. Returns the raw reply text."""
    global _SYSTEM
    if _SYSTEM is None:
        _SYSTEM = system_prompt()
    user = f"TEXT: {text}\nJSON:"
    if feedback:
        user = (
            f"TEXT: {text}\n\nYour previous JSON had these problems:\n- "
            + "\n- ".join(feedback)
            + "\nFix them and reply with the corrected JSON only.\nJSON:"
        )
    kwargs = dict(
        model=model or model_name(),
        max_tokens=1500,
        system=[{"type": "text", "text": _SYSTEM, "cache_control": {"type": "ephemeral"}}],
        messages=[{"role": "user", "content": user}],
    )
    try:
        msg = await _client().messages.create(temperature=0, **kwargs)
    except Exception as exc:  # some models reject temperature; retry once without it
        if "temperature" not in str(exc):
            raise
        msg = await _client().messages.create(**kwargs)
    return "".join(getattr(b, "text", "") for b in msg.content)
