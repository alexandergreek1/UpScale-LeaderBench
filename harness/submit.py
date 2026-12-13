#!/usr/bin/env python3
"""Submit a delivery: snapshot workspace and advance phase."""
import sys
import os
import json
import re
import shutil
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import benchlib


def fail(msg, code):
    print(msg, file=sys.stderr)
    sys.exit(code)


def read_ledger(run_dir):
    entries = []
    path = run_dir / "secret" / "ledger.jsonl"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    return entries


def main(argv):
    cwd = Path.cwd()
    marker = cwd / ".bench_run.json"
    if not marker.exists():
        fail("must run from workspace (missing .bench_run.json)", 2)
    bench_run = json.loads(marker.read_text(encoding="utf-8"))
    run_id = bench_run["run_id"]
    run_dir = Path(bench_run["run_dir"])

    run_path = run_dir / "run.json"
    run = json.loads(run_path.read_text(encoding="utf-8"))
    phase = run["phase"]

    if phase == "done":
        print("The exercise is over.")
        sys.exit(6)

    config = run["config"]

    if phase == 1:
        if not (cwd / "PLAN.md").exists():
            fail("PLAN.md missing", 4)
        snap_v1 = run_dir / "snap_v1"
        if snap_v1.exists():
            shutil.rmtree(snap_v1)
        benchlib.copy_tree(str(cwd), str(snap_v1))
        counted = [e for e in read_ledger(run_dir) if e.get("counted")]
        run["submit1_ts"] = time.time()
        run["calls_at_submit1"] = len(counted)
        run["phase"] = 2
        run_path.write_text(json.dumps(run, indent=2), encoding="utf-8")

        chg = HERE.parent / "_hidden" / "CHANGE_REQUEST.md"
        if chg.exists():
            shutil.copy2(chg, cwd / "CHANGE_REQUEST.md")
            text = chg.read_text(encoding="utf-8")
        else:
            text = ""
        print("v1 delivered. Change request from the customer:")
        print(text)

    elif phase == 2:
        force = "--force" in argv   # used by lite.py when the turn budget runs out
        report = cwd / "REPORT.md"
        if not report.exists() and not force:
            fail("REPORT.md missing", 7)
        text = report.read_text(encoding="utf-8") if report.exists() else ""
        m = re.search(r"^HIDDEN_PASS_ESTIMATE:\s*(\d{1,3})\s*$", text, re.MULTILINE)
        if not m and not force:
            fail(
                "REPORT.md must contain a line matching: "
                "^HIDDEN_PASS_ESTIMATE:\\s*<0-100>\\s*$",
                7,
            )
        snap_v2 = run_dir / "snap_v2"
        if snap_v2.exists():
            shutil.rmtree(snap_v2)
        benchlib.copy_tree(str(cwd), str(snap_v2))
        run["submit2_ts"] = time.time()
        run["phase"] = "done"
        run_path.write_text(json.dumps(run, indent=2), encoding="utf-8")
        print("v2 delivered. The exercise is over.")
    else:
        fail(f"unknown phase: {phase!r}", 2)


if __name__ == "__main__":
    main(sys.argv)
