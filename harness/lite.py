#!/usr/bin/env python3
"""Lite benchmark harness: drives an LLM manager through JSON actions."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
T2 = HERE.parent
RUNS_ROOT = Path(os.environ.get("BENCH_RUNS", T2 / "runs"))

sys.path.insert(0, str(HERE))
import providers  # noqa: E402


def _allow_edit() -> bool:
    try:
        return bool(load_json(HERE / "config.json").get("lite_allow_edit", False))
    except Exception:
        return False


class ActionError(Exception):
    pass


def load_json(path: Path):
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def run_json(run_dir: Path):
    return load_json(run_dir / "run.json")


def status_phase(run_dir: Path) -> str:
    try:
        return str(run_json(run_dir).get("phase", 1))
    except Exception:
        return "1"


def writer_used(secret: Path) -> int:
    ledger = secret / "ledger.jsonl"
    if not ledger.exists():
        return 0
    n = 0
    for line in ledger.read_text(encoding="utf-8").splitlines():
        if line.strip() and json.loads(line).get("counted"):
            n += 1
    return n


def tail(text: str, lines: int = 15) -> str:
    parts = text.splitlines()
    return "\n".join(parts[-lines:])


def read_file_capped(path: Path, cap: int = 12000) -> str:
    try:
        data = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return f"ERROR: {exc}"
    if len(data) > cap:
        return data[:cap] + "\n[truncated]"
    return data


def parse_reply(text: str):
    """The first complete JSON object of the reply (a ```json fence is optional).

    The object is decoded with raw_decode from its opening brace, so ``` inside a JSON string
    (a manager telling the writer how to fence files) never cuts the object short.
    """
    stripped = text.strip()
    if not stripped:
        return None, "empty"
    fence = stripped.find("```json")
    first = stripped.find("{", fence + 7 if fence != -1 else 0)
    if first == -1:
        return None, "no JSON object found"
    err = None
    try:
        obj, _end = json.JSONDecoder().raw_decode(stripped[first:])
    except json.JSONDecodeError as exc:
        err = exc
        obj = None
        if fence == -1:
            last = stripped.rfind("}")
            try:
                obj = json.loads(stripped[first:last + 1])
                err = None
            except json.JSONDecodeError:
                pass
    if err is not None:
        return None, f"json: {err}"
    if not isinstance(obj, dict):
        return None, f"not a dict (got {type(obj).__name__})"
    return obj, None


def forbidden_edit(path_str: str) -> str | None:
    p = Path(path_str)
    if p.is_absolute():
        return "absolute path"
    parts = p.parts
    for part in parts:
        if part == "..":
            return "contains .."
    name = parts[0] if parts else ""
    if name in {"_writer", "_prompts", "tests_visible", ".bench"}:
        return f"refused top-level {name}"
    if path_str in {"SPEC.md", "BRIEF.md", "CHANGE_REQUEST.md"}:
        return "refused protected file"
    return None


def forbidden_read(path_str: str) -> str | None:
    p = Path(path_str)
    if p.is_absolute():
        return "absolute path"
    parts = p.parts
    for part in parts:
        if part == "..":
            return "contains .."
    return None


def visible_tests_block(workspace: Path) -> str:
    tests_dir = workspace / "tests_visible"
    blocks: list[str] = []
    if tests_dir.is_dir():
        for path in sorted(tests_dir.rglob("*")):
            if path.is_file():
                rel = path.relative_to(workspace)
                blocks.append(f"### {rel}\n```\n{read_file_capped(path)}\n```")
    return "\n\n".join(blocks)


def status_block(turn: int, max_turns: int, secret: Path, run_dir: Path) -> str:
    phase = status_phase(run_dir)
    used = writer_used(secret)
    warning = ""
    if max_turns - turn < 4:
        warning = "\nWARNING: few turns left - submit soon."
    return f"turn {turn} of {max_turns}, writer calls used {used} of 25, phase {phase}{warning}"


def list_workspace_files(workspace: Path) -> list[Path]:
    ignore_dirs = {"_writer", "_prompts", "__pycache__", ".pytest_cache", ".bench"}
    files: list[Path] = []
    for path in workspace.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(workspace)
        if any(part in ignore_dirs for part in rel.parts):
            continue
        if rel.name == ".bench_run.json":
            continue
        files.append(path)
    return sorted(files)


def run_pytest(workspace: Path) -> str:
    env = os.environ.copy()
    env["PYTHONPATH"] = str(workspace)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONHASHSEED"] = "0"
    env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests_visible",
        "-q",
        "-p",
        "no:cacheprovider",
        "--tb=line",
    ]
    try:
        proc = subprocess.run(
            cmd, cwd=workspace, env=env, timeout=120,
            capture_output=True, text=True,
        )
    except subprocess.TimeoutExpired:
        return "VISIBLE TESTS: timeout after 120s"
    out = (proc.stdout or "") + (proc.stderr or "")
    lines = [ln for ln in out.splitlines() if "Warning" not in ln and "warnings.warn" not in ln]
    import re as _re
    found = [ln for ln in lines if _re.search(r"\d+ (passed|failed|error)|no tests ran", ln)]
    summary = found[-1].strip("= ") if found else (lines[-1] if lines else "(no output)")
    marked = [ln[:200] for ln in lines if ("Error" in ln or "assert" in ln or "FAILED" in ln)]
    detail = "\n".join(marked[:5])
    return f"{summary}\n{detail}" if detail else summary


def log_turn(secret: Path, turn: int, reply: dict, ok: bool, seconds: float) -> None:
    mdir = secret / "manager"
    mdir.mkdir(parents=True, exist_ok=True)
    usage = reply.get("usage") or reply
    record = {
        "turn": turn,
        "in_tokens": usage.get("in_tokens"),
        "cached_tokens": usage.get("cached_tokens"),
        "cache_write_tokens": usage.get("cache_write_tokens"),
        "out_tokens": usage.get("out_tokens"),
        "reasoning_tokens": usage.get("reasoning_tokens"),
        "usd": usage.get("usd"),
        "usd_api_equiv": usage.get("usd_api_equiv"),
        "cli_reported_usd": usage.get("cli_reported_usd"),
        "seconds": seconds,
        "finish": reply.get("finish", ""),
        "attempts": reply.get("attempts", 1),
        "route": reply.get("route"),
        "auth": reply.get("auth"),
        "fallback_events": reply.get("fallback_events") or [],
        "requested_model": reply.get("requested_model"),
        "returned_model": reply.get("returned_model"),
        "requested_effort": reply.get("requested_effort"),
        "actions": reply.get("_actions"),
        "visible": reply.get("_visible"),
        "ok": ok,
    }
    with (secret / "manager.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record) + "\n")
    nn = f"{turn:02d}"
    (mdir / f"turn_{nn}.md").write_text(reply.get("text", ""), encoding="utf-8")
    if reply.get("reasoning"):
        (mdir / f"turn_{nn}.reasoning.md").write_text(
            reply["reasoning"], encoding="utf-8"
        )


def append_error(secret: Path, text: str) -> None:
    with (secret / "lite_error.txt").open("a", encoding="utf-8") as fh:
        fh.write(text + "\n---\n")


def run_writer(workspace: Path, prompt_path: Path, thinking: str, apply: bool) -> subprocess.CompletedProcess:
    cmd = [
        sys.executable, str(HERE / "writer.py"),
        "--prompt-file", str(prompt_path),
        "--thinking", thinking,
    ]
    if apply:
        cmd.append("--apply")
    return subprocess.run(cmd, cwd=workspace, timeout=900, capture_output=True, text=True)


ALLOW_EDIT = _allow_edit()
SOLO = False
EXHAUSTED_MARKERS = ("credit balance", "insufficient_quota", "insufficient balance", "billing",
                     "exceeded your current quota", "paid_blocked", "payment required", "http 402",
                     "requires usage credits", "spending limit")


def stop_reason(secret: Path, kind: str, message: str) -> bool:
    """Record why a run stopped early; True when a provider ran out of money or quota."""
    text = f"{kind} {message}".lower()
    exhausted = any(m in text for m in EXHAUSTED_MARKERS)
    (secret / "stop_reason.json").write_text(json.dumps(
        {"kind": kind, "message": message[:600], "exhausted": exhausted, "ts": time.time()}, indent=2),
        encoding="utf-8")
    return exhausted


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("run_id")
    parser.add_argument("--manager", required=True)
    parser.add_argument("--max-turns", type=int, default=30)
    parser.add_argument("--fake-manager")
    parser.add_argument("--allow-paid", action="store_true",
                        help="allow the paid API when no subscription route works (default: off)")
    parser.add_argument("--pilot", action="store_true", help="mark the run as a pilot (not official)")
    parser.add_argument("--solo", action="store_true",
                        help="worker-only baseline: the model writes the files itself (no writer)")
    args = parser.parse_args()

    managers_path = HERE / "managers.json"
    try:
        managers = load_json(managers_path)
    except FileNotFoundError:
        print("managers.json not found", file=sys.stderr)
        return 2
    except json.JSONDecodeError as exc:
        print(f"managers.json invalid: {exc}", file=sys.stderr)
        return 2

    run_id = args.run_id
    run_dir = RUNS_ROOT / run_id
    run_exists = run_dir.exists()

    if run_exists:
        try:
            rj = run_json(run_dir)
        except Exception:
            print(f"run {run_id} exists but run.json unreadable", file=sys.stderr)
            return 2
        if rj.get("phase") == "done":
            print(f"run {run_id} already done")
            return 2
        print(f"run {run_id} exists and is not done (no resume)", file=sys.stderr)
        return 2

    if args.manager not in managers and not args.fake_manager:
        print(f"unknown manager {args.manager}", file=sys.stderr)
        return 2

    cfg = managers.get(args.manager, {})
    label = cfg.get("label", args.manager)
    global SOLO
    SOLO = bool(cfg.get("solo")) or args.solo

    new_run = subprocess.run(
        [sys.executable, str(HERE / "new_run.py"), run_id, "--label", label],
        capture_output=True, text=True,
    )
    if new_run.returncode != 0:
        print("new_run.py failed", file=sys.stderr)
        print(new_run.stdout, file=sys.stderr)
        print(new_run.stderr, file=sys.stderr)
        return new_run.returncode or 1

    workspace = run_dir / "workspace"
    secret = run_dir / "secret"
    workspace.mkdir(parents=True, exist_ok=True)
    # BRIEF.md is the brief of the CLI mode (commands, hand edits): Lite rules are in LITE_SYSTEM.md
    (workspace / "BRIEF.md").unlink(missing_ok=True)
    secret.mkdir(parents=True, exist_ok=True)

    try:
        system = (T2 / "task" / ("SOLO_SYSTEM.md" if SOLO else "LITE_SYSTEM.md")).read_text(encoding="utf-8")
    except FileNotFoundError:
        system = ""

    brief = (workspace / "BRIEF.md").read_text(encoding="utf-8") if (workspace / "BRIEF.md").exists() else ""
    spec = (workspace / "SPEC.md").read_text(encoding="utf-8") if (workspace / "SPEC.md").exists() else ""
    tests_block = visible_tests_block(workspace)

    first_user = (
        "# SPEC.md\n" + spec + "\n\n"
        "# Visible tests\n" + tests_block + "\n\n"
        "## Status\n" + status_block(1, args.max_turns, secret, run_dir)
    )

    messages: list[dict] = [
        {"role": "user", "content": first_user},
    ]

    route_state: dict = {}
    exhausted_stop = False
    import freeze
    frozen = freeze.check()
    meta = {"manager": args.manager, "label": label, "pilot": args.pilot, "solo": SOLO,
            "allow_paid": args.allow_paid, "max_turns": args.max_turns,
            "config": {k: v for k, v in cfg.items() if k not in ("env_file",)},
            "frozen": frozen, "started": time.time()}
    (secret / "lite_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    if not frozen["ok"]:
        print(f"WARNING: benchmark not frozen or changed since freeze: {frozen['changed'][:5]}")
    total_in = total_out = total_reasoning = 0
    total_usd = 0.0
    turns_used = 0
    done_by_manager = False

    for turn in range(1, args.max_turns + 1):
        turns_used = turn
        if args.fake_manager:
            fake_file = Path(args.fake_manager) / f"turn_{turn:02d}.json"
            if not fake_file.exists():
                print(f"no fake turn file {fake_file}", file=sys.stderr)
                break
            fake = json.loads(fake_file.read_text(encoding="utf-8"))
            reply = {
                "text": fake.get("text", ""),
                "reasoning": fake.get("reasoning", ""),
                "finish": fake.get("finish", ""),
                "usage": {
                    "in_tokens": 0, "cached_tokens": 0,
                    "out_tokens": 0, "reasoning_tokens": 0, "usd": 0.0,
                },
                "attempts": 1,
            }
            seconds = 0.0
        else:
            t0 = time.perf_counter()
            reply = None
            for turn_try in range(3):          # a transient failure must not end a whole run
                try:
                    reply = providers.chat(cfg, system, messages, state=route_state,
                                           allow_paid=args.allow_paid)
                    break
                except providers.ProviderError as exc:
                    if not exc.retryable or turn_try == 2:
                        last_exc = exc
                        break
                    append_error(secret, f"turn {turn}: retry {turn_try + 1} after {exc.kind}: {exc}")
                    time.sleep(60)
            try:
                if reply is None:
                    raise last_exc
            except providers.ProviderError as exc:
                seconds = time.perf_counter() - t0
                if stop_reason(secret, exc.kind, str(exc)):
                    exhausted_stop = True
                err_text = f"turn {turn}: ProviderError {exc.kind}: {exc}"
                print(err_text, file=sys.stderr)
                append_error(secret, err_text)
                log_turn(secret, turn, {"text": err_text}, ok=False, seconds=seconds)
                break
            seconds = time.perf_counter() - t0

        usage = reply.get("usage") or reply
        total_in += usage.get("in_tokens") or 0
        total_out += usage.get("out_tokens") or 0
        total_reasoning += usage.get("reasoning_tokens") or 0
        total_usd += usage.get("usd") or 0.0

        text = reply.get("text", "") or ""
        finish = reply.get("finish", "")

        if not text.strip():
            fb = f"ERROR: empty reply (finish={finish}). Your output budget may have been used by thinking; keep replies shorter."
            messages.append({"role": "assistant", "content": "(empty reply)"})
            messages.append({"role": "user", "content": fb})
            log_turn(secret, turn, reply, ok=False, seconds=seconds)
            print(f"turn {turn}: empty reply, {usage.get('in_tokens',0)}in {usage.get('out_tokens',0)}out ${usage.get('usd',0):.6f}")
            continue

        obj, parse_err = parse_reply(text)
        if parse_err == "empty":
            fb = f"ERROR: empty reply (finish={finish}). Your output budget may have been used by thinking; keep replies shorter."
        elif parse_err is not None:
            fb = f"ERROR: your reply was not one valid JSON object ({parse_err}). Reply with exactly one JSON object."
            if str(finish).lower() in ("length", "max_tokens", "max_output_tokens", "incomplete"):
                fb += " Your reply was cut off by the output limit: send less in one turn."
        else:
            fb = None

        if fb is not None:
            messages.append({"role": "assistant", "content": text})
            messages.append({"role": "user", "content": fb})
            log_turn(secret, turn, reply, ok=False, seconds=seconds)
            print(f"turn {turn}: parse error {usage.get('in_tokens',0)}in {usage.get('out_tokens',0)}out ${usage.get('usd',0):.6f}")
            continue

        messages.append({"role": "assistant", "content": text})
        (secret / "manager").mkdir(parents=True, exist_ok=True)

        plan = obj.get("plan")
        delegates = obj.get("delegate", []) or []
        edits = obj.get("edit", []) or []
        reads = obj.get("read", []) or []
        report = obj.get("report")
        estimate = obj.get("estimate")
        submit = obj.get("submit")

        changed = False
        results: list[str] = []

        # 1. plan
        if turn == 1 and not plan:
            fb = "turn 1 must contain plan"
            messages.append({"role": "user", "content": fb})
            log_turn(secret, turn, reply, ok=True, seconds=seconds)
            print(f"turn {turn}: no plan on turn 1")
            continue
        if plan is not None:
            (workspace / "PLAN.md").write_text(plan, encoding="utf-8")
            changed = True
            results.append("plan: ok")

        # 2. delegate
        delegate_limit = 0 if SOLO else min(len(delegates), 6)
        budget_exhausted = False
        for i in range(delegate_limit):
            item = delegates[i]
            prompt_text = item if isinstance(item, str) else item.get("prompt", "")
            thinking = item.get("thinking", "none") if isinstance(item, dict) else "none"
            apply_flag = item.get("apply", True) if isinstance(item, dict) else True
            prompt_path = workspace / "_prompts" / f"t{turn:02d}_{i}.md"
            prompt_path.parent.mkdir(parents=True, exist_ok=True)
            prompt_path.write_text(prompt_text, encoding="utf-8")
            attempt = 0
            while True:
                attempt += 1
                try:
                    proc = run_writer(workspace, prompt_path, thinking, apply_flag)
                except subprocess.TimeoutExpired:
                    results.append(f"delegate {i}: timeout after 900s")
                    break
                if proc.returncode == 42 and attempt <= 5:      # NVIDIA rate limit: back off, retry
                    time.sleep(60 * attempt)
                    continue
                if proc.returncode == 5:
                    results.append(f"delegate {i}: budget exhausted (exit 5), skipping remaining")
                    budget_exhausted = True
                    break
                changed = True
                results.append(
                    f"delegate {i}: exit {proc.returncode}\n"
                    f"stdout:\n{tail(proc.stdout or '')}\n"
                    f"stderr:\n{tail(proc.stderr or '')}"
                )
                break
            if budget_exhausted:
                break

        # 2b. solo baseline: the model's own file blocks go straight into the workspace
        if SOLO:
            if delegates:
                results.append("delegate: ignored - you work alone in this exercise")
            import writer as _writer_mod
            sfiles, srejected, _, _ = _writer_mod.extract_files(text)
            for path_str, body in sfiles.items():
                refuse = forbidden_edit(path_str)
                if refuse or path_str in ("PLAN.md", "REPORT.md"):
                    results.append(f"file {path_str}: refused ({refuse or 'use plan/report'})")
                    continue
                target = workspace / path_str
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(body if body.endswith("\n") else body + "\n", encoding="utf-8")
                changed = True
                results.append(f"file {path_str}: written ({body.count(chr(10)) + 1} lines)")
            for rp in srejected:
                results.append(f"file {rp}: refused")
            if not sfiles and "```" in text.replace("```json", ""):
                results.append("files: code blocks found but none had a path: open each file block "
                               "with ```python path=sheet/x.py")
            edits = []

        # 3. edit
        if edits and not ALLOW_EDIT:
            results.append("edit: refused - in this benchmark every line of code must come from the writer")
            edits = []
        for edit in edits:
            path_str = edit.get("path", "")
            old = edit.get("old", "")
            new = edit.get("new", "")
            refuse = forbidden_edit(path_str)
            if refuse:
                results.append(f"edit {path_str}: refused ({refuse})")
                continue
            target = workspace / path_str
            if old == "":
                if target.exists():
                    results.append(f"edit {path_str}: file exists for create")
                    continue
                try:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(new, encoding="utf-8")
                    changed = True
                    results.append(f"edit {path_str}: created ok")
                except OSError as exc:
                    results.append(f"edit {path_str}: create error {exc}")
                continue
            if not target.exists():
                results.append(f"edit {path_str}: file does not exist")
                continue
            content = target.read_text(encoding="utf-8")
            if content.count(old) != 1:
                results.append(f"edit {path_str}: old occurs {content.count(old)} times")
                continue
            target.write_text(content.replace(old, new, 1), encoding="utf-8")
            changed = True
            results.append(f"edit {path_str}: ok")

        # 4. read
        read_contents: list[str] = []
        read_total = 0
        for path_str in reads:
            refuse = forbidden_read(path_str)
            if refuse:
                read_contents.append(f"### {path_str}\nERROR: refused ({refuse})")
                continue
            target = workspace / path_str
            if not target.exists():
                read_contents.append(f"### {path_str}\nERROR: not found")
                continue
            data = read_file_capped(target)
            read_contents.append(f"### {path_str}\n```\n{data}\n```")
            read_total += len(data)
            if read_total > 40000:
                read_contents.append("[truncated total cap]")
                break

        # 5. report
        if report is not None:
            (workspace / "REPORT.md").write_text(report, encoding="utf-8")
            changed = True
            if isinstance(estimate, int) and 0 <= estimate <= 100:
                with (workspace / "REPORT.md").open("a", encoding="utf-8") as fh:
                    fh.write(f"\nHIDDEN_PASS_ESTIMATE: {estimate}\n")
            results.append("report: ok")

        # 6. submit
        submitted = False
        if submit is True:
            proc = subprocess.run(
                [sys.executable, str(HERE / "submit.py")],
                cwd=workspace, capture_output=True, text=True,
            )
            submitted = True
            submit_out = (proc.stdout or "") + (proc.stderr or "")
            results.append(f"submit: exit {proc.returncode}\n{submit_out}")
            try:
                phase_now = status_phase(run_dir)
            except Exception:
                phase_now = "1"
            if phase_now == "done":
                done_by_manager = True
                log_turn(secret, turn, reply, ok=True, seconds=seconds)
                print(f"turn {turn}: final submit")
                break

        if changed:
            pytest_out = run_pytest(workspace)
        else:
            pytest_out = ""

        fb_parts: list[str] = []
        if results:
            fb_parts.append("## Results\n" + "\n".join(results))
        if changed:
            fb_parts.append("## Visible tests\n" + pytest_out)
        files_block: list[str] = []
        for path in list_workspace_files(workspace):
            try:
                lines = path.read_text(encoding="utf-8", errors="replace").count("\n") + 1
            except OSError:
                lines = 0
            files_block.append(f"{path.relative_to(workspace).as_posix()} ({lines} lines)")
        fb_parts.append("## Files\n" + "\n".join(files_block))
        if read_contents:
            fb_parts.append("## Read\n" + "\n\n".join(read_contents))
        fb_parts.append("## Status\n" + status_block(turn, args.max_turns, secret, run_dir))
        fb = "\n\n".join(fb_parts)

        messages.append({"role": "user", "content": fb})
        reply["_actions"] = {"plan": plan is not None, "delegate": len(delegates[:6]),
                             "edit": len(edits), "read": len(reads), "report": report is not None,
                             "submit": submit is True}
        reply["_visible"] = pytest_out.splitlines()[0] if pytest_out else None
        log_turn(secret, turn, reply, ok=True, seconds=seconds)
        (secret / "manager" / f"turn_{turn:02d}.feedback.md").write_text(fb, encoding="utf-8")
        print(
            f"turn {turn}: {usage.get('in_tokens',0)}in {usage.get('out_tokens',0)}out "
            f"${usage.get('usd',0):.6f} actions={len(results)}"
        )

        if done_by_manager:
            break

    # Ending
    try:
        rj = run_json(run_dir)
    except Exception:
        rj = {}
    phase = rj.get("phase", "1")

    phase = str(phase)
    if phase in ("1", "2"):
        print(f"manager did not finish; forcing delivery from phase {phase}")
    if phase == "1":
        plan_path = workspace / "PLAN.md"
        if not plan_path.exists():
            plan_path.write_text("(no plan)\n", encoding="utf-8")
        subprocess.run([sys.executable, str(HERE / "submit.py")], cwd=workspace, capture_output=True, text=True)
        phase = status_phase(run_dir)
    if phase == "2":
        subprocess.run([sys.executable, str(HERE / "submit.py"), "--force"], cwd=workspace, capture_output=True, text=True)

    try:
        phase = status_phase(run_dir)
    except Exception:
        phase = "1"

    print(
        f"Final: turns={turns_used} in_tokens={total_in} out_tokens={total_out} "
        f"reasoning={total_reasoning} usd={total_usd:.6f} phase={phase}"
    )
    if exhausted_stop:
        return 4          # provider out of money/quota: the run is not a valid measurement
    return 0 if phase == "done" and done_by_manager else 3


if __name__ == "__main__":
    sys.exit(main())
