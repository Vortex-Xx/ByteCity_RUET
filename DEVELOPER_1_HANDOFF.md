# DEVELOPER 1 — Handoff (runtime)

Branch: `d1/runtime`. Status at 19:55 BST, 10 Dec 2026: **runtime feature-complete for P0, P1-4, P1-5 and P2-3. Deployed at https://bytecity-ruet.onrender.com, where Night 0 matches 7/7 with the real Groq compiler.**

## 1. Modules implemented

| Blueprint item | Status | Where |
|---|---|---|
| P0-2 `contracts.py` (frozen interface) | Done, exactly as BLUEPRINT 10.2 (+ two type aliases `CompileFn`, `EvaluateFn`) | `contracts.py` |
| P0-1 Skeleton, `/health`, `/decide` | Done | `app/main.py` |
| P0-3 Validation + all error codes | Done | `app/validation.py` |
| P0-4 Sequencer: reorder, gap give-up, duplicates, mismatch, stale | Done | `app/sequencer.py` |
| P0-5 Session state, ledger, pipeline steps 1–7 | Done | `app/session.py`, `app/pipeline.py` |
| P0-6 Holds, Dhaka-hour capacity, verdicts, freeze, INTERNAL credit | Done | `app/pipeline.py`, `app/session.py` |
| P0-11 Night 0 replay harness | Done | `tools/replay.py`, `tests/runtime/test_night0.py` |
| P1-3 (D1 hook) compile prefetch on arrival + deadline | Done | `app/sequencer.py` (`Pending.compiled`, `COMPILE_DEADLINE_S = 6.5`) |
| P1-4 Fuzz harness | Done | `tools/fuzz.py` |
| P1-5 Explanation renderer | Done | `app/explain.py` |
| Burst/load tool for M5 | Done | `tools/burst.py` |
| Keep-alive self-ping for Render free | Done, tested on a real server | `app/keepalive.py` |
| Rules integration point | Done (adapter + labelled stub) | `app/rules_adapter.py` |
| P0-1 Deploy over HTTPS + uptime monitor | Done: Render free plan, Singapore, Docker, auto-deploys from `main`. `KEEPALIVE_URL` self-ping every 240 s (seen in Render logs) plus an UptimeRobot monitor on `/health` every 5 min with email alerts (first check Up). The GitHub Actions pinger (manual run returned 200) is disabled, because its schedule never fired on time | `render.yaml`, `DEPLOY.md`, `.github/workflows/keepalive.yml` |
| P2-3 `/debug/session/{id}` timeline for the video | Done. Returns 404 unless `DEBUG_SECRET` is set and sent as `X-Debug-Secret`; read-only | `app/debug.py`, `tests/runtime/test_debug.py` |
| P2-2 JSONL journal | **Not built, on purpose.** Render's free plan has no persistent disk, so a restart or redeploy wipes the journal along with memory | — |
| README (runtime sections) | Done. The rules section is a summary for Dev 2 to check | `README.md` |

## 2. Files created
`contracts.py`, `app/{__init__,main,validation,registry,sequencer,session,pipeline,explain,rules_adapter}.py`,
`tests/conftest.py`, `tests/test_contract.py`, `tests/runtime/{helpers,stub_rules,test_night0,test_sequencer,test_ledger,test_validation}.py`,
`tools/{replay,fuzz,burst}.py`, `fixtures/Night_Watch_Night_0.json`, `BLUEPRINT.md`, `CLAUDE.md`,
`Dockerfile`, `.dockerignore`, `requirements.txt`, `requirements-dev.txt`, `.env.example`, `.gitignore`, this file.

## 3. Files modified
None owned by Dev 2. No `rules/` file was created or touched.

## 4. APIs exposed
- `GET /health` → `200 {"status":"ok"}`
- `POST /decide` → `200` body per Problem Statement 8 | `400/409 {"error": CODE}` | `422 {"error":"COMPILATION_FAILED"}` (SESSION_START / RULES_UPDATE only). A `500 {"error":"INTERNAL"}` is returned only if a bug raises inside the pipeline (logged; the night continues).
- No other routes (FastAPI docs/openapi are disabled).

