# DEVELOPER_2_HANDOFF.md — Rules (Dev 2)

Status: P0-7, P0-8, P0-9, P0-10, P1-1, P1-3 and P2-1 are built and unit-tested offline. The full suite has 162 tests (runtime + rules), all passing, and is merged with Dev 1's runtime.
**Not yet verified:** the live LLM compiler against the real API. Run `tests/rules/run_corpus_live.py` with a key (see below).

## Modules implemented
| Module | What it does |
|---|---|
| `rules/keywords.py` | The keyword table as data: event types, built-in keys, and the **feature registry** (49 keys; the `{N}` rows are expanded). Strict-type helpers: `is_int` (bool is never a number), `same_value`, `type_tag`, `get_path`, `event_time`. |
| `rules/features.py` | `compute_feature(name, ev, history)`: one generic function for every feature kind (count, distinct, sum, max, latest, mins_since). Windows include both ends `[t-W, t]`; the current event is counted only for the `include_current` rows; a missing key on the current event makes the feature missing. |
| `rules/builtins.py` | `compute_builtin(name, ev, ctx)`: `account.balance`, `txn.hour` (Dhaka clock), `txn.geo_is_home`, `txn.amount_pct_of_monthly_avg`, and `counterparty.is_new`, `.first_seen_days` (Dhaka calendar), `.confirmed_fraud`, `.mins_since_beneficiary_add`. |
| `rules/evaluator.py` | `evaluate(rs, ev, ctx) -> EvalResult`. Strict operators per RL §1.4. Rules are sorted by `(priority, id)`, disabled rules are skipped, and stop is honoured. `facts` holds the built-ins and features read by **all enabled** rules, in the order they first appear, with no `event.*` keys and no unknown keys. Decision and reason aggregation follow `contracts.DECISION_POLICY` and `REASON_POLICY`. |
| `rules/compiler/` | `compile_ruleset(raw)` (async) and `prefetch(raw)`. Each enabled rule text goes to the LLM (Groq since 10 Dec, see below) for the condition; decision, reason, freeze and stop come from **regexes** on the text. The deterministic verifier (`verify.py`) then checks shape, keywords, operator and value types, that every number in the text is used, and that every quoted string is used exactly. A failed check is retried with the problems fed back (up to 3 attempts). All rules compile in parallel within `COMPILE_BUDGET_S`. Results are cached by text hash, in memory and optionally on disk. |

## Files created
`rules/__init__.py`, `rules/keywords.py`, `rules/features.py`, `rules/builtins.py`, `rules/evaluator.py`,
`rules/compiler/{__init__,llm,verify,outcome,cache}.py`, `rules/compiler/prompt.md`, `rules/compiler/rule_language.txt` (RL §1.3–§2, extracted from the PDF),
`tests/rules/{test_evaluator,test_features,test_compiler_night0,test_compiler_budget,test_compiler_agreement,test_corpus_offline}.py`, `tests/rules/run_corpus_live.py`, `tests/rules/corpus/corpus.json` (15 hand-checked cases).

## Files modified / shared
- `contracts.py` and `app/` are Dev 1's and were not changed by Dev 2. The shared `requirements.txt` has `groq` (the `anthropic` line was removed with the Groq switch).
- Ownership with Antigravity: Claude edits `rules/**` and the compiler, evaluator and feature tests. Antigravity edits `tests/rules/corpus/**`, `test_corpus_offline.py`, `test_features_audit.py` and `xfail_*.py`. See `docs/prompts/`.

## API exposed (to Dev 1)
```python
from rules import compile_ruleset, evaluate, prefetch
rs = await compile_ruleset(raw_ruleset)   # CompiledRuleset; raises CompilationError only if EVERY enabled rule failed
res = evaluate(rs, event, RuleCtx(history, balance_before, confirmed_fraud_payees))
prefetch(raw_ruleset)                     # optional: the runtime already compiles on arrival (app/sequencer.py)
```

