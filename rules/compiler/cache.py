"""Compile cache keyed by rule text, with optional write-through JSON file.

The same text always compiles to the same rule (determinism across duplicates,
restarts and repeated rulesets).
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import threading

log = logging.getLogger("rules.cache")


def text_key(text: str, model: str) -> str:
    return hashlib.sha256(f"{model}\x00{text}".encode()).hexdigest()


class CompileCache:
    def __init__(self, path: str | None = None):
        self.path = path
        self._mem: dict[str, dict] = {}
        self._lock = threading.Lock()
        if path and os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as fh:
                    self._mem.update(json.load(fh))
            except Exception as exc:  # a corrupt cache must not stop the service
                log.warning("ignoring unreadable cache %s: %s", path, exc)

    def get(self, key: str) -> dict | None:
        return self._mem.get(key)

    def put(self, key: str, value: dict) -> None:
        with self._lock:
            self._mem[key] = value
            if not self.path:
                return
            try:
                os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
                tmp = self.path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(self._mem, fh, ensure_ascii=False)
                os.replace(tmp, self.path)
            except Exception as exc:
                log.warning("cache write failed: %s", exc)

    def __len__(self) -> int:
        return len(self._mem)
