# CLAUDE.md — shared context for both developers' AI tools

Project: NIGHT WATCH (BYTE CITY AI Hackathon, RUET CSE Fest 2K27, Mission 01).
Full plan: `BLUEPRINT.md`. Spec PDFs are in the organizers' ZIP (not in the repo); Night 0 is in `fixtures/`.

## Ownership (do not edit the other developer's files)
- Dev 1 (runtime): `contracts.py` (author), `app/*`, `tests/runtime/*`, `tools/*`, Dockerfile, deploy.
- Dev 2 (rules): `rules/*` (keywords, features, builtins, evaluator, compiler/), `tests/rules/*`.
- `contracts.py` is FROZEN: change only by agreement of both. `requirements.txt` is append-only, sorted.
- A bug in the other dev's module -> push a failing test `tests/<area>/xfail_*.py` and message them.

## How the runtime calls the rules (Dev 2 must provide exactly these)
- `rules/compiler/__init__.py`: `async def compile_ruleset(raw: dict) -> CompiledRuleset` (raise `CompilationError` on failure).
- `rules/evaluator.py`: `def evaluate(rs: CompiledRuleset | None, ev: Event, ctx: RuleCtx) -> EvalResult`.
- The runtime imports them only in `app/rules_adapter.py`; if missing it runs a default-only stub and logs a warning.
- Events passed to `evaluate` (and in `ctx.history`) carry `"_t"`: epoch seconds of `ts`, parsed once at validation.
- `ctx.history` = every processed event of the night in seq order, excluding the current one (all types).
- `EvalResult.facts` is echoed verbatim as the response's `facts` (values must be JSON: int/bool/str/None).
- The runtime enforces the compile deadline (6.5 s from arrival) and starts compiling on arrival.
- Identical rulesets are compiled once per process and the result is shared between sessions: `evaluate` must never mutate a `CompiledRuleset`.
- LLM provider: **Groq** (team decision 10 Dec, replaces the Claude API in BLUEPRINT 4.2/5/10.5). Key in `GROQ_API_KEY`, model in `COMPILER_MODEL`. The free tier is rate-limited (requests and tokens per minute and per day), so keep prompts small and cache.

## Run
```
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt
.venv/Scripts/python -m pytest -q
.venv/Scripts/python tools/replay.py fixtures/Night_Watch_Night_0.json [--url https://...]
.venv/Scripts/python tools/fuzz.py --nights 200
uvicorn app.main:app --port 8000 --workers 1
```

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

