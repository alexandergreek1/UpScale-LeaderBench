"""Run the official championship: 3 runs for each of the 7 managers + 3 worker-only baseline runs.

One lane per contestant, lanes in parallel, runs inside a lane one after another.
Checkpoints: a run with a grade.json is done and is never run again, so the script can be
restarted at any time. A run that stops on a transient provider error is retried with a new
run id (the failed attempt is kept and marked). A provider out of money or quota ends that
lane only; the model of a contestant is never changed.

usage: python championship.py [--lanes a,b,...] [--runs 3] [--parallel 8]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
T2 = HERE.parent
RUNS = Path(os.environ.get("BENCH_RUNS", T2 / "runs"))
STATUS = T2 / "championship_status.json"
LOG = T2 / "championship.log"

# free first, then the subscription ones, then the paid API ones (the order lanes start in)
LANES = ["nemoultra", "baseline", "opus55", "sonnet55", "fable52", "astra", "sol", "dsv4pro"]
PAID = {"opus55", "sonnet55", "fable52", "astra", "sol", "dsv4pro"}
MAX_ATTEMPTS = 3            # per official run (transient failures only)
RUN_TIMEOUT = 4 * 3600      # a single run may not take more than 4 hours

_lock = threading.Lock()
status: dict = {}


def log(msg: str) -> None:
    line = time.strftime("%Y-%m-%d %H:%M:%S") + "  " + msg
    with _lock:
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    print(line, flush=True)


def save_status() -> None:
    with _lock:
        tmp = STATUS.with_suffix(".tmp")
        tmp.write_text(json.dumps(status, indent=2), encoding="utf-8")
        tmp.replace(STATUS)


def read_json(p: Path) -> dict:
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def run_cmd(args: list[str], out: Path, timeout: int) -> int:
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    with out.open("a", encoding="utf-8") as f:
        try:
            p = subprocess.run([sys.executable, "-u", *args], cwd=HERE, stdout=f, stderr=subprocess.STDOUT,
                               env=env, timeout=timeout)
            return p.returncode
        except subprocess.TimeoutExpired:
            f.write(f"\n[championship] timeout after {timeout}s\n")
            return 124


def one_run(lane: str, k: int) -> str:
    """Run (or resume past) official run k of a lane. Returns done | exhausted | failed."""
    base = f"{lane}-r{k}"
    for attempt in range(1, MAX_ATTEMPTS + 1):
        run_id = base if attempt == 1 else f"{base}{'abc'[attempt - 1]}"
        rdir = RUNS / run_id
        if (rdir / "grade.json").exists():
            status[lane]["runs"][str(k)] = {"run_id": run_id, "state": "done"}
            save_status()
            return "done"
        if rdir.exists():
            stop = read_json(rdir / "secret" / "stop_reason.json")
            if stop.get("exhausted"):
                return "exhausted"
            if stop or (rdir / "secret" / "lite_meta.json").exists():
                # an earlier attempt that did not finish: keep it, try the next id
                (rdir / "ABANDONED.txt").write_text("attempt did not finish; retried as a new run\n",
                                                    encoding="utf-8")
                continue
        status[lane]["runs"][str(k)] = {"run_id": run_id, "state": "running", "attempt": attempt,
                                        "start": time.time()}
        save_status()
        log(f"[{lane}] start {run_id} (attempt {attempt})")
        args = ["lite.py", run_id, "--manager", lane]
        if lane in PAID:
            args.append("--allow-paid")
        out = T2 / "logs" / f"{run_id}.log"
        out.parent.mkdir(exist_ok=True)
        t0 = time.time()
        rc = run_cmd(args, out, RUN_TIMEOUT)
        stop = read_json(rdir / "secret" / "stop_reason.json")
        log(f"[{lane}] {run_id} lite exit {rc} after {(time.time() - t0) / 60:.1f} min"
            + (f" stop={stop.get('kind')}" if stop else ""))
        if rc == 4 or stop.get("exhausted"):
            status[lane]["runs"][str(k)] = {"run_id": run_id, "state": "exhausted",
                                            "reason": stop.get("message", "")[:300]}
            save_status()
            return "exhausted"
        if rc in (0, 3) and not stop:
            grc = run_cmd(["grade.py", run_id], out, 1800)
            if (rdir / "grade.json").exists():
                g = read_json(rdir / "grade.json")
                status[lane]["runs"][str(k)] = {"run_id": run_id, "state": "done",
                                                "total": g.get("score", {}).get("total"),
                                                "quality": g.get("score", {}).get("quality"),
                                                "minutes": round((time.time() - t0) / 60, 1)}
                save_status()
                log(f"[{lane}] {run_id} graded: total={g.get('score', {}).get('total')} "
                    f"quality={g.get('score', {}).get('quality')}")
                return "done"
            log(f"[{lane}] {run_id} grade.py exit {grc} without grade.json")
        # a transient failure (provider error mid-run, crash, timeout): retry as a new run
        (rdir / "ABANDONED.txt").write_text(f"lite exit {rc}; stop={stop}\n", encoding="utf-8")
        status[lane]["runs"][str(k)] = {"run_id": run_id, "state": "retrying", "rc": rc}
        save_status()
        time.sleep(120 * attempt)
    status[lane]["runs"][str(k)] = {"run_id": base, "state": "failed"}
    save_status()
    return "failed"


def lane_worker(lane: str, runs: int) -> None:
    status[lane]["state"] = "running"
    save_status()
    for k in range(1, runs + 1):
        result = one_run(lane, k)
        if result == "exhausted":
            status[lane]["state"] = "exhausted"
            save_status()
            log(f"[{lane}] provider out of money/quota: lane stopped after run {k}")
            return
    status[lane]["state"] = "finished"
    save_status()
    log(f"[{lane}] lane finished")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lanes", default=",".join(LANES))
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--parallel", type=int, default=8)
    a = ap.parse_args()
    lanes = [x for x in a.lanes.split(",") if x]
    global status
    status = read_json(STATUS) or {}
    for lane in lanes:
        status.setdefault(lane, {"state": "pending", "runs": {}})
    status["_started"] = status.get("_started") or time.time()
    save_status()
    log(f"championship: lanes={lanes} runs={a.runs} parallel={a.parallel}")
    sem = threading.Semaphore(a.parallel)
    threads = []

    def go(lane: str) -> None:
        with sem:
            try:
                lane_worker(lane, a.runs)
            except Exception as exc:  # a lane must never take the others down
                status[lane]["state"] = f"crashed: {exc!r}"[:200]
                save_status()
                log(f"[{lane}] lane crashed: {exc!r}")

    for i, lane in enumerate(lanes):
        t = threading.Thread(target=go, args=(lane,), daemon=False)
        t.start()
        threads.append(t)
        time.sleep(20)  # stagger the starts
    for t in threads:
        t.join()
    status["_finished"] = time.time()
    save_status()
    log("championship: all lanes ended")
    return 0


if __name__ == "__main__":
    sys.exit(main())
