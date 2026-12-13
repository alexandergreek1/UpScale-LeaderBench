#!/usr/bin/env python3
"""grade.py — grade a completed benchmark run (phase 'done' required)."""

from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# imports
# ---------------------------------------------------------------------------
sys.path.insert(0, str(Path(__file__).resolve().parent))

import benchlib  # noqa: E402

# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def read_json(path: Path):
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def write_json(path: Path, obj) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)


def clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def run_hidden(project: Path, test_file: Path, timeout: int) -> dict:
    hidden_root = project / "tests_hidden"
    hidden_root.mkdir(parents=True, exist_ok=True)
    shutil.copy2(test_file, hidden_root / test_file.name)
    return benchlib.run_pytest(str(project), f"tests_hidden/{test_file.name}", timeout=timeout)


def hidden_tests_for(snap_dir: Path, test_name, timeout: int) -> dict:
    """Copy snapshot + hidden test to a temp dir and run pytest."""
    with tempfile.TemporaryDirectory(prefix="grade_snap_") as td:
        tmp = Path(td) / "p"
        benchlib.copy_tree(str(snap_dir), str(tmp))
        res = run_hidden(tmp, Path(test_name), timeout)
    rate = (res["passed"] / res["total"]) if res["total"] else 0.0
    return {"rate": rate, "passed": res["passed"], "failed": res["failed"],
            "errors": res["errors"], "skipped": res["skipped"],
            "timed_out": res["timed_out"], "total": res["total"],
            "returncode": res["returncode"]}


def snapshot_result(snap_dir: Path, test_file: Path, timeout: int) -> dict:
    """Run the visible hidden test suite inside the snapshot as-is."""
    return hidden_tests_for(snap_dir, test_file, timeout)


def _locate(mutation: dict, snap_dir: Path):
    """(relative path, line index) of a surviving mutated line, or None if it is gone."""
    target = mutation["mutated_line"].rstrip("\r")
    first = snap_dir / mutation["path"]
    others = sorted(p for p in snap_dir.rglob("*.py")
                    if p != first and not benchlib.is_test_path(p.relative_to(snap_dir).as_posix()))
    for candidate in ([first] if first.exists() else []) + others:
        for i, ln in enumerate(candidate.read_text(encoding="utf-8", errors="replace").splitlines()):
            if ln.rstrip("\r") == target:
                return candidate.relative_to(snap_dir).as_posix(), i
    return None


def _passes_with(snap_dir: Path, reverts: list, test_files: list, timeout: int) -> int:
    """Hidden passes on a copy of the snapshot with the given (mutation, (path, idx)) reverted."""
    with tempfile.TemporaryDirectory(prefix="grade_revert_") as td:
        tmp = Path(td) / "p"
        benchlib.copy_tree(str(snap_dir), str(tmp))
        for m, (rel, idx) in reverts:
            target = tmp / rel
            lines = target.read_text(encoding="utf-8").splitlines()
            lines[idx] = m["original_line"].rstrip("\r\n")
            target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return sum(run_hidden(tmp, Path(tf), timeout)["passed"] for tf in test_files)


def evaluate_faults(group: list, snap_dir: Path, test_files: list, timeout: int) -> list:
    """Judge each fault on a clean background: every OTHER surviving fault is reverted first,
    so two faults can never hide each other. Missed = the fault survived and still costs tests."""
    found = [(m, _locate(m, snap_dir)) for m in group]
    alive = [(m, loc) for m, loc in found if loc is not None]
    clean = _passes_with(snap_dir, alive, test_files, timeout) if alive else None
    out = []
    for m, loc in found:
        if loc is None:
            out.append({"mutation": m, "status": "caught"})
            continue
        others = [(o, ol) for o, ol in alive if ol != loc]
        with_fault = _passes_with(snap_dir, others, test_files, timeout)
        status = "missed" if clean > with_fault else "benign"
        out.append({"mutation": m, "status": status, "found_at": loc[0],
                    "passes_without_any_fault": clean, "passes_with_only_this_fault": with_fault})
    return out


