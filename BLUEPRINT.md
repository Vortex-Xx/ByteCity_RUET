# NIGHT WATCH — Engineering Blueprint (BYTE CITY AI Hackathon, RUET CSE Fest 2K27, Mission 01)

> Written 10 Dec 2026, 18:10 BST. **Submissions lock at 22:00 BST tonight.** Every time in this plan is Bangladesh time, on the clock.
> Commit this file to the repo root as `BLUEPRINT.md`. Also copy §10 and §11 into `CLAUDE.md`/agent context so both developers' AI tools work from the same contract.

---

## 0. Executive summary (read this if nothing else)

1. **What you build:** one HTTPS service with `GET /health` and `POST /decide`. An automated grader streams simulated "bank nights" into it and checks every response field by field. **No frontend, no auth, no database and no live demo are judged.** The only human-facing item is an explanation video, and it is used only to break ties.
2. **Where the 100 marks come from:** exactness. Facts & features (18), rule engine (14), concurrency (12), out-of-order (12), Taka (12), ledger (10), idempotency (9), validation (7), isolation (6). The Taka score is 1.0 when you apply the official rules **exactly**. Adding "smart" fraud checks of your own **lowers** your score (Rule Language §1.7, Street Tip).
3. **Where AI is actually needed:** turning each rule's spoken English into an exact condition tree. The rules explicitly allow "a hand-written parser, a local model or an AI API". That is the single AI component. Everything else is deterministic engineering.
4. **Architecture:** one Python 3.12 FastAPI process with one worker. All state is in memory, partitioned per `session_id`. Each session has a sequencer that re-orders events and gives up on gaps after `gap_timeout_ms`. A deterministic ledger and pipeline. A declarative feature registry covering every keyword-table feature. An LLM rule compiler with deterministic verification and caching. Deploy on an always-on host; it must not sleep.
5. **Split:** Dev 1 (Claude) owns the **runtime**: HTTP, validation, sequencing, idempotency, ledger, pipeline, verdicts, deploy. That covers about 56 marks. Dev 2 (Antigravity + Claude) owns the **rules**: compiler, evaluator, built-in facts and features. That covers about 32 marks plus most of the Taka score. The two meet at one frozen interface file, `contracts.py`, which is written by 18:35.
6. **Biggest risks:** (a) three spec ambiguities that Night 0 does not settle (see §2.4), (b) LLM mistranslation, (c) a host that sleeps or restarts during the 48-hour evaluation, (d) Python's `True == 1`.

---

## 1. ZIP archive analysis report

### 1.1 Inventory (verified by extracting the archive)

| File | Size | What it contains | Why it matters | Effect on implementation |
|---|---|---|---|---|
| `problem_set/Night_Watch_Problem_Statement.pdf` | 17 pp | Scenario, API contract, timing, request and response schemas, error codes, bank mechanics (pipeline, holds, verdicts, freeze), scoring, submission | **The specification** for the runtime | Defines every module Dev 1 builds, plus the scoring dimensions |
| `problem_set/Night_Watch_Rule_Language.pdf` | 16 pp | Rule AST, operators, strict typing, missing-fact semantics, the desk's speaking conventions, 422 semantics, **keyword table** (event fields, built-ins, ~35 features) | **The specification** for the rule engine | Defines everything Dev 2 builds; the keyword table becomes code |
| `problem_set/Night_Watch_Night_0.json` | 6 KB | Practice night P-03: 7 deliveries, including one out-of-order wave `[4,3]`, exact expected status and body for each, and a reference Taka saved of −22500 | The only ground truth and the only end-to-end test | Becomes the first replay test. It also fixes the response shape, the facts shape and the explanation style |

### 1.2 Referenced but **not in the ZIP**

- **"Night Watch Participant Guidelines"**, which holds the rules of conduct and the submission form. The problem statement says to read it, but it is not in the archive. **Action:** get it from the organizers before 19:00. It may restrict AI-API use, repo visibility or the video format.
- The submission form URL. It is presumably in the Guidelines.

### 1.3 Key facts extracted from Night 0

- Non-money events return exactly `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`, with no `facts` and no `balance_after`.
- The money event at seq 6 (a 15000 TRANSFER, balance 80000) expects `HOLD`, `["ACCOUNT_TAKEOVER"]`, `["R-ATO-03"]`, `actions:[]`, `balance_after: 65000` (the hold reserves the amount), and `facts` holding **exactly** the four non-`event.*` keys read by the enabled rules: `f.mins_since_sim_swap: 15`, `counterparty.is_new: true`, `f.out_count_10m: 0`, `f.failed_logins_45m: 2`. Note that `event.amount` is read by R-ATO-02 but is **not** echoed.
- Facts come from **all enabled rules**, including R-ATO-02, which did not match. They do not come only from the matched rules.
- `f.failed_logins_45m` counts the login at seq 2, which came **before** the RULES_UPDATE (seq 5) that introduced the rule. This confirms that history is kept for all events and features are computed on demand.
- The explanation style is `"HOLD by R-ATO-03 (ACCOUNT_TAKEOVER); facts: k=v, …"`. It is not scored.
- `saved_reference: -22500` means this transfer was legitimate (−1.5 × 15000), and the official rules still held it. This confirms that you are scored against the rules, not against the truth.
- The grader sends seq 4 before seq 3 (a wave with up to 100 ms of stagger).

