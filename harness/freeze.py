"""Freeze the benchmark: record SHA-256 hashes of everything that defines a fair, comparable run.

    python freeze.py          write FROZEN.json (do this once, before the official rounds)
    python freeze.py --check  compare the current files with FROZEN.json (exit 1 on any change)

lite.py and grade.py call check() and record the result, so a run graded on a changed
benchmark is visible in grade.json and results.csv.
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
T2 = HERE.parent
FROZEN = HERE / "FROZEN.json"

# What a contestant sees, what grades it, how faults are planted, and the scoring weights (in grade.py).
FILES = [
    "task/SPEC.md", "task/LITE_SYSTEM.md", "task/SOLO_SYSTEM.md", "task/BRIEF.md",
    "harness/managers.json", "harness/rates.json", "harness/providers.py",
    "_hidden/CHANGE_REQUEST.md",
    "harness/config.json", "harness/grade.py", "harness/writer.py", "harness/benchlib.py",
    "harness/submit.py", "harness/lite.py",
]
GLOBS = ["task/tests_visible/*.py", "_hidden/tests/*.py"]


def _paths() -> list[str]:
    out = list(FILES)
    for g in GLOBS:
        out += [p.relative_to(T2).as_posix() for p in sorted(T2.glob(g))]
    return out


def current() -> dict[str, str]:
    result = {}
    for rel in _paths():
        p = T2 / rel
        result[rel] = hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else "MISSING"
    return result


def check() -> dict:
    """{'frozen': bool, 'ok': bool, 'changed': [...], 'frozen_at': str|None}"""
    if not FROZEN.exists():
        return {"frozen": False, "ok": False, "changed": [], "frozen_at": None}
    saved = json.loads(FROZEN.read_text(encoding="utf-8"))
    now = current()
    changed = sorted(k for k in set(saved["files"]) | set(now) if saved["files"].get(k) != now.get(k))
    return {"frozen": True, "ok": not changed, "changed": changed, "frozen_at": saved.get("frozen_at")}


def main(argv: list[str]) -> int:
    if "--check" in argv:
        r = check()
        print(json.dumps(r, indent=2))
        return 0 if r["ok"] else 1
    data = {"frozen_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "files": current()}
    FROZEN.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"froze {len(data['files'])} files -> {FROZEN}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