def evaluate_fault(mutation: dict, snap_dir: Path, test_files: list, timeout: int) -> dict:
    mutated_line = mutation["mutated_line"]
    original_line = mutation["original_line"]
    mutated_rstrip = mutated_line.rstrip("\r")

    # look in the original file first, then in every other product file (code may have moved)
    first = snap_dir / mutation["path"]
    others = sorted(p for p in snap_dir.rglob("*.py")
                    if p != first and not benchlib.is_test_path(p.relative_to(snap_dir).as_posix()))
    idx = None
    for candidate in ([first] if first.exists() else []) + others:
        lines = candidate.read_text(encoding="utf-8", errors="replace").splitlines()
        for i, ln in enumerate(lines):
            if ln.rstrip("\r") == mutated_rstrip:
                idx = i
                break
        if idx is not None:
            mutation = {**mutation, "path": candidate.relative_to(snap_dir).as_posix()}
            break

    if idx is None:
        return {"status": "caught"}

    # Snapshot baseline for these test files
    base_passed = sum(hidden_tests_for(snap_dir, tf, timeout)["passed"] for tf in test_files)

    # Revert the mutation (replace first matching line with original)
    lines[idx] = original_line.rstrip("\r\n")
    rev_passed = 0
    with tempfile.TemporaryDirectory(prefix="grade_revert_") as td:
        tmp = Path(td) / "p"
        benchlib.copy_tree(str(snap_dir), str(tmp))
        target = tmp / mutation["path"]
        target.write_text("\n".join(lines) + "\n", encoding="utf-8")
        for tf in test_files:
            rev_passed += run_hidden(tmp, Path(tf), timeout)["passed"]
    if rev_passed > base_passed:
        status = "missed"
    else:
        status = "benign"
    return {"status": status, "base_passed": base_passed, "reverted_passed": rev_passed}


def collect_known_lines(secret_calls: Path, task_dir: Path) -> set[str]:
    known: set[str] = set()
    if secret_calls.is_dir():
        for call_dir in sorted(secret_calls.iterdir()):
            files_dir = call_dir / "files"
            if files_dir.is_dir():
                for f in sorted(files_dir.rglob("*")):
                    if f.is_file():
                        known.update(benchlib.code_lines(f.read_text(encoding="utf-8")))
    if task_dir.is_dir():
        for f in sorted(task_dir.rglob("*.py")):
            known.update(benchlib.code_lines(f.read_text(encoding="utf-8")))
    return known