---

## 2. Problem and competition analysis

### 2.1 The real problem
A **deterministic, stateful, order-restoring event processor** with a **natural-language-to-AST rule compiler** in front of a strictly typed rule evaluator. "Fraud detection" is the story; the measured task is *exact replication of a reference engine under messy delivery*.

### 2.2 Mandatory vs optional

| Mandatory (graded) | Optional / not graded |
|---|---|
| `/health`, `/decide`, always up for 48 h | Frontend ("not required and is not judged") |
| Per-session state and isolation | Auth (the grader sends no credentials) |
| Re-ordering, duplicates, stale and lost events | A persistent DB |
| Validation errors with exact status and code | `explanation` text (required but not scored) |
| Ledger: balance, holds, freeze, verdicts, capacity | Video (tie-break only) |
| Rule compile and evaluate, facts | |
| Public GitHub repo (or shared with the organizers) | |

### 2.3 What "winning" means here
Rank = total score, then total Taka saved, then video. Because Taka is normalized against the *correct service*, the Taka score and the total score both come down to **being exactly correct**. The winning strategy is not more features. It is **zero-defect conformance plus robustness**.

### 2.4 Contradictions, gaps and hidden requirements

| # | Issue | Evidence | Recommended handling |
|---|---|---|---|
| A1 | **How the final decision is chosen when several non-stop rules match is never stated.** | RL §1.2 defines stop only. PS §10.2 step 6 says "any matched DECLINE rule has freeze". That wording implies several matched rules can contribute and the final decision can be DECLINE while other rules matched, which points to severity aggregation. | Default policy is **most severe wins: DECLINE > HOLD > APPROVE**. Keep it as a one-line constant `DECISION_POLICY`, with "first_match" as the alternative. Ask the organizers. |
| A2 | **What goes into `reason_codes` when several rules match.** | "From the matched rules … Order matters. ["NONE"] when there is nothing to report." | Default: the reasons of the matched rules in evaluation order, with `NONE` removed and duplicates removed (first occurrence kept); if the result is empty, `["NONE"]`. When no rule matches: `[default.reason]`. Keep the alternative ("only the rules whose decision equals the final decision") behind a flag. Ask. |
| A3 | **When the gap timer starts.** | "Gap timeout 1500 ms"; late copies arrive ≥ 4 s after their slot was given up | Start the timer when a gap first blocks a buffered event, and restart it for the next gap. The margins (100 ms stagger vs 1500 ms timeout vs ≥ 4 s for late copies) make the exact choice nearly irrelevant. |
| A4 | **What "same payload" means for duplicates.** | `received_at` "has no order", is delayed by different amounts, and is never used | Compare a canonical JSON of the event **minus `received_at`**. A difference anywhere else gives 409 `PAYLOAD_MISMATCH`. |
| A5 | A FRAUD verdict whose `ref_seq` was never processed | The verdict has "no money effect", but the payee is only known if the transfer was processed | Mark the payee as confirmed fraud only when `ref_seq` is a processed TRANSFER in this session. |
| A6 | **Never return 422 on purpose.** | "422 … Never the expected answer" | If one rule fails to compile, keep the rest and make that rule never match, then return ACK. Return 422 only if the whole ruleset is unusable (for example, every LLM attempt timed out). |
| A7 | Python `bool` is an `int` (`True == 1`, `isinstance(True, int)`) | RL §1.4: types are strict | Every type check uses `type(x) is int` / `type(x) is bool`. This needs its own unit tests. |
| A8 | A rule may mention a keyword that is not in the table (for example a "risk score", or `f.failed_logins_15m`) | RL §1.6 item 5 | The compiler emits that name as is. The evaluator treats every unknown key as missing, and `not` around it becomes true. Unknown keys may be echoed in facts as `null` or left out; leave them out. |
| A9 | The service must stay **one process** | In-memory session state | Use `uvicorn --workers 1` and no autoscaling beyond one instance. |
| A10 | The host must not sleep | Health is only waited for before the *first* night; later nights get the 8-second limit | Use an always-on plan plus an external uptime ping every 5 minutes. |
| A11 | Compilation counts toward the 8-second limit | RL §1.8 | Compile rules in parallel, use a 6-second LLM budget, cache by text hash, and start compiling **when the event arrives**, even while it is buffered. |

Send A1–A5 to the organizers in one message by 18:45. Build with the defaults above until they answer.

---

## 3. Competitive differentiation strategy

Honest framing: judging is automated, so every differentiator below is a **correctness or robustness multiplier**, not a showpiece.