## Required actions from Developer 1
1. **Set `GROQ_API_KEY` in production.** Without it every uncached ruleset fails to compile, and SESSION_START / RULES_UPDATE get a 422.
   **Leave `COMPILER_MODEL` / `COMPILER_MODELS` unset** (DEPLOY.md says to add `COMPILER_MODEL`). Setting one model turns off rotation when a model is rate-limited.
2. Keep `app.sequencer.COMPILE_DEADLINE_S` (6.5) above `COMPILE_BUDGET_S` (now 5.8). If the runtime times out first, it throws away a partly compiled ruleset. `tests/rules/test_compiler_budget.py` checks this.
3. Already done by the runtime: compiling on arrival, `RuleCtx.history` without the current event, `_t` on events, a single worker, and checking that the final decision is DECLINE before applying a freeze.

## Database interactions
None. The rules package only reads `RuleCtx`. The optional disk cache is a JSON file at `COMPILER_CACHE_PATH`.

## Environment variables
| Var | Default | Meaning |
|---|---|---|
| `GROQ_API_KEY` | — | Required for compiling uncached texts |
| `COMPILER_MODELS` | `openai/gpt-oss-120b,openai/gpt-oss-20b,qwen/qwen3.8-27b` | Tried in order; a model that answers 429 cools down and the next is used. `COMPILER_MODEL` (one model) still works. |
| `COMPILER_PROMPT` | `compact` | `compact` = keyword table generated from `keywords.py`, only the relevant features on a first attempt (~2-3.5K tokens); `full` = whole Rule Language text (~9K tokens) |
| `COMPILER_BATCH_MAX` | `8` | Most rule texts per call; `1` turns batching off |
| `COMPILER_TPM_LIMIT` | `7000` | Prompt plus `max_tokens` is kept under this |
| `COMPILER_MAX_WAIT_S` | `4` | Longest wait for a rate-limited model inside one call |
| `COMPILE_BUDGET_S` | `5.8` | Wall-clock budget per ruleset. It must stay below the runtime's 6.5 s compile deadline |
| `COMPILER_MAX_ATTEMPTS` | `3` | LLM attempts per rule text |
| `COMPILER_CALL_TIMEOUT_S` | `5.5` | Timeout per API call |
| `COMPILER_MODEL_B` | unset | When set, enables dual-model agreement: both models compile each text in parallel |
| `COMPILER_MODEL_TIEBREAK` | the primary model | Model for the tie-break call when A and B disagree |
| `COMPILER_CACHE_PATH` | unset | For example `/data/compiled.json`, so a restart keeps compiled rules |

## Setup and execution
```bash
pip install -r requirements-dev.txt
python -m pytest -q                                       # everything, offline, about 4 s
GROQ_API_KEY=... python -m tests.rules.run_corpus_live  # live LLM accuracy and latency
```

## Tests performed and results (offline)
- 27 leaf-operator cases: `True` vs `1`, the string `"7000"` vs `7000`, missing under `neq`/`not_in`, empty lists, NFC and Bangla `contains_any`, numbers above 32 bits.
- Groups: an empty `all` is true and an empty `any` is false; `not` over a missing fact is true; unknown keys are missing.
- Ordering (ties broken by id), stop, severity aggregation, reason de-duplication, freeze, default, disabled rules, fact filtering.
- Features: inclusive window edges, current event included vs excluded, key scoping, missing key, distinct, max, sum, latest, mins_since, and the 100 and 10000 filters.
- Built-ins: Dhaka hour after midnight, Dhaka calendar days, `avg_monthly_out = 0`, confirmed fraud, beneficiary-add minutes.
- **Night 0 seq 6 end to end** with a scripted LLM: decision, reasons, matched rules and `facts` (values **and** key order) match the reference exactly.
- Compiler: the verifier catches a perturbed amount (50000→5000) and a wrong window (10→15); retry with feedback, then a cache hit; partial failure gives a rule that never matches; total failure raises `CompilationError`.
- Corpus (15 texts): the regex outcome matches all 15; the verifier accepts all the expected ASTs.

- Budget: a slow rule misses the budget and never matches, while the rest of the ruleset still compiles. The late result is cached, so the next ruleset gets a hit. The compiler budget sits at least 0.5 s below the runtime deadline.
- Agreement: the two models agree; they disagree and the tie-break sides with B, or with A; only B verifies; neither verifies (the best unverified answer is kept); agreement results are cached separately from single-model results.

