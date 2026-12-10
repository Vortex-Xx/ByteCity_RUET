# NIGHT WATCH — ByteCity_RUET

BYTE CITY AI Hackathon, RUET CSE Fest 2K27, Mission 01.

A fraud-decision service for a simulated bank night. An automated grader streams events (logins, SIM swaps, transfers, cash-outs, verdicts, rule updates written in plain English) into `POST /decide`. The service answers each one with a decision, reason codes, the rules that matched, the facts they read, the balance after, and an explanation.

**Base URL:** https://bytecity-ruet.onrender.com · `GET /health` → `{"status":"ok"}`

## Architecture

```
            POST /decide
                 │
  app/main.py ── parse + validate (app/validation.py) ── 400 MALFORMED_JSON / MISSING_FIELD / ...
                 │
  app/registry.py ── one Session + Sequencer per session_id (in memory)
                 │
  app/sequencer.py ── reorders by seq, gap timer, duplicates replay the stored body,
                 │     409 PAYLOAD_MISMATCH / STALE_SEQ, starts rule compilation on arrival
                 │
  app/pipeline.py ── bank steps: money in → frozen → funds → rules → hold capacity → freeze → apply
                 │        │
                 │        └─ app/rules_adapter.py → rules/ (Dev 2): compile_ruleset(), evaluate()
                 │
  app/explain.py ── explanation rendered from the real trace
```

- **One process, one worker, all state in memory.** A night lasts minutes and nights are isolated, so a database would add latency and give no marks. Everything for a night runs in one asyncio drain loop, one event at a time, so there are no locks and no races.
- **Exact typing.** Every check uses `type(x) is int`, because in Python `True == 1`. Timestamps are parsed once into `_t` (epoch seconds) during validation.
- **Out-of-order and duplicate delivery.** Events wait in a buffer until their seq comes up. A missing seq is given up after `gap_timeout_ms`, and a late copy of it gets `409 STALE_SEQ`. A duplicate gets back a byte-identical copy of the first response. The same seq with a different payload gets `409 PAYLOAD_MISMATCH`.
- **Ledger.** Available balance per account. A HOLD reserves the amount. A verdict of FRAUD releases it and a verdict of LEGIT captures it, crediting the receiver for INTERNAL transfers. Hold capacity counts per Dhaka clock hour; once it is used up, a HOLD becomes a DECLINE. A DECLINE from a rule with freeze freezes the account.
- **Rule compilation without stalling the night.** A ruleset starts compiling when it *arrives*, even if it is still waiting in the buffer, with a 6.5 s deadline. Identical rulesets compile once per process and are shared between sessions. A ruleset that fails to compile gets `422 COMPILATION_FAILED`, and the night carries on with the ruleset's default decision.

## How English rules become conditions (Dev 2, `rules/`)

> Section owned by Dev 2. Full detail is in `DEVELOPER_2_HANDOFF.md`.

- An LLM (Groq: `openai/gpt-oss-120b`, `openai/gpt-oss-20b` and `qwen/qwen3.8-27b`, rotated on rate limits) turns each rule's condition into the JSON condition language. The rules of a ruleset are sent together in one call, with a prompt that holds only the keywords relevant to them.
- Decision, reason, freeze and stop are taken from the text with **regexes**, not from the LLM.
- A deterministic verifier checks every reply: known keywords, operator and value types, every number and quoted string in the text actually used. A reply that fails is retried with the problems fed back. A rule that still fails never matches; the rest of the ruleset still works.
- The evaluator computes built-in facts and windowed features from the night's history with strict types, and returns every fact the enabled rules read.

## Endpoints

| Route | Answer |
|---|---|
| `GET /health` | `200 {"status":"ok"}` |
| `POST /decide` | `200` decision body · `400`/`409 {"error": CODE}` · `422 {"error":"COMPILATION_FAILED"}` |
| `GET /debug/session/{id}` | Read-only timeline of a night, for the video. `404` unless `DEBUG_SECRET` is set on the server and sent in the `X-Debug-Secret` header. |

## Run locally

```
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
.venv/Scripts/python -m pytest -q                                   # full suite, offline
.venv/Scripts/python tools/replay.py fixtures/Night_Watch_Night_0.json   # needs GROQ_API_KEY
uvicorn app.main:app --port 8000 --workers 1
```

Tools: `tools/replay.py` (replays a night file, honouring its out-of-order waves; `--url` for a deployed service), `tools/fuzz.py` (random nights with shuffles, duplicates, drops and bursts; checks invariants), `tools/burst.py` (concurrent load).

## Verified (10 Dec 2026)

- Offline test suite: all tests pass (runtime, contract, rules, corpus).
- Night 0 against the deployed service, with the real Groq compiler: **7/7 deliveries match**.
- Burst against the deployed service: 3 sessions × 30 concurrent requests, all correct, p50 0.36 s.
- Fuzz: 200 random nights, 0 invariant violations.

## Deployment

Docker (`Dockerfile`, python:3.12-slim, `uvicorn --workers 1`) on Render, Singapore region, free plan. Two keep-alives keep it from sleeping: the service pings its own `/health` every 4 minutes (`KEEPALIVE_URL`), and an UptimeRobot monitor checks `/health` every 5 minutes and emails the team if it fails. (`.github/workflows/keepalive.yml` is a backup pinger, disabled because GitHub's schedule is unreliable.) Environment: `GROQ_API_KEY` (secret, set in the dashboard), `KEEPALIVE_URL`, and optionally `DEBUG_SECRET`. See `DEPLOY.md`.

**Known limit:** state is in memory, so a restart or redeploy loses nights that are in progress. It runs as a single instance by design.

## Team

- Dev 1: runtime (`contracts.py`, `app/`, `tools/`, deploy). See `DEVELOPER_1_HANDOFF.md`.
- Dev 2: rules (`rules/`). See `DEVELOPER_2_HANDOFF.md`.