| # | Differentiator | What / how | Why it beats a typical submission | Judging impact | Novel or standard? |
|---|---|---|---|---|---|
| D1 | **Verified LLM compilation** | The LLM produces the condition AST as strict JSON. Deterministic checks then (1) confirm every key is in the keyword table or is passed through as "undefined", (2) confirm the **numbers** in the text and in the AST are the same set, (3) confirm every **quoted string** in the text appears in the AST, (4) take decision, reason, freeze and stop from the text with **regexes**, because the desk's outcome words are fixed (RL §1.7), (5) check the operator against the value type. If any check fails, the call is retried with the error appended. | Most teams trust the LLM output. Here the outcome (decision, reason, freeze, stop) never depends on the LLM, and silent number or string errors are caught. | Rule engine 14 + Facts 18 + Taka 12 | Novel |
| D2 | **Dual-model agreement (P1)** | Two compilations run in parallel (two models, or the same model twice). If their canonical ASTs agree, accept. If they disagree, a third call breaks the tie. | Cuts the mistranslation rate on unusual wording | Same as D1 | Novel |
| D3 | **Declarative feature registry** | Each of the ~35 features is one data row: `kind ∈ {count, distinct, sum, max, latest_value, mins_since}`, `types`, `key`, `filter`, `window`, `include_current`, `empty → 0 or missing`. One generic function computes them all. | Removes 35 hand-written loops and their off-by-one errors. Feature-specific details (`include_current`, `≤100`, `≥10000`, LOGIN in `cust_amt`) are visible in one table that can be checked against the PDF line by line. | Facts & features 18 | Novel for a hackathon |
| D4 | **Arrival-time compile prefetch** | A RULES_UPDATE starts compiling as soon as it arrives, even while buffered behind a gap | Keeps the 8-second limit safe under rush plus compile | Out-of-order and rule engine | Standard idea, rarely done |
| D5 | **Single-threaded per-session actor** | Every event of a session runs in strict seq order inside a single asyncio loop. A rush of 30 is serialized without locks around balances. | Concurrency correctness by construction, with no race-condition debugging | Concurrency 12, Ledger 10 | Standard, done right |
| D6 | **Replay and fuzz harness** | Replays Night 0 with its real waves. Generates synthetic nights with shuffled waves, duplicates, drops and 30-request bursts, and checks **invariants** (balance never negative, same seq gives the same response, determinism across two runs). | Teams without a harness find bugs only after scoring | All dimensions | Standard, high return |
| D7 | **Faithful explanation** | Rendered from the actual trace: the matched rules, the deciding rule, and the facts | Required field; the video can show it | Tie-break | Standard |

Explicitly **rejected**: a dashboard or frontend (not judged), a chatbot (not useful), ML fraud scoring (would make answers wrong), microservices (they break in-memory ordering).

---

## 4. Complete technical architecture

### 4.1 Diagram

```mermaid
flowchart LR
  G[Grader] -- HTTPS POST /decide --> API[FastAPI app\n1 worker, asyncio]
  G -- GET /health --> API
  API --> V[validation.py\nschema + error codes]
  V -->|400 errors| API
  V --> SR[SessionRegistry\nsession_id -> Session]
  SR --> SQ[Sequencer\nbuffer, gap timer,\nduplicates, stale]
  SQ -->|in seq order| P[pipeline.py\nsteps 1-7]
  P --> L[Ledger\nbalances, holds,\nfreezes, capacity]
  P --> E[evaluator.py\nAST + strict types]
  E --> F[features.py\nregistry over history]
  E --> B[builtins.py\naccount, txn, counterparty]
  SQ -->|RULES_UPDATE / START| C[compiler/\nLLM + verifier + cache]
  C --> LLM[(Claude API)]
  P --> H[(Session history\n+ response store)]
  SQ --> API
```

### 4.2 Components and responsibilities

| Layer | Decision | Reason |
|---|---|---|
| Frontend | **None** | Not judged. A read-only `/debug/session/{id}` endpoint (P2) serves the video. |
| Backend | Python 3.12, FastAPI, uvicorn (1 worker), orjson | asyncio futures make "hold the HTTP request until its turn" trivial. Integers are unbounded (RL: numbers may exceed 32 bits). Fastest to write in 4 hours. |
| Database | **None. In-memory dicts per session.** P2: an append-only JSONL journal per session for restarts. | A night lasts minutes and nights are isolated. A DB adds latency and failure modes and earns no marks. |
| AI | Claude API through the `anthropic` SDK, called only for rule-text compilation. Temperature 0. Structured JSON output. | The only part that needs language understanding. |
| Auth | None on `/decide`. Optional secret header on `/debug`. | The grader sends no credentials. |
| Deployment | Docker image on an **always-on** single instance (any host with HTTPS whose plan does not sleep idle services), plus an external uptime monitor | Sleeping free tiers fail mid-evaluation |
| Logging | Structured JSON logs: session, seq, type, status, decision, latency, compile time | Debugging during the 48 h window |

### 4.3 Request lifecycle

