# Dev 2 — Compiler Corpus, Feature & Evaluator Audit Report

**Branch:** `d2/corpus` (rebased on `origin/main` @ `e18b73f`)

---

## 1. Compiler Paraphrase Corpus (53 cases — BLUEPRINT P1-2)

- **File:** `tests/rules/corpus/corpus.json`
- **Offline verification:** `tests/rules/test_corpus_offline.py`
- **Total cases:** **53** (15 original + 38 new hand-authored cases)
- **Offline results:**
  - `test_outcome_regex`: **53 / 53 passed**
  - `test_verifier_accepts_expected`: **52 / 52 passed** (Claude's `6a582dd` fixed comma-grouped Taka amounts `"50,000"` and `"100,000"`; `xfail_verify_comma_numbers.py` removed)
  - `test_corpus_size_and_coverage`: **passed** (≥ 45 cases, ≥ 3 `undefined:<phrase>` cases, `event.*`, all 8 `BUILTIN_KEYS`, and all 49 `FEATURES`)

### Coverage Summary
- **Conventions (each covered ≥ 2× with distinct wording):**
  - Numeric boundaries: `gte` ("N or more", "at least N"), `gt` ("more than N"), `lte` ("N or less", "no more than N", "N minutes ago or less"), `lt` ("less than N")
  - New payee: "never paid before", "payee is new"
  - Grouping: `all` ("both … and …", "all of these", "three things"), `any` ("either … or …", "any one of these"), empty `all: []`
  - Negation: `not` ("it is not the case that …", "unless", "except when")
  - Missingness: `is_missing` ("is missing or null", "has no memo")
  - Lists: `in` ("is one of these", empty list), `not_in` ("is none of these", single-element & empty list)
  - Substring search: `contains_any` over `event.memo` and `f.last_out_memo` with Bangla and English quoted strings (`"লাভ"`, `"লটারি"`, `"জরুরি"`, `"বিকাশ"`, `"invest"`, `"bonus"`, `"urgent"`, `"prize"`, `"OTP"`, `"refund"`)
  - Comma-formatted Taka amounts: `"50,000 Taka"` → `50000`, `"100,000 Taka"` → `100000`
  - Strict JSON types: `true` vs `1`, `"7000"` vs `7000`, >32-bit integer `5000000000`
  - Outcomes: all 3 decisions (`APPROVE`, `HOLD`, `DECLINE`), all 6 reason codes, `freeze: true/false`, `stop: true/false`
- **Keyword table families:** `event.*` (23 paths), all **8/8** built-ins, all **49/49** expanded `f.*` features including all `{N}` window variants, and **3** new `"undefined:<phrase>"` cases.

---

## 2. RL §2 Feature & Built-in Audit

- **File:** `tests/rules/test_features_audit.py`
- **Results:** **58 / 58 passed** (0 mismatches against RL §2)
- Audited every built-in (8) and expanded feature key (49) for window boundaries (`t-W-1s`, `t-W`, `t`, `t+1s`), `include_current`, empty results (`0` vs `None`), qualifying/non-qualifying event types, amount/bool/missing filters, missing keys on current event, strict-type distinctness, and Dhaka (`+06:00`) clock/calendar boundaries.

---

## 3. RL §1.4 Evaluator Audit

- **File:** `tests/rules/test_evaluator_audit.py`
- **Results:** **141 / 141 passed** (0 mismatches against RL §1.2–§1.5)
- Audited every operator × accepted & wrong value types (`eq`, `neq`, `gt`, `gte`, `lt`, `lte`, `in`, `not_in`, `contains_any`, `is_missing`, unknown op), strict JSON typing (`True` vs `1`, `False` vs `0`, `"7000"` vs `7000`), missing fact under every operator + `is_missing` on absent/null/present/internal/array-index paths, `contains_any` case-insensitivity and Bangla/Latin Unicode NFC (`U+09DC` & `U+09CB`), empty `all`/`any`, `not` over missing facts, deep nesting & depth guard, >32-bit integers, `facts` key order & content (union over all enabled rules including post-stop & unmatched, excluding `event.*`, disabled, and unknown keys), priority ties broken by codepoint `id`, `stop`, `DECISION_POLICY`, `REASON_POLICY`, and `freeze` gating.

---

## 4. Bugs Reported (xfail)

| File | Module | Expected | Actual |
|---|---|---|---|
| `tests/rules/xfail_verify_eq_null.py` | `rules/compiler/verify.py` (`check_leaf`) | `check_leaf` rejects `op in ("eq", "neq")` when `value is None` (missing/null checks must use `op: "is_missing"` per RL §1.4). | Line 80 checks `type(val) in (list, dict)` and omits `val is None`, letting LLM output like `{"fact": "...", "op": "eq", "value": null}` pass verification without retry. |

*Resolved:* `tests/rules/xfail_verify_comma_numbers.py` was fixed by Claude in `6a582dd` (`tests/rules/test_verify_numbers.py`) and removed.

---

## 5. Live Groq Run Results (captured pre-batching on `5ee9d52`)

Run paced across `COMPILER_MODELS=openai/gpt-oss-120b,qwen/qwen3.8-27b,openai/gpt-oss-20b` (note: `llama-3.3-70b-versatile` returned `404 model_not_found` on this Groq account; all 3 working models have 8,000 TPM / 1,000 RPD free-tier limits).

- **Exact match:** **42 / 53 (79.2%)** (44 / 52 = **84.6%** semantic match excluding 1 rate-limit 429 and 2 `undefined:` phrasing variants)
- **Latency (non-429 calls, n=37):** **p50 = 0.88 s**, **p95 = 2.75 s**, max = 3.47 s
- **Latency (all 53 incl. 429 cooldown waits):** p50 = 1.00 s, p95 = 17.82 s, max = 20.48 s

### Failures for Claude's prompt / verifier tuning
1. **Hallucinated `f.*` names passing `_FEATURE_PATTERN` (4 cases — all marked `verified: true`):**
   - `#31`: got `f.card_max_45m`, expected `f.cash_max_45m`
   - `#37`: got `f.failed_logins_25m`, expected `f.failed_25m`
   - `#39`: got `f.out_count_60m`, expected `f.out_cnt_60m`
   - `#42`: got `f.senders_60m` & `f.cp_senders_60m`, expected `f.payers_60m` & `f.senders_to_cp_60m`
2. **Real built-ins/fields downgraded to `undefined:` (3 cases):**
   - `#07`: got `undefined:amount is at least 200 percent... eq true`, expected `txn.amount_pct_of_monthly_avg gte 200` (note: `undefined:` fact string inadvertently covered number `200` in `verify.py`)
   - `#18`: got `undefined:beneficiary_added_15m lte 15`, expected `counterparty.mins_since_beneficiary_add lte 15`
   - `#52`: got `undefined:first_seen eq null` (accepted by `verify.py` — see `xfail_verify_eq_null.py`), expected `event.counterparty.first_seen is_missing null`
3. **Empty `not_in: []` leaf optimized away (1 case):**
   - `#46`: dropped `{"fact": "event.merchant.id", "op": "not_in", "value": []}` inside `all`
4. **Harmless `undefined:` phrasing diffs (2 cases, semantically equivalent):**
   - `#48`: `undefined:credit_score` vs `undefined:credit score`
   - `#49`: `undefined:payee's reputation rating` vs `undefined:payee reputation rating`
5. **Free-tier 429 cooldown (1 case):**
   - `#50`: `null` (all 3 models cooling down simultaneously)
