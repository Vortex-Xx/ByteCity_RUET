"""Live check of the LLM compiler against the corpus (needs GROQ_API_KEY).

    python -m tests.rules.run_corpus_live            # from the repo root
    COMPILER_MODELS=openai/gpt-oss-120b python -m tests.rules.run_corpus_live

Prints per-case PASS/FAIL, accuracy and latency. Not part of pytest (costs API calls).
"""
from __future__ import annotations

import asyncio
import json
import pathlib
import sys
import time

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to cp1252

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))

import rules.compiler as comp  # noqa: E402
from rules.compiler.cache import CompileCache  # noqa: E402
from rules.evaluator import leaf_facts  # noqa: E402

CORPUS = json.loads((pathlib.Path(__file__).parent / "corpus" / "corpus.json").read_text(encoding="utf-8"))


async def one(case: dict) -> tuple[bool, float, dict | None]:
    t0 = time.monotonic()
    parts = await comp.compile_text(case["text"])
    dt = time.monotonic() - t0
    if parts is None:
        return False, dt, None
    ok = all(parts[k] == case[k] for k in ("decision", "reason", "freeze", "stop"))
    if "when" in case:
        ok = ok and parts["when"] == case["when"]
    elif case.get("when_any_undefined"):
        ok = ok and any(f.startswith("undefined:") for f in leaf_facts(parts["when"]))
    return ok, dt, parts


async def main() -> None:
    comp.CACHE = CompileCache(None)  # measure real calls, not the cache
    t0 = time.monotonic()
    results = await asyncio.gather(*(one(c) for c in CORPUS))
    wall = time.monotonic() - t0
    passed = 0
    for case, (ok, dt, parts) in zip(CORPUS, results):
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'} {dt:5.2f}s  {case['text'][:70]}")
        if not ok:
            print("   got:     ", json.dumps(parts, ensure_ascii=False))
            print("   expected:", json.dumps({k: case.get(k) for k in ("when", "decision", "reason", "freeze", "stop")}, ensure_ascii=False))
    lat = sorted(r[1] for r in results)
    print(f"\n{passed}/{len(CORPUS)} exact  | p50 {lat[len(lat)//2]:.2f}s  max {lat[-1]:.2f}s  | all in parallel: {wall:.2f}s  | model {comp.llm.model_name()}")


if __name__ == "__main__":
    asyncio.run(main())