1. Parse the body. If it is not JSON or not an object: 400 `MALFORMED_JSON`.
2. If `type` is not a known type: 400 `UNKNOWN_TYPE`.
3. Field validation per type (§10.3): 400 `MISSING_FIELD` or `INVALID_FIELD`.
4. If the session is unknown (and the type is not SESSION_START): 400 `UNKNOWN_SESSION`. Then the account checks: 400 `UNKNOWN_ACCOUNT`.
   *An invalid event changes nothing and does not take its seq's turn.*
5. Sequencer:
   - If the seq was processed: compare payloads. Equal: return the stored response (status and body, including a stored 422). Different: 409 `PAYLOAD_MISMATCH`.
   - If the seq was given up, or is below `next_expected` without having been processed: 409 `STALE_SEQ`.
   - If the seq is buffered (a duplicate in flight): compare payloads, then await the same future.
   - Otherwise buffer it, create a future, call `drain()`, and await the future.
6. `drain()`: while `next_expected` is buffered, process it with the pipeline and resolve its future. If the next seq is missing and the buffer is not empty, arm a timer (`gap_timeout_ms`). When the timer fires and the seq is still missing, add it to `given_up`, advance, and drain again.
7. The pipeline produces a response, stores it under the seq, and appends the event to the history.

### 4.4 Important algorithms

**Pipeline (PS §10.2)** for money events:
```
if type in {SALARY_CREDIT, REMITTANCE_IN}: credit; APPROVE ["NONE"]; facts omitted
elif account frozen: DECLINE ["ACCOUNT_FROZEN"], matched [], actions []
elif available < amount: DECLINE ["INSUFFICIENT_FUNDS"], matched [], actions []
else:
  r = evaluate(ruleset, event, ctx)               # decision, reasons, matched, freeze_any, facts
  if r.decision == HOLD and capacity[hour_bucket(ts)] >= cap: decision=APPROVE; reasons=["HOLD_CAPACITY_EXCEEDED"]
  elif r.decision == HOLD: capacity[hour_bucket]+=1
  actions = [FREEZE] if decision==DECLINE and r.freeze_any else []
  apply: APPROVE -> debit (+ credit the INTERNAL receiver); HOLD -> reserve; DECLINE -> nothing
balance_after = available(account_id)
```
`hour_bucket` is the event's `ts` date plus hour (already in +06:00).

**Verdicts:** if the stored response for `ref_seq` is HOLD and still open: FRAUD releases the reservation; LEGIT captures it and credits the INTERNAL receiver. Separately, FRAUD on a processed TRANSFER adds its `counterparty.account_id` to `confirmed_fraud`. The response is always the plain ACK.

**Evaluator:** rules are sorted by `(priority, id)` (codepoint order), disabled rules are skipped, and the loop stops after a matched stop rule. Leaf semantics follow RL §1.4 exactly: missing or wrong type gives false; `eq` needs the same JSON type; numeric operators need `type is int`; `contains_any` uses NFC plus `lower()` on both sides; an empty `in` is false and an empty `not_in` is true; `is_missing` is true on absent or None; an empty `all` is true and an empty `any` is false.

**Facts:** the union of the fact keys read by **all enabled** rules, minus `event.*`, minus keys that are not in the keyword table. Each value is computed for this event; missing gives `null`.

**Windows:** `ts ∈ [t − W·60 s, t]` on whole-second timestamps. "mins since" is `floor((t − t_prev)/60)`.

### 4.5 Security considerations
- Memos are data and never reach the LLM. Only the desk's rule texts are sent, and the compiler prompt says the text is data.
- Keep the API key in an environment variable. Never commit it, and keep `.env` in `.gitignore`.
- Set a body size limit (for example 256 KB). Cap the number of sessions in memory and evict nights with no activity for 30 minutes after SESSION_END.
- `/debug` routes require a secret header or are disabled in production.

---

## 5. Technology stack justification

| Choice | Why | Rejected alternative |
|---|---|---|
| Python 3.12 + FastAPI | Async futures, unbounded integers, fastest LLM SDK integration, both devs can read it | ASP.NET Core would work, but 64-bit integer edge cases and the time budget favour Python |
| uvicorn, 1 worker | State lives in process memory | Gunicorn with several workers splits sessions across processes, which is fatal |
| orjson | Fast canonical serialization for payload comparison | — |
| `anthropic` SDK | Structured output, low latency on short prompts | A local model is too slow on a small instance and too risky to set up in 4 hours |
| pytest + httpx | Unit and replay tests | — |
| Docker | The same image locally and in production | Buildpacks, which add uncertainty |
| No DB | Not needed (§4.2) | Postgres or Redis add latency and work |

---

## 6. Feature prioritization matrix

Times are developer-minutes. "Impact" means the marks at risk.