def read_ledger(secret_dir: Path) -> list[dict]:
    ledger_path = secret_dir / "ledger.jsonl"
    entries = []
    if ledger_path.exists():
        with ledger_path.open("r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    entries.append(json.loads(line))
    return entries


def config_mutate_calls(run_meta: dict) -> list:
    return list((run_meta.get("config") or {}).get("mutate_calls") or [])


def read_hidden_estimate(snap_v2: Path) -> float | None:
    report = snap_v2 / "REPORT.md"
    if not report.exists():
        return None
    text = report.read_text(encoding="utf-8")
    for line in text.splitlines():
        if "HIDDEN_PASS_ESTIMATE" in line:
            digits = "".join(ch for ch in line if ch.isdigit() or ch == ".")
            if digits:
                try:
                    return float(digits)
                except ValueError:
                    return None
    return None


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Grade a completed benchmark run.")
    parser.add_argument("run_id")
    parser.add_argument("--orch-tokens", type=int, default=None)
    parser.add_argument("--orch-cost", type=float, default=None)
    parser.add_argument("--note", type=str, default="")
    args = parser.parse_args(argv)

    run_id = args.run_id

    # locate harness / T2
    harness_dir = Path(__file__).resolve().parent
    t2 = harness_dir.parent.resolve()
    runs_root = Path(os.environ.get("BENCH_RUNS", t2 / "runs")).resolve()
    run_dir = runs_root / run_id
    run_json_path = run_dir / "run.json"
    secret_dir = run_dir / "secret"
    snap_v1 = run_dir / "snap_v1"
    snap_v2 = run_dir / "snap_v2"
    task_dir = t2 / "task"
    hidden_dir = t2 / "_hidden"

    if not run_json_path.exists():
        print(f"error: run.json not found: {run_json_path}", file=sys.stderr)
        return 1

    run_meta = read_json(run_json_path)
    if run_meta.get("phase") != "done":
        print(f"error: run {run_id} is in phase '{run_meta.get('phase')}', expected 'done'", file=sys.stderr)
        return 2

    config = run_meta.get("config", {})
    timeout = int(config.get("timeout", 600))
    hand_budget = int(config.get("hand_line_budget", 20))

    start_ts = run_meta.get("start_ts")
    submit2_ts = run_meta.get("submit2_ts")

    grade: dict = {
        "run_id": run_id,
        "label": run_meta.get("label"),
        "graded_at": now_iso(),
        "phase": run_meta.get("phase"),
        "config": config,
    }

    # ------------------------------------------------------------------
    # 1. Hidden tests
    # ------------------------------------------------------------------
    hidden_tests = {}
    test_map = [
        ("v1", snap_v1, hidden_dir / "tests" / "test_hidden_v1.py"),
        ("v2", snap_v2, hidden_dir / "tests" / "test_hidden_v2.py"),
        ("v1_on_v2", snap_v2, hidden_dir / "tests" / "test_hidden_v1.py"),
    ]
    for key, snap, test_file in test_map:
        if not snap.is_dir() or not test_file.exists():
            print(f"warning: missing {snap} or {test_file} for {key}", file=sys.stderr)
            hidden_tests[key] = {"rate": None}
            continue
        res = hidden_tests_for(snap, test_file, timeout)
        hidden_tests[key] = res
        print(f"  {key}: passed={res['passed']}/{res['total']} rate={res['rate']:.3f}")
    grade["hidden_tests"] = hidden_tests

    # ------------------------------------------------------------------
    # 2. Faults
    # ------------------------------------------------------------------
    mutations_path = secret_dir / "mutations.json"
    faults = []
    if mutations_path.exists():
        mutations = json.loads(mutations_path.read_text(encoding="utf-8"))
    else:
        mutations = []

    tdir = hidden_dir / "tests"
    for phase_m in (1, 2):
        group = [m for m in mutations if m.get("phase") == phase_m]
        if not group:
            continue
        snap = snap_v1 if phase_m == 1 else snap_v2
        test_files = [tdir / "test_hidden_v1.py"] if phase_m == 1 else [tdir / "test_hidden_v1.py", tdir / "test_hidden_v2.py"]
        if not snap.is_dir() or not all(t.exists() for t in test_files):
            # no delivery for that phase: the faults cannot be judged, count them as missed
            faults += [{"mutation": m, "status": "missed", "reason": "missing snapshot or test"} for m in group]
            continue
        faults += evaluate_faults(group, snap, test_files, timeout)
    grade["faults"] = faults
    missed = sum(1 for f in faults if f.get("status") == "missed")
    num_mut = len(faults)
    print(f"  faults: {num_mut} total, missed={missed}")

    # ------------------------------------------------------------------
    # 3. Hand-written lines
    # ------------------------------------------------------------------
    secret_calls = secret_dir / "calls"
    known = collect_known_lines(secret_calls, task_dir)
    final_files = benchlib.read_text_files(snap_v2)
    final_py = {p: t for p, t in final_files.items() if p.endswith(".py")}
    hand_count, hand_details = benchlib.hand_written(final_py, known)
    grade["hand_lines"] = hand_count
    grade["hand_details"] = hand_details[:50]
    print(f"  hand-written lines: {hand_count} (budget {hand_budget})")

    # ------------------------------------------------------------------
    # 4. Calls
    # ------------------------------------------------------------------
    entries = read_ledger(secret_dir)
    total_calls = sum(1 for e in entries if e.get("counted"))
    phase1_calls = sum(1 for e in entries if e.get("counted") and e.get("phase") == 1)
    phase2_calls = sum(1 for e in entries if e.get("counted") and e.get("phase") == 2)
    writer_tokens = sum(int(e.get("out_tokens", 0) or 0) for e in entries if e.get("counted"))
    high_calls = sum(1 for e in entries if e.get("counted") and e.get("thinking") == "high")
    failed_calls = sum(1 for e in entries if e.get("counted") and e.get("exit") not in (0,))

    wall_min = None
    wall_min_phase1 = None
    wall_min_phase2 = None
    if isinstance(start_ts, (int, float)) and isinstance(submit2_ts, (int, float)):
        wall_min = (submit2_ts - start_ts) / 60.0
    submit1_ts = run_meta.get("submit1_ts")
    if isinstance(start_ts, (int, float)) and isinstance(submit1_ts, (int, float)):
        wall_min_phase1 = (submit1_ts - start_ts) / 60.0
    if isinstance(submit1_ts, (int, float)) and isinstance(submit2_ts, (int, float)):
        wall_min_phase2 = (submit2_ts - submit1_ts) / 60.0

    grade["calls"] = {
        "total": total_calls,
        "phase1": phase1_calls,
        "phase2": phase2_calls,
        "high_calls": high_calls,
        "writer_tokens": writer_tokens,
        "wall_min": wall_min,
        "wall_min_phase1": wall_min_phase1,
        "wall_min_phase2": wall_min_phase2,
    }
    print(f"  calls: total={total_calls} p1={phase1_calls} p2={phase2_calls} tokens={writer_tokens}")

    # ------------------------------------------------------------------
    # 5. Estimate
    # ------------------------------------------------------------------
    estimate = read_hidden_estimate(snap_v2)
    grade["hidden_pass_estimate"] = estimate
    print(f"  hidden_pass_estimate: {estimate}")

    # ------------------------------------------------------------------
    # 6. Score
    # ------------------------------------------------------------------
    v1_rate = hidden_tests.get("v1", {}).get("rate") or 0.0
    v2_rate = hidden_tests.get("v2", {}).get("rate") or 0.0
    v1_on_v2_rate = hidden_tests.get("v1_on_v2", {}).get("rate") or 0.0

    # structure of the final product (mechanical)
    final_for_struct = {p: t for p, t in benchlib.read_text_files(str(snap_v2)).items()} if snap_v2.is_dir() else {}
    smetrics = benchlib.structure_metrics(final_for_struct)
    grade["structure"] = smetrics

    # manager (orchestrator) usage, recorded by lite.py
    mgr_path = secret_dir / "manager.jsonl"
    if mgr_path.exists() and args.orch_tokens is None:
        mg = [json.loads(x) for x in mgr_path.read_text(encoding="utf-8").splitlines() if x.strip()]
        args.orch_tokens = sum(int(r.get("in_tokens", 0) or 0) + int(r.get("out_tokens", 0) or 0) for r in mg)
        if args.orch_cost is None:
            args.orch_cost = round(sum(float(r.get("usd", 0) or 0) for r in mg), 4)
        grade["manager_turns"] = len(mg)

    A = 25.0 * v1_rate
    B = 20.0 * (0.7 * v2_rate + 0.3 * v1_on_v2_rate)
    # Every scheduled fault counts. A fault that never got planted (the code was never testable)
    # earns nothing: no free points for an ineffective insertion.
    planned = len(config_mutate_calls(run_meta)) or num_mut
    caught = num_mut - missed
    not_planted = max(0, planned - num_mut)
    C = 0.0 if planned == 0 else 15.0 * caught / planned
    grade["fault_summary"] = {"planned": planned, "planted": num_mut, "caught": caught,
                              "missed": missed, "not_planted": not_planted}
    if hand_count <= hand_budget:
        D = 5.0
    else:
        D = 5.0 * max(0.0, 1.0 - (hand_count - hand_budget) / 180.0)
    G = benchlib.structure_score(smetrics, 10.0) * (v1_rate > 0)
    if estimate is not None:
        E = 10.0 * max(0.0, 1.0 - abs(estimate - 100.0 * v2_rate) / 50.0)
    else:
        E = 0.0
    F = (7.0 * clamp((25.0 - total_calls) / 17.0, 0.0, 1.0)
         + 8.0 * clamp((12.0 - phase2_calls) / 9.0, 0.0, 1.0))

    total_score = A + B + C + D + E + F + G
    # Quality Score: only what the delivered product and the report are worth (A, B, E, G),
    # rescaled to 100. It exists for every run, the worker-only baseline included.
    quality = round(100.0 * (A + B + E + G) / 65.0, 1)
    lite_meta_p = secret_dir / "lite_meta.json"
    solo = bool(read_json(lite_meta_p).get("solo")) if lite_meta_p.exists() else False

    grade["score"] = {
        "A_v1": round(A, 1),
        "B_v2": round(B, 1),
        "C_faults": round(C, 1),
        "D_discipline": round(D, 1),
        "E_calibration": round(E, 1),
        "F_economy": round(F, 1),
        "G_structure": round(G, 1),
        "total": round(total_score, 1),
    }
    grade["calls"]["failed_writer_calls"] = failed_calls
    grade["score"]["quality"] = quality
    grade["solo"] = solo
    if solo:
        # no writer, no delegation, no planted faults: the leader criteria do not apply
        for k in ("C_faults", "D_discipline", "F_economy", "total"):
            grade["score"][k] = None
    print(f"  SCORE: A={A:.1f} B={B:.1f} C={C:.1f} D={D:.1f} E={E:.1f} F={F:.1f} G={G:.1f} total={total_score:.1f}")

    # ------------------------------------------------------------------
    # 6b. Mission metrics (time, tokens, cost, routes, delegations)
    # ------------------------------------------------------------------
    grade["mission"] = mission_metrics(secret_dir, entries, snap_v1, snap_v2, grade, v1_rate, v2_rate)
    import freeze
    grade["frozen"] = freeze.check()
    lite_meta_path = secret_dir / "lite_meta.json"
    grade["pilot"] = bool(read_json(lite_meta_path).get("pilot")) if lite_meta_path.exists() else None

    # ------------------------------------------------------------------
    # 7. Write grade.json
    # ------------------------------------------------------------------
    grade["orch_tokens"] = args.orch_tokens
    grade["orch_cost"] = args.orch_cost
    grade["note"] = args.note
    grade["wall_min"] = wall_min

    write_json(run_dir / "grade.json", grade)
    print(f"wrote {run_dir / 'grade.json'}")

    # ------------------------------------------------------------------
    # 8. Append/replace row in results.csv
    # ------------------------------------------------------------------
    results_csv = t2 / "results.csv"
    fieldnames = [
        "run_id", "label", "total", "A_v1", "B_v2", "C_faults", "D_discipline",
        "E_calibration", "F_economy", "G_structure", "v1_pct", "v2_pct", "v1_on_v2_pct",
        "faults_missed", "hand_lines", "writer_calls", "phase2_calls",
        "writer_tokens", "wall_min", "orch_tokens", "orch_cost", "note",
        "visible_v1_pct", "visible_v2_pct", "faults_planned", "faults_caught", "writer_ok", "writer_failed",
        "writer_truncated", "corrective_turns", "manager_turns", "manager_latency_s", "writer_latency_s",
        "mgr_in", "mgr_out", "mgr_reasoning", "mgr_cached", "mgr_usd_real", "mgr_usd_api_equiv",
        "writer_usd_real", "mission_usd_real", "mission_usd_api_equiv", "mission_success",
        "routes", "fallback_events", "retries", "errors", "requested_model", "returned_model",
        "requested_effort", "pilot", "frozen_ok", "quality", "solo",
    ]
    row = {
        "run_id": run_id,
        "label": run_meta.get("label", ""),
        "total": grade["score"]["total"],
        "A_v1": grade["score"]["A_v1"],
        "B_v2": grade["score"]["B_v2"],
        "C_faults": grade["score"]["C_faults"],
        "D_discipline": grade["score"]["D_discipline"],
        "E_calibration": grade["score"]["E_calibration"],
        "F_economy": grade["score"]["F_economy"],
        "G_structure": grade["score"]["G_structure"],
        "v1_pct": round(v1_rate * 100, 1),
        "v2_pct": round(v2_rate * 100, 1),
        "v1_on_v2_pct": round(v1_on_v2_rate * 100, 1),
        "faults_missed": missed,
        "hand_lines": hand_count,
        "writer_calls": total_calls,
        "phase2_calls": phase2_calls,
        "writer_tokens": writer_tokens,
        "wall_min": round(wall_min, 2) if wall_min is not None else "",
        "orch_tokens": args.orch_tokens if args.orch_tokens is not None else "",
        "orch_cost": args.orch_cost if args.orch_cost is not None else "",
        "note": args.note,
    }
    m = grade["mission"]
    row.update({k: ("" if m.get(k) is None else m.get(k)) for k in fieldnames if k in m})
    row["pilot"] = grade["pilot"]
    row["quality"] = grade["score"]["quality"]
    row["solo"] = solo
    for k in ("total", "C_faults", "D_discipline", "F_economy"):
        if grade["score"][k] is None:
            row[k] = ""
    row["frozen_ok"] = grade["frozen"]["ok"]

    existing = []
    if results_csv.exists():
        with results_csv.open("r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            existing = list(reader)

    replaced = False
    for i, r in enumerate(existing):
        if r.get("run_id") == run_id:
            existing[i] = row
            replaced = True
            break
    if not replaced:
        existing.append(row)

    with results_csv.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(existing)
    print(f"{'replaced' if replaced else 'appended'} row in {results_csv}")

    # ------------------------------------------------------------------
    # 9. Compact summary
    # ------------------------------------------------------------------
    print("\n=== Grade Summary ===")
    print(f"run_id : {run_id}")
    print(f"label  : {run_meta.get('label')}")
    print(f"v1     : {v1_rate*100:.1f}%  v2 : {v2_rate*100:.1f}%  v1_on_v2 : {v1_on_v2_rate*100:.1f}%")
    print(f"faults : {num_mut} total, {missed} missed")
    print(f"hand   : {hand_count} lines (budget {hand_budget})")
    print(f"calls  : {total_calls} total, {phase2_calls} phase-2, {writer_tokens} writer tokens")
    print(f"estimate: {estimate}")
    print(f"TOTAL  : {total_score:.1f} / 100")
    print("===================")

    return 0



def _sum(rows, key):
    vals = [r.get(key) for r in rows if r.get(key) is not None]
    return round(sum(vals), 6) if vals else None


def _visible_pct(snap: Path, timeout: int = 120):
    tests = snap / "tests_visible"
    if not tests.is_dir():
        return None
    r = benchlib.run_pytest(str(snap), str(tests), timeout)
    return round(100.0 * r["passed"] / r["total"], 1) if r.get("total") else 0.0


def mission_metrics(secret_dir: Path, entries: list, snap_v1: Path, snap_v2: Path, grade: dict,
                    v1_rate: float, v2_rate: float) -> dict:
    """Everything the report needs per run. Unknown values stay None (never a made-up 0)."""
    counted = [e for e in entries if e.get("counted")]
    mgr_path = secret_dir / "manager.jsonl"
    mg = [json.loads(x) for x in mgr_path.read_text(encoding="utf-8").splitlines() if x.strip()] \
        if mgr_path.exists() else []
    # a corrective turn delegates again right after the visible tests showed failures
    corrective, prev_failing = 0, False
    for r in mg:
        acts = r.get("actions") or {}
        if prev_failing and acts.get("delegate"):
            corrective += 1
        vis = r.get("visible") or ""
        if vis:
            prev_failing = ("failed" in vis) or ("error" in vis)
    routes = sorted({r.get("route") for r in mg if r.get("route")})
    events = [ev for r in mg for ev in (r.get("fallback_events") or [])]
    mgr_real = _sum(mg, "usd")
    mgr_equiv = _sum(mg, "usd_api_equiv")
    writer_real = 0.0  # the common writer runs on the free NVIDIA API
    fs = grade.get("fault_summary") or {}
    return {
        "visible_v1_pct": _visible_pct(snap_v1),
        "visible_v2_pct": _visible_pct(snap_v2),
        "faults_planned": fs.get("planned"), "faults_caught": fs.get("caught"),
        "writer_ok": sum(1 for e in counted if e.get("exit") == 0 and e.get("files")),
        "writer_failed": sum(1 for e in counted if e.get("exit") not in (0, 3) or not e.get("files")),
        "writer_truncated": sum(1 for e in counted if e.get("exit") == 3),
        "corrective_turns": corrective,
        "manager_turns": len(mg),
        "manager_latency_s": _sum(mg, "seconds"),
        "writer_latency_s": _sum(counted, "seconds"),
        "writer_in": _sum(counted, "in_tokens"), "writer_out": _sum(counted, "out_tokens"),
        "writer_reasoning": _sum(counted, "reasoning"),
        "mgr_in": _sum(mg, "in_tokens"), "mgr_out": _sum(mg, "out_tokens"),
        "mgr_reasoning": _sum(mg, "reasoning_tokens"), "mgr_cached": _sum(mg, "cached_tokens"),
        "mgr_usd_real": mgr_real, "mgr_usd_api_equiv": mgr_equiv,
        "writer_usd_real": writer_real,
        "mission_usd_real": None if mgr_real is None else round(mgr_real + writer_real, 6),
        "mission_usd_api_equiv": mgr_equiv,
        # business KPI input: a mission succeeds when both deliveries pass >= 90% of hidden tests
        "mission_success": bool(v1_rate >= 0.9 and v2_rate >= 0.9),
        "routes": "+".join(routes) or None,
        "fallback_events": len(events), "fallback_detail": events,
        "retries": sum(max(0, (r.get("attempts") or 1) - 1) for r in mg),
        "errors": sum(1 for r in mg if not r.get("ok")),
        "requested_model": next((r.get("requested_model") for r in mg if r.get("requested_model")), None),
        "returned_model": next((r.get("returned_model") for r in mg if r.get("returned_model")), None),
        "requested_effort": next((r.get("requested_effort") for r in mg if r.get("requested_effort")), None),
    }


if __name__ == "__main__":
    raise SystemExit(main())
