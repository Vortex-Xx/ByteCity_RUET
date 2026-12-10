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
                 │        └─ app/rules_adapter.py → rules/: compile_ruleset(), evaluate()
                 │
  app/explain.py ── explanation rendered from the real trace
```

- **One process, one worker, all state in memory.** A night lasts minutes and nights are isolated, so a database would add latency and give no marks. Everything for a night runs in one asyncio drain loop, one event at a time, so there are no locks and no races.
- **Exact typing.** Every check uses `type(x) is int`, because in Python `True == 1`. Timestamps are parsed once into `_t` (epoch seconds) during validation.
- **Out-of-order and duplicate delivery.** Events wait in a buffer until their seq comes up. A missing seq is given up after `gap_timeout_ms`, and a late copy of it gets `409 STALE_SEQ`. A duplicate gets back a byte-identical copy of the first response. The same seq with a different payload gets `409 PAYLOAD_MISMATCH`.
- **Ledger.** Available balance per account. A HOLD reserves the amount. A verdict of FRAUD releases it and a verdict of LEGIT captures it, crediting the receiver for INTERNAL transfers. Hold capacity counts per Dhaka clock hour; once it is used up, a HOLD becomes an APPROVE with reason `HOLD_CAPACITY_EXCEEDED`. A DECLINE from a rule with freeze freezes the account.
- **Rule compilation without stalling the night.** A ruleset starts compiling when it *arrives*, even if it is still waiting in the buffer, with a 6.5 s deadline. Identical rulesets compile once per process and are shared between sessions. A ruleset that fails to compile gets `422 COMPILATION_FAILED`, and the night carries on with the ruleset's default decision.
- **Recovery from rate limits.** Only complete rulesets are cached. If some rules miss the deadline (for example when the LLM provider is rate-limited), the ruleset is recompiled in the background at about 15 s, 45 s, 105 s and 225 s, and the repaired rules apply to the night's later events, unless a newer ruleset has arrived. The rule texts whose compiled form the spec itself gives (Night 0) are built in, so they never need an LLM call.
- **Several matching rules** (organizers' clarification, 10 Dec): the strictest decision wins (DECLINE > HOLD > APPROVE). `reason_codes` lists the reasons of the matched rules with that decision only, and leaves out `NONE` when other reasons exist. The explanation names the deciding rules and lists any other matched rules separately.

## How English rules become conditions (`rules/`)

The risk desk writes each rule in plain English. This is the one place AI is used; everything else is deterministic code. The design rule: **the LLM proposes, code decides.**

```
rule text ──► regexes: decision · reason · freeze · stop          (never from the LLM)
          └─► LLM (Groq, one call per ruleset): condition JSON
                 └─► repair     event.<built-in> or near-miss name → the built-in
                 └─► verifier   hard errors  → retry with the problems fed back
                                double-checks → one confirm-retry, then accepted
                 └─► cache by text hash (shared by all sessions)
evaluator ◄── condition + night history: strict types, windowed features, facts
```

- **Outcome by regex.** The desk's outcome words are fixed ("hold it for the analysts as an account takeover", "freeze the account", "don't check any further rules"), so decision, reason, freeze and stop are read with regexes. The LLM only translates the condition.
- **Verifier (hard errors, retried with feedback):** shape and nesting; known operators; operator vs value type (`gte` needs an integer, `eq` never compares with `null`, so `is_missing` is used instead); **every number in the text is used** (`"50,000 Taka"` is 50000), and no number appears that is not in the text; **every quoted string is used exactly** (Bangla included); spoken negation (*except when*, *unless*, *it is not the case that*) must stay a `not` group, because `neq`/`not_in` give a different answer when the fact is missing.
- **Double-checks (one retry, then accepted):** a feature name that is not in the table (the retry lists the real features with the same window), an `undefined:<phrase>` name (the retry lists the built-ins), an `event.*` field outside the table. Unknown names are legal (RL 1.6), so a repeated answer is accepted.
- **Repairs in code:** `event.amount_pct_of_monthly_avg` or a near-miss spelling becomes `txn.amount_pct_of_monthly_avg`; one-item groups are unwrapped.
- **Groq, free tier:** `openai/gpt-oss-120b`, `openai/gpt-oss-20b` and `qwen/qwen3.8-27b`, rotated on rate limits. A ruleset's rules go in **one call**, so the instructions are paid for once, and the prompt carries only the keywords relevant to the texts. Compile budget 5.8 s, inside the runtime's 6.5 s deadline. A rule that fails to compile never matches; the rest of the ruleset still works (`422` only if every rule fails). Optional dual-model agreement: `COMPILER_MODEL_B`.
- **Evaluator:** rules in `(priority, id)` order, `stop` honoured, strict JSON types (`true` is never `1`), a missing fact makes a leaf false and `not` of it true, case-insensitive NFC `contains_any`. 49 windowed features from one declarative table, plus 8 built-ins on the Dhaka clock. `facts` holds every built-in or feature read by **all enabled** rules.

**Measured on a 53-rule hand-checked corpus** (`tests/rules/corpus/corpus.json`), live on Groq: 46/53 exact on the first run. The 4 misses that changed decisions (dropped negation twice, merchant id vs category, an invented field) were fixed in code or prompt, and all 4 now compile correctly. Latest full run: 48/53 exact; one more answer differs only in an unknown feature name and behaves identically, and 4 cases were not attempted because testing had reached Groq's daily token limit. Known limit: the LLM can still misread an unusual sentence. The verifier catches wrong numbers, strings, keywords and negation, but not every wrong choice between two real keywords.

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

**Test dashboard** (plain-language, one click): `python dashboard/server.py`, then open http://127.0.0.1:8800. It checks production by default (`--url` for another server): Night 0 told as a story, a rush of 90 simultaneous payments, 12 broken, duplicate or late messages, and "try your own English rule".

Tools: `tools/replay.py` (replays a night file, honouring its out-of-order waves; `--url` for a deployed service), `tools/fuzz.py` (random nights with shuffles, duplicates, drops and bursts; checks invariants), `tools/burst.py` (concurrent load).

## Verified (10 Dec 2026)

- Offline test suite: 481 tests pass (runtime, contract, rules, compiler, corpus, feature and operator audits against the spec).
- Night 0 against the deployed service, with the real Groq compiler: **7/7 deliveries match**.
- Burst against the deployed service: 3 sessions × 30 concurrent requests, all correct, p95 0.52 s.
- Fuzz: 200 random nights, 0 invariant violations.

## Deployment

Docker (`Dockerfile`, python:3.12-slim, `uvicorn --workers 1`) on Render, Singapore region, free plan. Two keep-alives keep it from sleeping: the service pings its own `/health` every 4 minutes (`KEEPALIVE_URL`), and an UptimeRobot monitor checks `/health` every 5 minutes and emails the team if it fails. (`.github/workflows/keepalive.yml` is a backup pinger, disabled because GitHub's schedule is unreliable.) Environment: `GROQ_API_KEY` (secret, set in the dashboard), `KEEPALIVE_URL`, and optionally `DEBUG_SECRET`. See `DEPLOY.md`.

**Known limit:** state is in memory, so a restart or redeploy loses nights that are in progress. It runs as a single instance by design.

## AI assistance

We used AI coding assistants, **Claude** (Anthropic) and **Antigravity** (Google), while building this project: for drafting code, tests and documentation, and for debugging. The result is checked by the test suite, fuzzing and live runs described above.

Separately, the service itself uses an LLM (Groq) for one task only: translating the plain-English rule conditions, as described in "How English rules become conditions". Evaluating the rules and making every decision is deterministic code.