## 5. Database interactions
None (BLUEPRINT 4.2). All state is in memory in `SessionRegistry` (the only global), one entry per `session_id`. Nights are evicted 30 min after SESSION_END or 6 h idle; hard cap 5000.

## 6. Dependencies
Runtime: `fastapi`, `uvicorn[standard]`, `orjson` (pinned in `requirements.txt`). Dev: `httpx`, `pytest` (`requirements-dev.txt`). Dev 2 appends the Groq client (`groq`, pinned) to `requirements.txt`.

## 7. Environment variables
| Var | Used by | Default |
|---|---|---|
| `PORT` | Dockerfile CMD | 8000 |
| `LOG_LEVEL` | `app/main.py` | INFO |
| `GROQ_API_KEY` | Dev 2's compiler (Groq, team decision 10 Dec). Leave `COMPILER_MODEL(S)` unset so models rotate on 429 | — |
| `KEEPALIVE_URL` | `app/keepalive.py`: self-ping of the public `/health` (free-host sleep backup) | empty = off |
| `KEEPALIVE_INTERVAL_S` | `app/keepalive.py` | 240 (min 30) |
| `DEBUG_SECRET` | `app/debug.py`: enables `GET /debug/session/{id}` (header `X-Debug-Secret`) | empty = route returns 404 |

## 8. Setup and commands
```
python -m venv .venv
.venv/Scripts/pip install -r requirements-dev.txt            # (bin/ on Linux/macOS)
.venv/Scripts/python -m pytest -q                            # all tests
.venv/Scripts/python tools/replay.py fixtures/Night_Watch_Night_0.json            # in-process
.venv/Scripts/python tools/replay.py fixtures/Night_Watch_Night_0.json --url URL  # deployed
.venv/Scripts/python tools/fuzz.py --nights 200 --parallel 20
.venv/Scripts/python tools/burst.py --url URL --sessions 3 --rush 30
uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1    # ONE worker, always
docker build -t nightwatch . && docker run -p 8000:8000 -e GROQ_API_KEY=... nightwatch
```

## 9. Tests performed and results
- `pytest`: **75 passed, 1 skipped** (the skip is the contract test, which waits for `rules/`).
  - Night 0 replay with the wave `[4,3]` sent out of order: **7/7** status and body match (`explanation` ignored), and two runs are identical. This uses the **test stub** rules (`tests/runtime/stub_rules.py`: hand-written Night 0 ASTs and the 3 features Night 0 reads).
  - Sequencer: out-of-order, a gap given up after `gap_timeout_ms`, several gaps, a late copy giving 409 STALE_SEQ, a duplicate after processing returning byte-identical output even after a rules change, a duplicate in flight, a payload mismatch (stored and in flight), an invalid event not taking its turn, a 422 taking its turn and repeating on duplicates, a failed SESSION_START falling back to its default, SESSION_START duplicate and mismatch, compile prefetch running in parallel with a gap wait.
  - Ledger: a 30-request reversed rush never overdraws and follows seq; money in and system declines carry no facts; hold reserve, FRAUD release, LEGIT capture and a repeated verdict; verdicts with no money effect (non-HOLD, future, non-money); hold capacity per Dhaka hour, including turning HOLD into APPROVE, not counting that toward capacity, and resolution not giving capacity back; freeze, then ACCOUNT_FROZEN, then a credit still landing; INTERNAL credit on approve and on LEGIT only; a FRAUD verdict setting `counterparty.confirmed_fraud`; 4 sessions interleaved; UNKNOWN_ACCOUNT, including an INTERNAL payee.
  - Validation: every 400 code, null vs absent, `True` vs `1` for amount/seq/success, malformed and impossible timestamps (`2026-02-30`), enums, nullable memo, unknown extra fields ignored, SESSION_START config.