### P0 — needed for a valid, scoring submission
| ID | Feature | Owner | Depends on | Cx | Time | Impact | Acceptance criteria |
|---|---|---|---|---|---|---|---|
| P0-1 | Skeleton app, `/health`, deployed over HTTPS | D1 | — | L | 25 | All marks | `curl https://…/health` returns `{"status":"ok"}`, and the host never sleeps |
| P0-2 | `contracts.py` frozen | D1 (D2 reviews) | — | L | 20 | Integration | Both devs import it; no edits after 18:35 without both agreeing |
| P0-3 | Validation and the error codes | D1 | P0-2 | M | 40 | Validation 7 | One test per code per event type |
| P0-4 | Sequencer: reorder, gap give-up, duplicates, mismatch, stale | D1 | P0-2 | H | 60 | OOO 12, Idempotency 9 | Night 0 wave `[4,3]` passes; a dropped seq is given up after 1.5 s; a late copy gets 409 STALE_SEQ; a duplicate returns a byte-identical body |
| P0-5 | Session state, ledger, pipeline steps 1–7 | D1 | P0-2 | M | 50 | Ledger 10, Concurrency 12 | 30 parallel withdrawals on one account never take the balance below 0 |
| P0-6 | Holds, capacity per Dhaka hour, verdicts, freeze, INTERNAL credit | D1 | P0-5 | M | 40 | Ledger, Taka | Unit tests for every branch of PS §10.3–10.5 |
| P0-7 | Evaluator with strict types | D2 | P0-2 | M | 40 | Rule engine 14 | Table tests including `True` vs `1`, missing under `not`, empty lists |
| P0-8 | Built-in facts | D2 | P0-2 | M | 30 | Facts 18 | `first_seen_days` uses the Dhaka calendar; `mins_since_beneficiary_add` matches the payee |
| P0-9 | Feature registry (all ~35 keys) | D2 | P0-2 | H | 75 | Facts 18 | One test per feature against a hand-built history, including window edges and include-current |
| P0-10 | LLM compiler, regex outcome extraction, schema checks, cache | D2 | P0-7 | H | 60 | Rule engine, Facts, Taka | Both Night 0 rulesets compile to exactly the ASTs in RL §1.7 |
| P0-11 | Night 0 replay harness | D1 | P0-4 | L | 25 | Verification | All 7 deliveries match status and body (ignoring `explanation`) |

### P1 — competitive (after the P0 integration at 20:15)
| ID | Feature | Owner | Time | Impact | Acceptance |
|---|---|---|---|---|---|
| P1-1 | Number and quoted-string cross-check plus retry with feedback | D2 | 30 | Mistranslation | A perturbed AST is rejected by the check |
| P1-2 | Paraphrase corpus: 40+ rule texts covering every convention in RL §1.7 | D2 | 45 (can be AI-generated, then hand-checked) | Mistranslation | ≥ 95 % exact AST match |
| P1-3 | Compile prefetch on arrival plus parallel per-rule calls | D2 + D1 hook | 20 | 8-second limit | A 6-rule ruleset ACKs in under 5 s |
| P1-4 | Fuzz harness: shuffle, duplicates, drops, bursts, multiple sessions at once | D1 | 40 | Concurrency, Isolation | Invariants hold over 200 random nights |
| P1-5 | Faithful explanation renderer | D1 | 15 | Required field | Matches the Night 0 style |

### P2 — only if everything above is green
| ID | Feature | Owner | Time |
|---|---|---|---|
| P2-1 | Dual-model agreement (D2) | D2 | 30 |
| P2-2 | JSONL journal and replay on restart | D1 | 45 |
| P2-3 | `/debug/session/{id}` timeline for the video | D1 | 20 |
| P2-4 | Deterministic fallback parser for the commonest phrasings | D2 | 60+ (probably not worth it tonight) |

---

## 7. Implementation roadmap (clock times, BST)

| Time | Dev 1 (runtime) | Dev 2 (rules) | Milestone and completion criteria |
|---|---|---|---|
| 18:10–18:35 | Create the repo and skeleton; write `contracts.py` and the folder layout; push | Read RL §1 and §2 in full; draft the feature registry table from the PDF | **M0 (18:35):** `contracts.py` on `main`, both devs approve it |
| 18:35–19:00 | Deploy the skeleton (Dockerfile, host, HTTPS, uptime ping); send the A1–A5 questions to the organizers | `evaluator.py` plus its unit tests | **M1 (19:00):** public `/health` returns 200 |
| 19:00–20:00 | `validation.py`, `sequencer.py`, `session.py` (ledger), `pipeline.py`, with a **stub** evaluator that returns the default | `builtins.py`, `features.py` (registry), tests | **M2 (20:00):** the runtime passes every Night 0 status and the non-fact fields using a hand-written AST for Night 0; features pass their unit tests |
| 20:00–20:15 | **Integration 1:** merge `rules/` into `main`; run the Night 0 replay | Compiler v1 (LLM, regex outcome, schema check, cache) | **M3 (20:15):** Night 0 passes end to end with the LLM compiler |
| 20:15–21:00 | Holds, capacity, verdicts, freeze edge tests; fuzz harness; explanation | Number and string cross-check, paraphrase corpus, prefetch, parallel calls | **M4 (21:00): FEATURE FREEZE.** Only bug fixes after this |
| 21:00–21:30 | Production deploy; load test (30-request burst × 3 sessions against prod); check latency | Run the corpus against prod; fix the compiler prompt | **M5 (21:30):** prod passes Night 0 replay and burst, compile p95 under 6 s |
| 21:30–21:45 | Record the 3–4 minute video (§9) | Final README (architecture, how rules compile) | — |
| 21:45–21:55 | **Submit the form:** base URL, repo, video. Tag `v1.0`. | Check that the repo is public or shared | **M6:** form submitted **before 21:55**, not at 21:59 |
| 22:00 → 12 Dec 22:00 | Keep the service up; watch the logs and the uptime monitor; **no commits or redeploys** (the rules forbid them) | — | 48 h of uptime |

