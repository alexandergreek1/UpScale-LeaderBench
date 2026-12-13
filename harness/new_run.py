#!/usr/bin/env python3
"""Create a new benchmark run."""
import sys
import os
import re
import json
import shutil
import time
import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import benchlib

DEFAULT_CONFIG = {
    "model": "nvidia/nemotron-3.5-super-vl-120b-a12b",
    "max_calls": 25,
    "mutate_calls": [2, 4],
    "seed": 1234,
    "timeout": 600,
    "worker": "/ABSOLUTE/PATH/TO/REPO/adapters/nvidia_worker.py",
    "work_root": "/ABSOLUTE/PATH/TO/REPO",
    "work_subdir": "work/runs",
    "hand_line_budget": 20,
}

RUN_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,60}$")


def fail(msg, code):
    print(msg, file=sys.stderr)
    sys.exit(code)


def iso_now():
    return datetime.datetime.now().isoformat()


def main(argv):
    if len(argv) < 2:
        fail("usage: new_run.py <run_id> --label <text>", 2)
    run_id = argv[1]
    label = ""
    if "--label" in argv:
        i = argv.index("--label")
        if i + 1 < len(argv):
            label = argv[i + 1]
    if not RUN_ID_RE.match(run_id):
        fail(f"invalid run_id: {run_id!r}", 2)

    T2 = HERE.parent
    runs_root = Path(os.environ.get("BENCH_RUNS") or str(T2 / "runs"))
    run_dir = runs_root / run_id
    if run_dir.exists():
        fail(f"run dir already exists: {run_dir}", 2)

    config_path = HERE / "config.json"
    if config_path.exists():
        with open(config_path, encoding="utf-8") as f:
            config = json.load(f)
    else:
        config = dict(DEFAULT_CONFIG)
        with open(config_path, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)

    run_dir.mkdir(parents=True, exist_ok=True)
    secret = run_dir / "secret"
    calls_dir = secret / "calls"
    workspace = run_dir / "workspace"
    calls_dir.mkdir(parents=True, exist_ok=True)
    workspace.mkdir(exist_ok=True)

    task = T2 / "task"
    shutil.copy2(task / "SPEC.md", workspace / "SPEC.md")
    tv_src = task / "tests_visible"
    tv_dst = workspace / "tests_visible"
    if tv_src.exists():
        if tv_dst.exists():
            shutil.rmtree(tv_dst)
        shutil.copytree(tv_src, tv_dst)

    brief = (task / "BRIEF.md").read_text(encoding="utf-8")
    brief = brief.replace("{HARNESS}", str(HERE).replace("\\", "/"))
    (workspace / "BRIEF.md").write_text(brief, encoding="utf-8")

    bench_run = {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "harness": str(HERE),
    }
    (workspace / ".bench_run.json").write_text(
        json.dumps(bench_run, indent=2), encoding="utf-8"
    )

    run_json = {
        "run_id": run_id,
        "label": label,
        "created": iso_now(),
        "start_ts": time.time(),
        "phase": 1,
        "config": dict(config),
    }
    (run_dir / "run.json").write_text(json.dumps(run_json, indent=2), encoding="utf-8")

    (secret / "ledger.jsonl").write_text("", encoding="utf-8")
    (secret / "mutations.json").write_text("[]", encoding="utf-8")

    print(str(workspace))
    print("Read BRIEF.md in this folder and complete the assignment. Work only in this folder.")


if __name__ == "__main__":
    main(sys.argv)