**Result: 162 passed (full suite, after merging `main`).**

## ⚠ Groq DAILY token limit (found 10 Dec 19:45) — biggest production risk
- Each model on the free tier allows **200,000 tokens per day** (TPD) per organization, besides 8K per minute. By 19:45 today's testing had used 195,273 of `openai/gpt-oss-120b`'s 200K.
- One ruleset compile costs about 3–5K tokens. That is roughly 40–60 new rulesets per model per day, across 3 models, shared with every test anyone runs on the same key. The 48-hour evaluation could exhaust it, and every uncached ruleset after that gets a 422.
- **Do:** (1) use a **separate Groq account and key for production**, one nobody tests with (limits are per organization); (2) set `COMPILER_CACHE_PATH` on a persistent disk so a restart never recompiles texts it has seen; (3) stop running live tests on the production key; (4) if anyone can, upgrade that org to Groq's Dev tier.
- Repeated texts are free (cache by text, shared across sessions).

## Live accuracy (53-case corpus, 19:45, Dev 1 batching)
- 21/53 exact; 24 got no reply because of the daily limit above. Of the 29 that replied, 3 differ only in the `undefined:` phrase, which behaves the same (unknown keys are always missing and never reported). 5 were real errors: percent-of-average, "the memo", MFS cash-out vs all outgoing, a dropped always-true condition. All 5 now have prompt hints (`prompt.md` rule 11). On a live re-run, 2 were fixed outright, 1 became equivalent, and the last 2 (`event.amount_pct_of_monthly_avg`) are now repaired in code (`_REPAIR`).

## Test dashboard (for the team, not graded)
`python dashboard/server.py`, then open http://127.0.0.1:8800. It checks production by default; pass `--url http://127.0.0.1:8000` to check a local server. One click runs, against the live API, the official Night 0 (4 before 3), a custom English rule with a story you set (failed logins, SIM swap, amount, new payee), a 3×30 rush, and 13 bad, duplicate or late requests. Every result is explained in plain language. It only calls `/health` and `/decide`. A new rule text in the custom check uses Groq quota.

