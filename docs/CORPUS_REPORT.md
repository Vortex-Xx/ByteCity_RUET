# Dev 2 — Compiler Corpus & Feature Audit Report

**Branch:** `d2/corpus` (rebased on `origin/main` @ `5ee9d52`, including the Groq compiler switch)
**Test suite status:** `304 passed, 2 xfailed` via `.venv/Scripts/python -m pytest -q` (plus 1 strict xfail in `tests/rules/xfail_verify_comma_numbers.py`)

---

## 1. Compiler Paraphrase Corpus (Task 1 — BLUEPRINT P1-2)

- **File:** `tests/rules/corpus/corpus.json`
- **Offline verification:** `tests/rules/test_corpus_offline.py`
- **Total cases:** **53** (15 original + 38 new hand-authored cases)
- **Offline results:**
  - `test_outcome_regex`: **53 / 53 passed** (100% deterministic regex extraction of `decision`, `reason`, `freeze`, `stop`)
  - `test_verifier_accepts_expected`: **50 passed, 2 strict xfailed** (the 2 comma-grouped Taka amount cases; see Bugs below)
  - `test_corpus_size_and_coverage`: **passed** (verifies ≥ 45 cases, ≥ 3 `undefined:<phrase>` cases, `event.*`, all 8 `BUILTIN_KEYS`, and all 49 `FEATURES`)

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
- **Keyword table families:**
  - `event.*`: 23 distinct event paths (`event.type`, `event.amount`, `event.account_id`, `event.customer.*`, `event.geo`, `event.device_id`, `event.rail`, `event.memo`, `event.counterparty.*`, `event.agent_id`, `event.merchant.*`, `event.entry_mode`, `event.biller_category`)
  - `account.*`: `account.balance`
  - `txn.*`: `txn.hour`, `txn.geo_is_home`, `txn.amount_pct_of_monthly_avg`
  - `counterparty.*`: `counterparty.is_new`, `counterparty.first_seen_days`, `counterparty.confirmed_fraud`, `counterparty.mins_since_beneficiary_add`
  - `f.*`: **all 49/49** expanded feature keys, including all `{N}` window variants (`failed_logins_{20,30,45,60}m`, `out_count_{10,15,20,25,30}m`, `out_sum_{15,30,60,90}m`) and all `include_current` variants
- **Undefined phrases (RL §1.6 item 5):**
  - 3 new cases using `"undefined:<phrase>"` (`undefined:credit score`, `undefined:payee reputation rating`, `undefined:device trust score`, `undefined:anomaly index`) in addition to the existing undefined-window (`f.failed_logins_15m`) and `when_any_undefined` cases.

---

## 2. RL §2 Feature & Built-in Audit (Task 2)

- **File:** `tests/rules/test_features_audit.py`
- **Audit tests:** **58 / 58 passed** (0 mismatches against RL §2)
- **Scope audited:**
  - Registry completeness: exact match of all 8 `BUILTIN_KEYS`, all 49 `FEATURES`, all 36 `EVENT_FIELDS`, plus verification that undefined windows (`f.failed_logins_15m`, `f.out_count_5m`, `f.out_sum_10m`, etc.) return `None`.
  - Every built-in fact (8 tests): money-out / transfer gating, floor division (`max(1, avg_monthly_out)`), strict `bool != int`, Dhaka (`+06:00`) clock hour (`00:00`–`23:59`) and calendar day midnight crossover (`23:59:59+06:00` vs `00:00:00+06:00`), and exact floor minutes since `BENEFICIARY_ADD`.
  - Every feature key (49 tests):
    - Window boundaries: `t - W - 1s` (excluded), `t - W` (included), `t` (included), `t + 1s` (excluded)
    - `include_current`: verified both `True` (including non-qualifying current event type) and `False`
    - Empty history result: `0` for `count`/`distinct`/`sum`, `None` for `max`/`latest`/`mins_since`
    - Event types: every qualifying type + non-qualifying distractors
    - Filters: `<= 100` (`f.small_card_10m`), `>= 10000` (`f.dev_big_60m`), `success is False`/`True` (strict bool), `first_seen is None` (`f.out_new_sum_90m`), skipping missing amounts (`f.cust_amt_60m`)
    - Missing key on current event → `None`
    - Strict type distinctness (`1`, `"1"`, `True` counted as 3 distinct values)
    - Dhaka midnight crossover on `mins_since` features

---

## 3. Bugs Reported (xfail)

| File | Module | Expected | Actual |
|---|---|---|---|
| `tests/rules/xfail_verify_comma_numbers.py` | `rules/compiler/verify.py` (`_NUM`) | `verify()` accepts comma-grouped Taka amounts such as `"50,000 Taka"` matching AST integer `50000` (and `"100,000 Taka"` → `100000`). | `_NUM = re.compile(r"(?<![\w.])-?\d+")` splits `"50,000"` into `[50, 0]`, reporting `the number 50 in the text is not used in the condition`, `the number 0 in the text is not used in the condition`, and `the value 50000 does not appear in the text`. |

*Note:* Per split ownership, `rules/compiler/verify.py` was not edited. Both comma-amount cases remain intact in `corpus.json` and are marked `@pytest.mark.xfail(strict=True)` in `test_corpus_offline.py` until Claude updates `_NUM` in `rules/compiler/verify.py`.

---

## 4. Live Compiler Accuracy Run (Task 3 — Groq)

- **Status:** Pending `GROQ_API_KEY` (not set in environment yet).
- **Command ready to run once key is set in shell:**
  ```powershell
  $env:GROQ_API_KEY = "<key>"
  .\.venv\Scripts\python -m tests.rules.run_corpus_live
  ```
- **Targets:** ≥ 95% exact AST match, p95 latency < 5 s.