- `tools/fuzz.py`: 200 nights (seed 7) and 100 nights (seed 99), 20 nights at once, with shuffled waves, duplicates, ~7% drops and 30-request bursts: **0 invariant violations**. The checks were: messy answers equal clean in-order answers, duplicates identical, no negative balance, late copies give STALE_SEQ.
- A real uvicorn server (1 worker) over HTTP:
  - Night 0 replay: 6/7. Seq 6 differs only because the server ran without the `rules/` package, so it used the default-only stub (expected). Every runtime-owned field (statuses, ACKs, `balance_after` path) matched.
  - Burst: 3 sessions × 30 requests, all correct, p95 0.41 s. 10 × 30 is also correct.
  - In-process server time is under 2 ms per request; the rest is local client overhead.
- Docker image: built (236 MB) and run locally, `/health` ok, Night 0 6/7 (seq 6 = stub, expected), 3×30 burst correct.
- **Not tested:** any deployed URL, and the real `rules/` package (not merged yet).

## 10. Design decisions and spec interpretations (runtime side)
- **Order of checks:** body → `type` (absent → MISSING_FIELD, non-string or unknown → UNKNOWN_TYPE) → envelope → type fields → UNKNOWN_SESSION → UNKNOWN_ACCOUNT → sequencer. An event with a 400 changes nothing and is not stored.
- **Duplicate identity** = canonical JSON of the event minus `received_at` (A4). A different payload gives 409 PAYLOAD_MISMATCH, whether the first copy is stored or still in flight.
- **Gap timer** (A3): armed when a buffered event is blocked by a missing seq, and not restarted while it waits for that same seq. It is cancelled while an event is being processed and re-armed afterwards.
- **Stale:** a given-up seq, or anything below `next_expected` that is not stored, gives 409 STALE_SEQ.
- **Compile:** starts when a SESSION_START or RULES_UPDATE arrives. Deadline 6.5 s from arrival, then 422. Any compiler exception also gives 422 (never a hang).
- **Verdict** (A5): money effect only if the stored decision for `ref_seq` is HOLD and the hold is still open. `confirmed_fraud` is set only if `ref_seq` is a processed TRANSFER.
- **Capacity bucket** = `ts[:13]` (the timestamp is always +06:00, so this is the Dhaka date and hour).
- `balance_after` on every money response = the available balance of `account_id` after the event (DECLINE included).
- Duplicates of a failed SESSION_START or RULES_UPDATE replay the stored 422.

## 11. Known limitations
- **No restart persistence:** a process restart loses nights in progress (P2-2 journal not built). Use a host that does not restart or sleep.
- **Not deployed yet**, so the M1 milestone is still open (see 13).
- If the pipeline ever raises (a bug), that event gets HTTP 500 and the night continues. The event is still recorded as taking its turn.
- `/debug/session/{id}` (P2-3) is not built.

## 12. Outstanding issues and open questions for the organizers (BLUEPRINT 2.4)
A1 (decision when several rules match) and A2 (reason_codes when several match) live in Dev 2's evaluator; the policy flags are in `contracts.py`. A3–A5 are implemented as described in section 10 above. The Participant Guidelines document is still missing from the ZIP.

## 13. Integration instructions
1. Dev 2 adds `rules/__init__.py`, `rules/compiler/__init__.py` (exporting `compile_ruleset`) and `rules/evaluator.py` (exporting `evaluate`). No runtime change is needed: `app/rules_adapter.py` picks them up on import, and the startup warning about the stub disappears.
2. Run `pytest -q`. `tests/test_contract.py` stops skipping and checks the signatures and a default-only evaluation.
3. Run `python tools/replay.py fixtures/Night_Watch_Night_0.json`. The in-process replay **without** the test stub must now give 7/7 using the real compiler (needs `GROQ_API_KEY`).
4. Then deploy from `main` and run the replay and burst against the URL.