**Can run in parallel:** everything in the 19:00–20:00 slot. **Strict dependencies:** M0 before any module code; the evaluator before compiler v1 (it needs the AST to test against); the sequencer before the replay harness.

### Contingency plan
| If… | Then… |
|---|---|
| By 20:15 the LLM compiler fails Night 0 | Ship it anyway with retries. It is still far better than a 422. Dev 2 debugs the prompt while Dev 1 continues. |
| The LLM API is unavailable during evaluation | Cached texts still work. Uncached ones: retry for up to 6 s, then compile the remaining rules, and return 422 only if none compile. Pre-fund the API account and set a spend alert. |
| The host is down or slow | Keep a second host ready with the same image by 21:15. Switching after 22:00 is not possible because the base URL is locked, so pick a reliable host **early**. |
| A feature is unfinished at 21:00 | Return missing for it. Only rules that read it lose marks. |
| A2 or A1 turns out wrong | It is a one-line flag (`DECISION_POLICY`, `REASON_POLICY`). If the organizers answer before 21:30, flip it, run the tests, redeploy. |
| One developer is blocked | The other's module still runs: the stub evaluator (default only) or the hand-written AST lets each test alone. |

---

## 8. Two-developer responsibility matrix

| Area / file | Dev 1 — Claude | Dev 2 — Antigravity + Claude |
|---|---|---|
| `contracts.py` | **Owner (author)** | Reviewer; changes only by agreement |
| `app/main.py`, `app/validation.py`, `app/sequencer.py`, `app/session.py`, `app/pipeline.py`, `app/explain.py` | **Owner** | — |
| `rules/keywords.py`, `rules/features.py`, `rules/builtins.py`, `rules/evaluator.py` | — | **Owner** |
| `rules/compiler/` (prompt, LLM client, verifier, cache) | — | **Owner** |
| `tests/runtime/*`, `tools/replay.py`, `tools/fuzz.py` | **Owner** | — |
| `tests/rules/*`, `tests/rules/corpus/*.json` | — | **Owner** |
| Dockerfile, deploy, env, uptime monitor | **Owner** | — |
| README | Runtime sections | Rules sections |
| Organizer clarifications | **Owner** | — |
| Video | **Owner (records)** | Explains the compiler segment |
| Marks owned (approx.) | Concurrency 12, OOO 12, Ledger 10, Idempotency 9, Validation 7, Isolation 6 = **56** | Facts 18, Rule engine 14 = **32** |
| Shared | Taka 12 (needs both to be correct) | |

There is no database, so there are no migrations to own. Dev 1 owns all in-memory session state; Dev 2 only **reads** it through `RuleCtx`.

### Communication and integration procedure
- One call at M0, M2, M3, M4 and M5, 5 minutes each.
- Anything that touches `contracts.py` is a 1-line message plus agreement before pushing.
- Bugs found in the other person's module become a failing test pushed to `tests/…/xfail_*.py` with a message. Do not fix the other person's file.

### Branch and merge strategy
- `main` must always deploy. Work happens on `d1/runtime` and `d2/rules`. Rebase on `main` and merge with a fast-forward PR at each milestone.
- The two developers' directories do not overlap, so merges cannot conflict except in `contracts.py` (frozen) and `requirements.txt` (append only, sorted).
- Only Dev 1 deploys from `main`.

---

## 9. Hackathon demonstration strategy (the explanation video)

Scoring is automated. The video only breaks ties, so make it **3–4 minutes, honest and technical**.

1. **0:00–0:30, the problem:** exact rule enforcement under messy delivery; show the four twists from PS §3.
2. **0:30–1:15, the architecture:** the Mermaid diagram. Per-session actor, sequencer, pipeline, verified compiler.
3. **1:15–2:30, live proof:** run `tools/replay.py` against the **production URL** with Night 0, and the output shows 7/7 matching. Then run the fuzz harness (out of order, duplicates, a 30-request burst) and show "balance never negative, duplicates identical".
4. **2:30–3:15, the compiler:** show one RULES_UPDATE text, the AST, the verifier catching a perturbed number, and the cache hit.
5. **3:15–3:45, limits, said honestly:** "LLM translation can fail on unusual wording; we verify outcomes deterministically and cross-check numbers and strings. Decision aggregation across several matching rules was unspecified; we chose severity, and here is why."

