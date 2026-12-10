# Prompt — Developer 2, Google Antigravity (Neon)

You are the implementation agent for **Developer 2 (rules)** on Night Watch (BYTE CITY AI Hackathon, RUET CSE Fest 2K27). You work with Claude, which is the Dev 2 senior engineer. You and Claude must **never edit the same files**.

## Setup
1. Clone `https://github.com/Vortex-Xx/ByteCity_RUET.git`. Check out `origin/main` if the `d2/rules` PR has been merged; otherwise check out `origin/d2/rules`. Create the branch `d2/corpus` from it.
2. `python -m venv .venv`, then `.venv/Scripts/pip install -r requirements-dev.txt`, then `.venv/Scripts/python -m pytest -q`. Everything must pass before you start.
3. Read `BLUEPRINT.md` (§1.3, §2.4, §6 P1-2, §10, §13), `CLAUDE.md` and `DEVELOPER_2_HANDOFF.md`. You also need the two spec PDFs from the organizers' ZIP: `Night_Watch_Rule_Language.pdf`, especially §1.3–§1.7 (conventions) and §2 (keyword table), and `Night_Watch_Problem_Statement.pdf`. `rules/compiler/rule_language.txt` contains the text extracted from RL §1.3–§2.

## Files you own (create or edit only these)
- `tests/rules/corpus/corpus.json`
- `tests/rules/test_corpus_offline.py`
- `tests/rules/test_features_audit.py` (new)
- `tests/rules/xfail_*.py` (new; bug reports)
- `docs/CORPUS_REPORT.md` (new)

**Do not edit** `rules/**` (Claude owns them), `app/**`, `contracts.py`, `tools/**`, `tests/runtime/**` or the deploy files (Dev 1 owns those). If you find a bug in `rules/`, write a minimal failing test in `tests/rules/xfail_<topic>.py` marked `@pytest.mark.xfail(strict=True, reason="...")`, commit it, and report it. Do not fix it yourself.

## Task 1 — Paraphrase corpus to 45+ cases (BLUEPRINT P1-2)
Extend `tests/rules/corpus/corpus.json`. It currently has 15 cases, each shaped `{"text", "when", "decision", "reason", "freeze", "stop"}`. Copy the shape of the existing entries exactly.
- Write rule texts the way the risk desk speaks (RL §1.7). Cover **every convention** at least twice with different wording: "N or more" / "at least" / "more than" (gte vs gt); "N minutes ago or less"; "never paid before"; "either … or"; "both … and"; "unless" / "except when" (`not`); "is missing" / "has no …"; lists (`in` / `not_in`); `contains_any` over the memo, with Bangla and English words and quoted strings; amounts in Taka with commas (e.g. "50,000 Taka" → 50000); time windows; every decision (APPROVE, HOLD, DECLINE), with and without freeze and "don't check any further rules".
- Use **every family of keys** in the keyword table at least once: `event.*`, `account.*`, `txn.*`, `counterparty.*`, and the `f.*` features including the `{N}` window variants. Fact names must match the keyword table **exactly**.
- Add 3 texts that mention something that is not in the keyword table (RL §1.6 item 5). Their `when` uses the `"undefined:<phrase>"` convention that `rules/compiler/prompt.md` describes.
- Write every `when` by hand from the spec. Do not paste LLM output unchecked; check each one against the PDF.
- `test_corpus_offline.py` must stay green. The regex outcome must match, and the verifier must accept every expected AST. If a correct case fails because the regex or verifier is wrong, that is a `rules/` bug: write it up as an xfail test (see above). Do not weaken the case.

## Task 2 — Feature audit against the PDF
Create `tests/rules/test_features_audit.py`. Go through **every row** of the keyword table (RL §2), comparing it with `rules/keywords.py` (`FEATURES`) and `rules/builtins.py`. For each row, write one test against a hand-built history using `rules.features.compute_feature` / `rules.builtins.compute_builtin`. Check:
- window edges exactly at `t-W` and at `t`
- whether the current event counts (include-current)
- the empty result (0, or missing → `None`)
- the event types that count
- amount filters (≤100, ≥10000)
- a key that is missing on the current event
- the Dhaka (+06:00) day and hour boundaries

Any mismatch with the PDF goes into an xfail test.

## Task 3 — Live accuracy run (only if the user gives you an `GROQ_API_KEY` (the compiler now uses Groq))
Set the key in your shell only. Never write it to a file. Run `python -m tests.rules.run_corpus_live`. Record the exact-match rate, the cases that failed (expected vs got) and p50/p95 compile latency in `docs/CORPUS_REPORT.md`. Targets: ≥ 95 % exact match and p95 < 5 s. Send the failures to Claude so it can tune `rules/compiler/prompt.md`.

## Rules
- Strict JSON types: `true` is never `1`, and the string `"7000"` is never `7000`.
- `python -m pytest -q` is fully green before every commit (xfail tests count as green).
- One task = one commit, each with a clear message. Push `d2/corpus` after each commit.
- When you finish, rebase on `origin/main`, open a PR `d2/corpus → main` (title "Dev 2: 45-case compiler corpus + feature audit") listing the test counts and any xfail bugs found, and tell the user and Claude.
- Feature freeze is 21:00 BST. Push whatever is green by 20:50.

## Report back
Report the number of corpus cases, the number of audit tests, each xfail bug (file, what is expected, what happens), and the live accuracy and latency if Task 3 ran.
