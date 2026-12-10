# Prompt — Antigravity, round 2 (Dev 2, Night Watch)

You are still Dev 2's implementation agent. Same ownership as before: you edit **only** `tests/rules/corpus/**`, `tests/rules/test_corpus_offline.py`, `tests/rules/test_features_audit.py`, new `tests/rules/test_*_audit.py` files, `tests/rules/xfail_*.py` and `docs/CORPUS_REPORT.md`. Claude owns `rules/**`. Dev 1 owns `app/**`, `contracts.py`, `tools/**` and the deploy files.

## What changed on `main` since you branched
- The compiler now uses **Groq**, not Claude. It sends a ruleset's texts in one batched call, rotates models on 429, and uses a compact prompt (Dev 1, `f1df889`).
- Claude fixed your bug report: "50,000" is now read as one number (`rules/compiler/verify.py`). The regression test is `tests/rules/test_verify_numbers.py`.
- The compiler unwraps one-item groups (`{"all": [x]}` becomes `x`).

## Task 1 — Sync and open your PR (do this first, ~10 min)
1. `git fetch origin`, check out `d2/corpus`, then `git rebase origin/main`. Your commits only add test files, so this should be clean. If anything conflicts outside your files, stop and report. Do not resolve it.
2. **Delete `tests/rules/xfail_verify_comma_numbers.py`.** The bug is fixed and Claude's regression test covers it. A strict xfail that now passes counts as a failure.
3. `python -m pytest -q` must be fully green. If your feature audit or corpus tests now fail on `main`, mark each one as a new `tests/rules/xfail_<topic>.py` (strict, with a precise reason) and list them in the PR. Do not edit `rules/`.
4. `git push --force-with-lease origin d2/corpus`. Then open the PR: `gh pr create --base main --head d2/corpus --title "Dev 2: 53-case corpus + RL section 2 feature audit"`, with a body that lists test counts and any xfails. **Do not merge it.** Claude reviews and merges it.

## Task 2 — Evaluator audit against RL §1.4 (~40 min)
Create `tests/rules/test_evaluator_audit.py`. Go through the Rule Language operator and type rules row by row and test `rules.evaluator.evaluate` / its leaf function on hand-built conditions. Cover:
- each operator × each value type it accepts, plus one wrong type each (wrong type is false, never an error)
- `True` vs `1` and `"7000"` vs `7000` for `eq`, `neq`, `in`, `not_in`
- missing fact under every operator, including `is_missing` with an absent key, with `null`, and with a present value
- `contains_any`: case-insensitive, NFC (precomposed vs decomposed Bangla), an empty-string element, an empty list, a non-string fact
- empty `all` (true), empty `any` (false), `not` over a missing fact, deep nesting
- integers beyond 32 bits
- `facts` key order and content: union over **all enabled** rules, no `event.*` keys, no unknown keys, values computed for this event
- stop, priority ties broken by id (codepoint order), disabled rules skipped, `DECISION_POLICY` severity aggregation, `REASON_POLICY` dedup

Report every mismatch with the PDF as a strict xfail. Commit, push, and add it to the same PR.

## Rules
- **Do not call the Groq API.** The free tier quota is shared with the live service and Claude's live tests. All your tests must be offline.
- `true` is never `1`. Fact names must match the keyword table exactly.
- One task = one commit, then push.
- Feature freeze is 21:00 BST. Push whatever is green by 20:45 and tell the user.

## Report back
Report the PR link, test counts per file, and every xfail bug found (file, expected, actual).