Likely judge questions and answers:
- *Why an LLM?* The desk's wording is free; the conventions bound the meaning but not the phrasing. The LLM handles phrasing; code handles exactness.
- *Is it deterministic?* Compiled ASTs are cached per text, and evaluation is pure, so the same night always gives the same responses.
- *What happens on a restart?* State is lost for nights in progress (P2 journal if built). Single instance by design.

---

## 10. API and database contracts

### 10.1 HTTP
- `GET /health` → `200 {"status":"ok"}`
- `POST /decide` → `200` response body (below) | `400/409 {"error": CODE}` | `422 {"error":"COMPILATION_FAILED"}` (SESSION_START / RULES_UPDATE only)

Response body:
```json
{ "decision": "APPROVE|HOLD|DECLINE|ACK",
  "reason_codes": ["..."], "matched_rules": ["..."],
  "actions": [] | [{"type":"FREEZE","account_id":"A-…"}],
  "balance_after": 0,            // money events only
  "facts": {"key": value|null},  // events that reached the rule engine only
  "explanation": "..." }         // money events only
```
Non-money events get exactly `{"decision":"ACK","reason_codes":["NONE"],"matched_rules":[],"actions":[]}`.

### 10.2 Internal interface — `contracts.py` (frozen at 18:35)
```python
from dataclasses import dataclass, field
from typing import Any, Literal

Event = dict[str, Any]                 # validated raw JSON event
Decision = Literal["APPROVE", "HOLD", "DECLINE"]
MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
DECISION_POLICY = "severity"           # or "first_match"  (A1)
REASON_POLICY = "all_matched_dedup"     # or "deciding_only" (A2)

@dataclass
class CompiledRule:
    id: str; priority: int; enabled: bool
    when: dict                          # RL §1.1 condition JSON
    decision: Decision; reason: str; freeze: bool; stop: bool
    fact_keys: frozenset[str]           # every leaf fact the condition reads

@dataclass
class CompiledRuleset:
    version: str; default_decision: Decision; default_reason: str
    rules: list[CompiledRule]           # sorted by (priority, id); includes disabled

class CompilationError(Exception): ...

@dataclass
class RuleCtx:                          # built by Dev 1, read by Dev 2
    history: list[Event]                # processed, valid, non-duplicate, seq order, EXCLUDING current
    balance_before: int                 # available balance of account_id
    confirmed_fraud_payees: frozenset[str]

@dataclass
class EvalResult:
    decision: Decision
    reason_codes: list[str]
    matched_rules: list[str]
    freeze: bool                        # a matched DECLINE rule had freeze=true
    facts: dict[str, Any]
    trace: list[dict] = field(default_factory=list)   # for explanation

# Dev 2 implements:
async def compile_ruleset(raw: dict) -> CompiledRuleset: ...      # may raise CompilationError
def evaluate(rs: CompiledRuleset | None, ev: Event, ctx: RuleCtx) -> EvalResult: ...
# rs None (failed SESSION_START) → Dev 1 passes the raw default via a ruleset with no rules
```

### 10.3 Validation table (Dev 1)
- Envelope: `session_id` str, `seq` int ≥ 1 (not bool), `type` known, `ts` and `received_at` matching `^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+06:00$` and a real date.
- Per type, the required fields from PS §7.3. `memo` is optional and nullable. `amount` is an int (not bool) above 0. `rail ∈ {NPSB,BEFTN,RTGS,INTERNAL}`. `entry_mode ∈ {ONLINE,POS}`. `verdict ∈ {FRAUD,LEGIT}`. `success` is a bool. The customer block has all 7 fields with their enums. `counterparty.first_seen` key present, null or `YYYY-MM-DD`.
- Absent or null gives `MISSING_FIELD`; wrong type or value gives `INVALID_FIELD`. Unknown extra fields are ignored.
- `UNKNOWN_ACCOUNT`: a money event's `account_id`, or an INTERNAL transfer's counterparty, is not in `config.accounts`.

### 10.4 Session state (in memory, owned by Dev 1)
```
Session: config, ruleset (CompiledRuleset|None), raw_default,
         next_expected:int, buffer:{seq:(event,future,canon)}, given_up:set[int],
         responses:{seq:(status, body, canon)}, history:list[Event],
         balance:{acct:int}  (available), holds:{seq:(acct, amount, internal_to|None, open:bool)},
         frozen:set[str], hold_used:{(date,hour):int}, confirmed_fraud:set[str]
```

### 10.5 Compiler output schema (LLM, strict JSON)
```json
{"when": <condition per RL §1.1, fact names exactly as in the keyword table,
          or the literal phrase prefixed "undefined:" if no keyword fits>}
```
Decision, reason, freeze and stop come from regexes on the text and are not asked of the LLM. The prompt contains the whole of RL §1.3–1.7 and §2 verbatim, plus the two Night 0 examples as few-shot.