## 14. Required actions from Dev 2
- Return **every** fact key read by enabled rules in `EvalResult.facts`, minus `event.*` and unknown keys. Missing → `None`. The runtime echoes it verbatim, in dict order.
- Read timestamps from `ev["_t"]` and `h["_t"]` (epoch seconds), already parsed and valid.
- `ctx.history` holds all processed events of every type (including SESSION_START and RULES_UPDATE), excluding the current one. Filter by type yourself.
- `evaluate` must never raise. If it does, the runtime logs it and uses the default.
- `compile_ruleset` should give up on its own LLM calls before about 6 s. The runtime cuts it off at 6.5 s from arrival and answers 422.
- Append `groq` (pinned) to `requirements.txt`.
- **Groq free-tier limits** (check the Limits page in console.groq.com; third-party reports for `gpt-oss-120b` are about 30 requests/min, 1,000 requests/day, 8K tokens/min, 200K tokens/day). One prompt with the whole keyword table may be close to 8K tokens, so it could hit the per-minute token cap on its own. Keep prompts small (only the keyword rows the text could need), make one call per rule, cache by text, and treat a 429 as a fast retry within the deadline, then `CompilationError`.
- The runtime now shares compiles: identical rulesets across sessions make one call (`app/rules_adapter.compile_safe`), and successes are kept for the process lifetime. Compiled rulesets are therefore shared, so **`evaluate` must never mutate a `CompiledRuleset`**.

## 15. Live checks on the deployed service (10 Dec, 19:15–19:55 BST)
- `/health` returned 200, with a round trip of about 90–200 ms. Health checks stayed 200 throughout a redeploy.
- `tools/replay.py fixtures/Night_Watch_Night_0.json --url https://bytecity-ruet.onrender.com` matched 7/7 three times, including after the `KEEPALIVE_URL` redeploy.
- `tools/burst.py`: with 3 sessions × 30 requests (90 concurrent), all were correct, p50 359 ms and p95 407 ms. With 10 sessions × 30 (300 concurrent), all were correct, p50 1.8 s and p95 2.0 s; the free plan's CPU share is the limit at that size.
- `tools/fuzz.py --nights 200 --parallel 20` on the current `main` gave 0 invariant violations.
- **Before grading:** every merge to `main` redeploys and wipes nights in progress. Freeze `main`, or turn off Auto-Deploy in Render → Settings, once the final version is live.

## 16. Groq rate-limit hardening (10 Dec, 20:40 BST)
- **Bug fixed in `app/rules_adapter.py`:** the shared compile cache used to keep partly failed rulesets (a rule that missed the deadline had `NEVER`). After one rate-limited burst, every later night with the same rules reused the broken copy. Only complete rulesets are kept now (`incomplete()`, matched against `rules.compiler.NEVER` by identity).
- **Background repair (`rules_adapter.repair`, `pipeline._schedule_repair`):** a ruleset that was installed incomplete, or failed with a 422, is recompiled at +15 s, +45 s, +105 s and +225 s. Texts that already compiled come from the compiler's per-text cache, so each retry only spends LLM calls on the failed ones. A better result is swapped in for later events, unless the night has since received a newer ruleset or ended (`Session.rules_gen`). Tests: `tests/runtime/test_repair.py`.
- **Live burst (real Groq, in-process):** 6 nights × 8 distinct rules started at once (48 new texts). With the qwen fix below, 31 rules worked right after start, against ~16 before; 45/48 worked by 140 s. Two nights still got 422 at start: the free tier simply has no tokens left in that second.
- Measured free-tier limits: each gpt-oss model allows about one 8-rule batch per minute (8K tokens/min). **qwen also limits output to 1,000 tokens/min**, and refused every batch until `llm.QWEN_MAX_OUT` (900) was added.
- I tried token-aware routing and bigger batches: no measured gain (14–16/53 either way), so both were reverted.

## 17. Official rule texts seeded (10 Dec, 21:10 BST)
`app/official_rules.py` holds the 3 rule texts whose compiled form the spec gives (RL §1.7, Night 0). `main.py` seeds them into `rules.compiler.CACHE` at startup, through the compiler's own `text_key`/`CACHE.put`, so Dev 2's files are unchanged. A night that reuses one of these texts compiles instantly, with no Groq tokens and no rate limit. Test: `tests/runtime/test_official_rules.py` replays Night 0 through the **real** compiler with the LLM switched off, and gets 7/7.
