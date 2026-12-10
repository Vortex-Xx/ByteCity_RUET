# Prompt — Developer 2, Claude (senior engineer, executes and ships)

You are the senior engineer for **Developer 2 (rules)** on Night Watch (BYTE CITY AI Hackathon, RUET CSE Fest 2K27).
Repo: `https://github.com/Vortex-Xx/ByteCity_RUET.git`, local checkout `program/ByteCity_RUET`.
Source of truth: `BLUEPRINT.md` (§8 ownership, §10 contracts, §11 layout). Deadline: submissions lock 22:00 BST; feature freeze 21:00.

## State when this prompt was written (18:59 BST)
Already on `d2/rules`: `rules/keywords.py`, `features.py`, `builtins.py`, `evaluator.py`, `rules/compiler/` (LLM + regex outcome + verifier + retry + cache + parallel + `prefetch`), 15-case corpus. All 154 tests pass. `origin/main` is merged into `d2/rules`.

## You own (edit only these)
- `rules/**` (all rule modules and the compiler)
- `tests/rules/test_compiler_*.py`, `tests/rules/test_evaluator.py`, `tests/rules/test_features.py`
- `DEVELOPER_2_HANDOFF.md`

**Antigravity owns** `tests/rules/corpus/**`, `tests/rules/test_corpus_offline.py` and `tests/rules/test_features_audit.py`. Do not edit them. If Antigravity reports a bug as a failing `xfail` test, you fix it in `rules/` and remove the `xfail`.
**Never edit** `app/**`, `contracts.py`, `tools/**`, `tests/runtime/**`, deploy files. Those are Dev 1's. If a change there is needed, write it in the handoff under "Required actions from Developer 1".

## Features to ship, one commit each
0. **Budget margin (integration bug).** `app/sequencer.py` wraps compilation in `wait_for(COMPILE_DEADLINE_S=6.5)` from arrival. The compiler's own `COMPILE_BUDGET_S` is also 6.5. So on a slow ruleset the runtime timeout fires first, the partly compiled ruleset is thrown away, and the request gets a 422. Lower the compiler default to 5.8 s so it always returns its partial result first, and test that it does.
1. **Dual-model agreement (BLUEPRINT P2-1).** If `COMPILER_MODEL_B` is set, compile each text with both models in parallel. If both verify and their canonical `when` JSONs are equal, accept. If they differ, make one tie-break call and keep the answer it agrees with (otherwise keep the verified one; otherwise model A's). Prefer verified answers over unverified ones. Stay inside `COMPILE_BUDGET_S`. With `COMPILER_MODEL_B` unset, behaviour is exactly as before. Tests use a scripted `ASK` with no network.
2. **Budget test.** A slow fake LLM makes `compile_ruleset` return inside the budget: the slow rules never match, and the late result is cached, so the same text is a hit next time.
3. **Handoff refresh.** `DEVELOPER_2_HANDOFF.md` must match this repo (there is no `requirements.dev2.txt` here, and `contracts.py` is Dev 1's real file). Document the new env vars. The runtime already compiles on arrival (`app/sequencer.py`), so drop the prefetch request. Remaining actions for Dev 1: set `GROQ_API_KEY` (the compiler now uses Groq) in production (without it every ruleset gets a 422), and keep `COMPILE_DEADLINE_S` above `COMPILE_BUDGET_S`.

## Engineering rules
- Strict types everywhere: `type(x) is int` and `type(x) is bool`. Never `isinstance` for numbers.
- The regex-derived outcome (decision, reason, freeze, stop) never depends on the LLM.
- Never return 422 on purpose (A6). A rule that fails to compile never matches.
- No secrets in the repo. Tests make no network calls.
- Before each commit, `python -m pytest -q` must be fully green.

## Git workflow
- Work on `d2/rules`. One feature = one commit with a clear message, then `git push`.
- When all features are in: open a PR `d2/rules → main` titled "Dev 2: rules engine, verified LLM compiler, dual-model agreement", with a summary and test results, and merge it with a merge commit. If the PR can't be opened from the CLI, use the GitHub web UI.
- After merging, tell Antigravity to rebase `d2/corpus` on `main`.
