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
2. Keep `app.sequencer.COMPILE_DEADLINE_S` (6.5) above `COMPILE_BUDGET_S` (now 5.8). If the runtime times out first, it throws away a partly compiled ruleset. `tests/rules/test_compiler_budget.py` checks this.
3. Already done by the runtime: compiling on arrival, `RuleCtx.history` without the current event, `_t` on events, a single worker, and checking that the final decision is DECLINE before applying a freeze.

## Database interactions
None. The rules package only reads `RuleCtx`. The optional disk cache is a JSON file at `COMPILER_CACHE_PATH`.

## Environment variables
| Var | Default | Meaning |
|---|---|---|
| `GROQ_API_KEY` | — | Required for compiling uncached texts |
| `COMPILER_MODELS` | `openai/gpt-oss-120b,llama-3.3-70b-versatile,openai/gpt-oss-20b` | Tried in order; a model that answers 429 cools down and the next is used. `COMPILER_MODEL` (one model) still works. |
| `COMPILER_PROMPT` | `compact` | `compact` = keyword table generated from `keywords.py` (~4K tokens); `full` = whole Rule Language text (~9K tokens) |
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

## Known limitations / outstanding
- Live LLM accuracy and latency are **not yet measured**. This is the first thing to run once a key is available.
- A1/A2 (aggregation across several matching rules) are still guesses behind the contract flags. Waiting on the organizers.
- If the regex finds no single decision, reason or stop, the LLM's value is used. If the LLM also gives nothing usable, the rule fails and never matches.
- Dual-model agreement is off by default. Turning it on roughly doubles API calls per new text (watch the Groq free-tier limits) and can add one serial tie-break call. Check its latency with the live corpus before enabling it in production.

## Groq switch (made by Dev 1 on the coordinator's request, 10 Dec)
The team chose Groq's free tier over the paid Claude API. Changed by Dev 1, with approval:
- `rules/compiler/llm.py`: `AsyncGroq` chat completions (`temperature=0`, JSON mode; `reasoning_effort="low"` and no reasoning in the reply for gpt-oss models; plain retry if a model rejects those options). Model rotation on 429 using `retry-after`, and models that answer 400/404 about the model are skipped for 10 minutes. `ask()` keeps the same signature (Dev 2 later added an optional `model=` argument that pins one model, used by dual-model agreement).
- `rules/compiler/compact_table.py` (new): the keyword table generated from `keywords.FEATURES` plus the built-ins and event fields. It is the default prompt body, at ~14K characters instead of ~34K.
- `tests/rules/test_llm_groq.py` (new): runs through the real `groq` SDK with a fake HTTP transport, checking the request shape, rotation on 429, every model rate-limited, an unknown model, rejected options, and that the compact table covers every keyword.
- **Not verified live:** accuracy and latency with Groq models. Run `GROQ_API_KEY=... python -m tests.rules.run_corpus_live` first, and compare `COMPILER_PROMPT=compact` with `full`.
