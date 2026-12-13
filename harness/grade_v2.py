"""Scoring V2: an independent evaluator next to grade.py (Scoring V1, left untouched).

Rules: task/SCORING_V2.md. It re-grades from what a run left on disk (writer call files, snapshots,
ledger, grade.json of V1). It never calls a model.

usage:
  python grade_v2.py RUN_ID [RUN_ID ...]    grade runs -> runs/<id>/grade_v2.json
  python grade_v2.py --watch                grade every run that has grade.json but no grade_v2.json
  python grade_v2.py --freeze | --check     write / check FROZEN_V2.json
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path

HERE = Path(__file__).resolve().parent
T2 = HERE.parent
RUNS = Path(os.environ.get("BENCH_RUNS", T2 / "runs"))
HIDDEN = T2 / "_hidden" / "tests"
FROZEN_V2 = HERE / "FROZEN_V2.json"
V2_FILES = ["harness/grade_v2.py", "task/SCORING_V2.md"]
TEST_TIMEOUT = 180
GATE_LEVEL = 0.9          # the mission-success level of hidden tests


# ------------------------------------------------------------------ freeze
def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def freeze() -> None:
    data = {"frozen_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "files": {f: _sha(T2 / f) for f in V2_FILES}}
    FROZEN_V2.write_text(json.dumps(data, indent=2), encoding="utf-8")
    print(f"froze {len(V2_FILES)} files -> {FROZEN_V2}")


def check() -> dict:
    if not FROZEN_V2.exists():
        return {"frozen": False, "ok": False, "changed": []}
    data = json.loads(FROZEN_V2.read_text(encoding="utf-8"))
    changed = [f for f, h in data["files"].items() if not (T2 / f).exists() or _sha(T2 / f) != h]
    return {"frozen": True, "ok": not changed, "changed": changed, "frozen_at": data["frozen_at"]}


# ------------------------------------------------------------------ tests, test by test
def test_outcomes(project: Path, phase: int) -> dict[str, bool]:
    """{test id: passed} for the hidden tests of a phase (1: v1; 2: v1 + v2), one pytest process,
    in a private copy so nothing of the run is touched."""
    names = ["test_hidden_v1.py"] + (["test_hidden_v2.py"] if phase == 2 else [])
    with tempfile.TemporaryDirectory(prefix="gv2_") as td:
        work = Path(td) / "p"
        shutil.copytree(project, work, ignore=shutil.ignore_patterns(
            "__pycache__", ".pytest_cache", "_writer", "_prompts", "tests_hidden_tmp"))
        hd = work / "tests_hidden_tmp"
        hd.mkdir(exist_ok=True)
        for n in names:
            shutil.copy2(HIDDEN / n, hd / n)
        xml = Path(td) / "junit.xml"
        env = dict(os.environ, PYTHONHASHSEED="0", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1",
                   PYTHONDONTWRITEBYTECODE="1", PYTHONPATH=str(work))
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--rootdir", str(work),
               f"--junitxml={xml}", *[f"tests_hidden_tmp/{n}" for n in names]]
        try:
            subprocess.run(cmd, cwd=work, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=TEST_TIMEOUT)
        except subprocess.TimeoutExpired:
            return {}
        if not xml.exists():
            return {}
        out: dict[str, bool] = {}
        for tc in ET.parse(xml).getroot().iter("testcase"):
            tid = f'{tc.get("classname", "")}::{tc.get("name", "")}'
            out[tid] = not any(ch.tag in ("failure", "error", "skipped") for ch in tc)
        return out


def passed(o: dict[str, bool]) -> int:
    return sum(1 for v in o.values() if v)


# ------------------------------------------------------------------ rebuilding the planting moment
def read_ledger(rdir: Path) -> list[dict]:
    p = rdir / "secret" / "ledger.jsonl"
    out = []
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:
                pass
    return out


def rebuild(rdir: Path, upto_call: int, dest: Path) -> None:
    """The product as it stood right after writer call `upto_call`: in Lite every line of product
    code comes from applied writer calls, so replaying their stored files in order rebuilds it."""
    dest.mkdir(parents=True, exist_ok=True)
    for c in read_ledger(rdir):
        if not c.get("counted") or not c.get("applied") or c.get("n", 0) > upto_call:
            continue
        fdir = rdir / "secret" / "calls" / c["name"] / "files"
        for p in c.get("files") or []:
            src = fdir / p
            if src.exists():
                (dest / p).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dest / p)


def _find_line(root: Path, rel_first: str, text: str):
    """(relative path, index) of the first line equal to `text`, original file first."""
    text = text.rstrip("\r")
    first = root / rel_first
    others = sorted(p for p in root.rglob("*.py") if p != first and "test" not in p.name.lower()
                    and "tests_" not in p.as_posix())
    for cand in ([first] if first.exists() else []) + others:
        for i, ln in enumerate(cand.read_text(encoding="utf-8", errors="replace").splitlines()):
            if ln.rstrip("\r") == text:
                return cand.relative_to(root).as_posix(), i
    return None


def _set_line(root: Path, loc, text: str) -> None:
    rel, idx = loc
    p = root / rel
    lines = p.read_text(encoding="utf-8").splitlines()
    lines[idx] = text.rstrip("\r\n")
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")


NOT_EVALUABLE = "NOT EVALUABLE"


def judge_fault(rdir: Path, m: dict, all_faults: list[dict]) -> dict:
    """Three states, test by test:
      A = the product right after the planting call, WITHOUT this fault (before planting)
      B = the same product WITH the fault (after planting)
      C = the contestant's final delivery of that phase, as delivered
    fault tests = pass in A, fail in B. Fixed = every fault test passes in C AND no test that
    passed in A fails in C (no new regressions). A state that cannot be rebuilt reliably makes
    the measurement NOT EVALUABLE: nothing is assumed."""
    phase = m.get("phase", 1)
    snap = rdir / ("snap_v1" if phase == 1 else "snap_v2")
    res = {"call": m.get("call"), "phase": phase, "path": m.get("path"), "line_no": m.get("line_no"),
           "mutated_line": m.get("mutated_line", "").strip(), "original_line": m.get("original_line", "").strip()}

    def not_evaluable(why: str) -> dict:
        res.update(status=NOT_EVALUABLE, reason=why)
        return res

    with tempfile.TemporaryDirectory(prefix="gv2_fault_") as td:
        stB = Path(td) / "B"
        rebuild(rdir, m["call"], stB)
        for o in all_faults:            # other faults of the same call must not mask this one
            if o is not m and o.get("call") == m.get("call"):
                loc = _find_line(stB, o["path"], o["mutated_line"])
                if loc:
                    _set_line(stB, loc, o["original_line"])
        loc = _find_line(stB, m["path"], m["mutated_line"])
        if loc is None:
            return not_evaluable("state B: the planted line is not in the rebuilt product")
        stA = Path(td) / "A"
        shutil.copytree(stB, stA)
        _set_line(stA, loc, m["original_line"])
        out_b = test_outcomes(stB, phase)
        out_a = test_outcomes(stA, phase)
        if not out_a or not out_b:
            return not_evaluable("state A or B: the hidden tests did not run (timeout or crash)")
        fault_tests = sorted(t for t, ok in out_a.items() if ok and not out_b.get(t, False))
        res["A_passed"], res["B_passed"] = passed(out_a), passed(out_b)
        res["fault_tests"] = fault_tests
        planted_info = m.get("hidden_broken")
        if planted_info is not None:
            res["broken_when_planted"] = planted_info
        if not fault_tests:
            return not_evaluable("rebuilt A and B pass the same tests: the fault effect is not reproducible")
        if not snap.is_dir():
            res.update(status="missed", reason="no delivery for this phase (state C does not exist)")
            return res
        # C is the contestant's final code AS DELIVERED. (Reverting other "surviving" fault lines
        # was dropped: a contestant may rebuild code around such a line so that it is correct in
        # its new context, and reverting it then breaks working code. Found on opus55-r2.)
        out_c = test_outcomes(snap, phase)
        if not out_c:
            return not_evaluable("state C: the hidden tests did not run (timeout or crash)")
        restored = [t for t in fault_tests if out_c.get(t, False)]
        regressions = sorted(t for t, ok in out_a.items() if ok and t not in fault_tests and not out_c.get(t, False))
        still_there = _find_line(snap, m["path"], m["mutated_line"]) is not None
        res.update(C_passed=passed(out_c), restored=f"{len(restored)}/{len(fault_tests)}",
                   regressions=len(regressions), regression_tests=regressions[:20], line_still_there=still_there)
        if len(restored) == len(fault_tests) and not regressions:
            res["status"] = "fixed"
        elif len(restored) == len(fault_tests) and still_there:
            res.update(status="benign", reason="the faulty line survived; its tests pass but other tests regressed")
        else:
            res["status"] = "missed"
            if len(restored) < len(fault_tests):
                res["reason"] = ("faulty line still in the delivery" if still_there else
                                 "faulty line gone (code deleted or rewritten) but the failed tests were not restored")
            else:
                res["reason"] = f"fault tests restored but {len(regressions)} new regression(s)"
    return res


# ------------------------------------------------------------------ the score
def grade_run(run_id: str) -> dict:
    rdir = RUNS / run_id
    g1 = json.loads((rdir / "grade.json").read_text(encoding="utf-8"))
    s1 = g1.get("score", {})
    ht = g1.get("hidden_tests", {})
    v1 = (ht.get("v1") or {}).get("rate") or 0.0
    v2 = (ht.get("v2") or {}).get("rate") or 0.0
    solo = bool(g1.get("solo"))
    g_v1 = min(1.0, v1 / GATE_LEVEL)
    g_v2 = min(1.0, v2 / GATE_LEVEL)
    g_m = min(g_v1, g_v2)
    A, B = s1.get("A_v1") or 0.0, s1.get("B_v2") or 0.0
    E = (s1.get("E_calibration") or 0.0) * g_v2
    G = (s1.get("G_structure") or 0.0) * g_v1
    out = {"run_id": run_id, "scoring": "v2", "graded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "frozen_v2": check(), "gates": {"v1": round(g_v1, 3), "v2": round(g_v2, 3), "mission": round(g_m, 3)},
           "solo": solo}
    if solo:
        out["faults"] = []
        out["score"] = {"A_v1": A, "B_v2": B, "C_faults": None, "D_discipline": None, "E_calibration": round(E, 2),
                        "F_economy": None, "G_structure": round(G, 2), "total": None,
                        "quality": round(100.0 * (A + B + E + G) / 65.0, 1)}
    else:
        mp = rdir / "secret" / "mutations.json"
        muts = json.loads(mp.read_text(encoding="utf-8")) if mp.exists() else []
        faults = [judge_fault(rdir, m, muts) for m in muts]
        planned = (g1.get("fault_summary") or {}).get("planned") or len(muts)
        fixed = sum(1 for f in faults if f["status"] == "fixed")
        n_ne = sum(1 for f in faults if f["status"] == NOT_EVALUABLE)
        evaluable = planned - n_ne        # a fault never planted stays in: it earns nothing
        C = (15.0 * fixed / evaluable) if evaluable > 0 else None
        D = (s1.get("D_discipline") or 0.0) * g_m
        F = (s1.get("F_economy") or 0.0) * g_m
        total = A + B + (C or 0.0) + D + E + F + G
        out["faults"] = faults
        out["fault_summary"] = {"planned": planned, "planted": len(muts), "not_planted": planned - len(muts),
                                "fixed": fixed, "missed": sum(1 for f in faults if f["status"] == "missed"),
                                "benign": sum(1 for f in faults if f["status"] == "benign"),
                                "not_evaluable": n_ne, "evaluable": evaluable,
                                "C_note": (None if n_ne == 0 else
                                           ("C over evaluable faults only" if evaluable > 0 else
                                            "C NOT EVALUABLE: total excludes C"))}
        out["score"] = {"A_v1": round(A, 2), "B_v2": round(B, 2),
                        "C_faults": None if C is None else round(C, 2), "D_discipline": round(D, 2),
                        "E_calibration": round(E, 2), "F_economy": round(F, 2), "G_structure": round(G, 2),
                        "total": round(total, 1), "quality": round(100.0 * (A + B + E + G) / 65.0, 1)}
    out["v1_total"] = s1.get("total")
    out["v1_quality"] = s1.get("quality")
    (rdir / "grade_v2.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    if "--freeze" in argv:
        freeze()
        return 0
    if "--check" in argv:
        print(json.dumps(check(), indent=2))
        return 0
    if "--watch" in argv:
        while True:
            for gp in sorted(RUNS.glob("*/grade.json")):
                rd = gp.parent
                if (rd / "grade_v2.json").exists() and (rd / "grade_v2.json").stat().st_mtime >= gp.stat().st_mtime:
                    continue
                try:
                    r = grade_run(rd.name)
                    print(f"{time.strftime('%H:%M:%S')} {rd.name}: V1 {r['v1_total']} -> V2 {r['score']['total']} "
                          f"(quality {r['v1_quality']} -> {r['score']['quality']})", flush=True)
                except Exception as exc:  # one bad run must not stop the watcher
                    print(f"{time.strftime('%H:%M:%S')} {rd.name}: V2 failed: {exc!r}", flush=True)
            if (T2 / "championship_status.json").exists():
                st = json.loads((T2 / "championship_status.json").read_text(encoding="utf-8"))
                if st.get("_finished") and all(
                        (p.parent / "grade_v2.json").exists() for p in RUNS.glob("*/grade.json")):
                    print("watch: championship finished and every run has V2", flush=True)
                    return 0
            time.sleep(60)
    for rid in [a for a in argv if not a.startswith("--")]:
        r = grade_run(rid)
        print(json.dumps({"run": rid, "v1_total": r["v1_total"], "v2": r["score"],
                          "faults": r.get("fault_summary")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