## Later fixes (Dev 2, 10 Dec ~19:30)
- (~19:55, from Antigravity's live report) `eq`/`neq` with `null` is rejected (use `is_missing`). Unknown `f.*` names and `undefined:` names get one **"confirm once"** retry (`verify.SOFT`): the feedback lists the table features with the same window, or the built-ins. A second identical answer is accepted, because RL 1.6 item 5 allows unknown names. `verify(text, when)` still returns only hard problems; the compiler calls `verify(..., soft=True)`. An `undefined:` name can no longer cover a number in the text.
- Bug reports named `xfail_*.py` are **not collected** by a plain `pytest` run (only `test_*.py` is). Name them `test_xfail_*.py`.
- `verify.py`: "50,000 Taka" is now read as one number, 50000. Before, it was read as 50 and 0, so a correct AST was rejected and compiled again (extra quota). This was Antigravity's `xfail_verify_comma_numbers.py`; **that xfail marker must be removed when `d2/corpus` merges**, or the strict xfail fails. Regression test: `tests/rules/test_verify_numbers.py`.
- The compiler unwraps one-item groups (`{"all": [x]}` becomes `x`). The truth value and facts are the same, and corpus matches are exact.
- When every model is rate-limited (`llm.RateLimited`), the compiler stops retrying that text instead of making two more calls that only use up quota.
- Live check (my run, before Dev 1's batching): batches of 6 texts answered in 2–3 s each, and every batch replied. The one mismatch was the one-item group, fixed above. Our key has no access to `llama-3.3-70b-versatile` (404).

## Known limitations / outstanding
- Live LLM accuracy and latency were measured on 10 Dec with Groq (see the Groq section below). Agreement mode has not been measured live.
- A1/A2 (aggregation across several matching rules) are still guesses behind the contract flags. Waiting on the organizers.
- If the regex finds no single decision, reason or stop, the LLM's value is used. If the LLM also gives nothing usable, the rule fails and never matches.
- Dual-model agreement is off by default. Turning it on roughly doubles API calls per new text (watch the Groq free-tier limits) and can add one serial tie-break call. Check its latency with the live corpus before enabling it in production.

## Groq switch (made by Dev 1 on the coordinator's request, 10 Dec)
The team chose Groq's free tier over the paid Claude API. Dev 1 made these changes with approval. `__init__.py` is unchanged by Dev 1.
- **Limits measured with the team key on 10 Dec:** each model allows 8K tokens/min (qwen 7K input tokens/min) and 1,000 requests/day. Groq counts `max_tokens` against the per-minute limit. The text models available are `openai/gpt-oss-120b`, `openai/gpt-oss-20b` and `qwen/qwen3.8-27b`; the llama models are not available to this key.
- `rules/compiler/llm.py`:
  - Uses `AsyncGroq` (JSON mode, temperature 0; `reasoning_effort` low or none so no reasoning appears in the reply).
  - **Batching:** first attempts arriving within 20 ms share one call, up to `COMPILER_BATCH_MAX`=8 texts, so the system prompt is paid once per ruleset rather than once per rule. If a text is missing from the batch reply, it gets a call of its own. Retries with feedback go one by one.
  - **Model rotation:** calls go round-robin over the models. A model that answers 429 cools down for its `retry-after`. A model that is unknown is skipped for 10 minutes.
  - `max_tokens` is capped so that prompt plus output stays within 7K tokens per minute.
  - `ask(..., model=...)` (Dev 2's agreement mode) pins one model: no rotation, and batches are grouped per pinned model.
- `rules/compiler/compact_table.py` (new): the keyword table is generated from `keywords.FEATURES`, so it always matches the evaluator. The first attempt offers only the features whose event types the text mentions (6.6K–12.4K characters instead of 34K). A retry offers the full table. `COMPILER_PROMPT=full` restores `rule_language.txt`.
- `tests/rules/test_llm_groq.py` (new): runs through the real `groq` SDK with a fake transport.
- `tests/rules/test_compiler_agreement.py::test_groq_ask_pins_model_without_rotation`: only its setup changed (`_call` now takes `max_tokens`, `_SYSTEM` is gone, and the round-robin start is reset). The assertions are unchanged.
- **Live results on 10 Dec:**
  - The corpus run, with all 15 texts in parallel, got 14/15 exact in 3.1 s using 2 calls. Before batching, the same run got 4/15 because every model was rate-limited.
  - Night 0 replayed in-process with real Groq matched 7/7, and each ruleset compiled in about 1.2 s.
- **Corpus bug for Dev 2:** the case "failed to log in 1 or more times in the 15 minutes" expects `f.failed_logins_15m`. The Rule Language says N is 20, 30, 45 or 60 only, and your `test_features.py` agrees. Groq answered `undefined:failed_logins_15m`, which is correct by the spec and behaves the same (missing, never matches). Please change that case to `when_any_undefined`.

- **10 Dec 20:40, Dev 1:** `llm.py` caps qwen's `max_tokens` at `QWEN_MAX_OUT` (900). The free tier also limits qwen to **1,000 output tokens/min** and refused every 8-rule batch ("Request too large ... OTPM"), so qwen had never done any batch work. Test: `test_qwen_output_reservation_stays_under_its_1000_per_minute_limit`. The runtime now repairs partly failed rulesets in the background (see the Dev 1 handoff, section 16).
- **Live accuracy, 10 Dec, one text at a time: 46/53.** Four of the misses change decisions: "except when the location is home" -> `geo_is_home eq false` (should be `not(eq true)`; differs when geo is missing); "it is not the case that ... is one of" -> `not_in` (should be `not(in)`); `event.merchant.category` used where `event.merchant.id` was expected; and an invented `event.amount_pct_of_monthly_out` instead of `txn.amount_pct_of_monthly_avg`. Suggestion: in the verifier, if the text says "except when" / "it is not the case that" and the AST has no `not`, retry with feedback.