---

## 11. Repository and folder structure

```
night-watch/
├─ BLUEPRINT.md              # this file
├─ CLAUDE.md                 # §10 + §11 + coding conventions, for AI tools
├─ contracts.py              # FROZEN interface (D1 author)
├─ app/                      # Dev 1
│  ├─ main.py  validation.py  sequencer.py  session.py  pipeline.py  explain.py
├─ rules/                    # Dev 2
│  ├─ keywords.py  features.py  builtins.py  evaluator.py
│  └─ compiler/ prompt.md  llm.py  verify.py  cache.py  __init__.py
├─ tests/
│  ├─ runtime/   (Dev 1)     ├─ rules/  (Dev 2)  └─ rules/corpus/*.json
├─ tools/ replay.py  fuzz.py  (Dev 1)
├─ fixtures/Night_Watch_Night_0.json
├─ Dockerfile  requirements.txt  .env.example  .gitignore
```
Coding conventions: type hints throughout; `ruff` for formatting; no global mutable state outside `SessionRegistry`; every type check uses `type(x) is …`; timestamps are parsed once into an epoch int at validation time and stored as `_t` on the event.

---

## 12. Integration strategy
1. Contract first (M0). Each side builds against a stub of the other: Dev 1 uses `evaluate = default-only` plus a hand-written Night 0 AST; Dev 2 uses a fake `RuleCtx` with a hand-built history.
2. A contract test in `tests/test_contract.py` imports both sides and checks the signatures and return types. It runs at every merge.
3. The Night 0 replay is the integration gate at M3, M4 and M5.
4. If a conflict happens, the file owner resolves it; `contracts.py` conflicts are resolved together on a call.

## 13. Testing and QA checklist
- [ ] Night 0 replay: 7/7 status and body match (ignore `explanation`), locally and against **prod**
- [ ] Each error code × each event type that can trigger it
- [ ] An invalid event followed by a valid event with the same seq is processed normally
- [ ] Duplicate before processing (in flight), after processing, and after a rules change: identical body
- [ ] Payload mismatch gives 409; a late copy of a given-up seq gives 409 STALE_SEQ
- [ ] Dropped seq: the waiting requests are answered about 1.5 s later, well under 8 s
- [ ] 30 concurrent money-out requests on one account: no negative balance, and the order follows seq
- [ ] 3+ sessions interleaved: isolation holds (balances and histories)
- [ ] Hold capacity across an hour boundary; HOLD turned into APPROVE does not use capacity
- [ ] Verdict FRAUD/LEGIT on open, resolved, non-HOLD, future and unknown `ref_seq`
- [ ] INTERNAL transfer: approve credits the receiver now; hold credits it only on LEGIT
- [ ] Freeze: later money-out from the account is declined; money in is still credited
- [ ] Evaluator: `True` vs `1`, a string number vs an int, missing under `not`, empty lists and groups, `contains_any` with Bangla, NFC, and an empty-string element
- [ ] Every feature: window edges at exactly t−W and t, include-current, empty value 0 vs missing, key missing on the current event
- [ ] Compiler corpus ≥ 95 %; compile p95 under 6 s; cache hit on a repeated text
- [ ] Security: no key in the repo; `/debug` locked
- [ ] Deployment: cold restart, then health within 90 s; uptime monitor is green

## 14. Deployment plan
1. Dockerfile: `python:3.12-slim`, `uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1`.
2. Pick an always-on host by 18:45 and deploy the skeleton at once, so HTTPS and any sleep behaviour are found early. Free tiers that idle-sleep are acceptable only with a verified 5-minute external ping, and even then they are risky. Prefer a plan that never sleeps.
3. Environment: `ANTHROPIC_API_KEY`, `COMPILER_MODEL`, `LOG_LEVEL`, `DEBUG_SECRET`.
4. Verify after deploy: health, the Night 0 replay against the prod URL, a burst test, and the logs.
5. Freeze at 21:45. Tag `v1.0`. No changes after 22:00.

## 15. Risks, dependencies and contingency (summary)
| Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|
| A1/A2 aggregation guessed wrong | Medium | Rule engine and Taka on multi-match nights | Flags; ask the organizers; severity has the best textual support |
| LLM mistranslation | Medium | Facts, rules, Taka | Regex outcomes, cross-checks, corpus, dual-model (P2) |
| LLM latency or outage | Low–Med | A 422 or a timeout on a ruleset | Prefetch, parallel calls, 6 s budget, cache, partial compile |
| Host sleep or restart | Medium | Every later check fails | Always-on plan, monitor, P2 journal |
| `bool` vs `int` bugs | High if ignored | Rule engine | `type(x) is int` everywhere and dedicated tests |
| Running out of time | High | Everything | P0 first, freeze at 21:00, submit by 21:55 |
| Missing Participant Guidelines | — | Compliance | Get them before 19:00 |
