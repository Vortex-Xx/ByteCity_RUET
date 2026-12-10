"""HTTP layer: GET /health, POST /decide (Problem Statement 5). Run with ONE worker."""
from __future__ import annotations

import json
import logging
import os
from contextlib import asynccontextmanager

import orjson
from fastapi import FastAPI, Request
from fastapi.responses import Response

from app import debug, keepalive, official_rules, rules_adapter
from app.registry import SessionRegistry
from app.validation import ValidationError, parse_body, validate_event

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("nightwatch")

MAX_BODY = 256 * 1024


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = keepalive.start()  # no-op unless KEEPALIVE_URL is set
    yield
    if task is not None:
        task.cancel()


app = FastAPI(title="Night Watch", docs_url=None, redoc_url=None, openapi_url=None,
              lifespan=lifespan)
registry = SessionRegistry()


def _json(status: int, body: dict) -> Response:
    try:
        data = orjson.dumps(body)
    except TypeError:  # integers above 64 bits
        data = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    return Response(content=data, status_code=status, media_type="application/json")


if rules_adapter.USING_STUB:
    log.warning("STARTING WITH THE DEFAULT-ONLY STUB EVALUATOR (rules package missing)")
else:
    official_rules.seed()  # spec-given answers: no Groq call, no rate limit for these texts


@app.get("/health")
async def health() -> Response:
    return _json(200, {"status": "ok"})


@app.get("/debug/session/{session_id}")
async def debug_session(session_id: str, request: Request) -> Response:
    """Read-only timeline for the video; 404 unless DEBUG_SECRET is set and sent."""
    if not debug.allowed(request.headers.get("x-debug-secret")):
        return _json(404, {"detail": "Not Found"})
    snap = debug.snapshot(registry, session_id)
    return _json(404, {"error": "UNKNOWN_SESSION"}) if snap is None else _json(200, snap)


@app.post("/decide")
async def decide(request: Request) -> Response:
    raw = await request.body()
    try:
        if len(raw) > MAX_BODY:
            raise ValidationError("MALFORMED_JSON", detail="body too large")
        ev = parse_body(raw)
        validate_event(ev)
        status, body = await registry.handle(ev)
    except ValidationError as e:
        log.info("rejected %s %s", e.code, e.detail)
        return _json(e.status, {"error": e.code})
    return _json(status, body)
