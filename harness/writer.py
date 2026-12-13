#!/usr/bin/env python3
"""Writer: ask the model for an answer, record the call, optionally apply files."""
import sys
import os
import re
import json
import shutil
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import benchlib

HIDDEN_TESTS = HERE.parent / "_hidden" / "tests"
MAX_MUTATION_TRIES = 15


def _hidden_passes(project, phase):
    names = ["test_hidden_v1.py"] + (["test_hidden_v2.py"] if phase == 2 else [])
    return sum(benchlib.run_pytest(str(project), str(HIDDEN_TESTS / n), 60).get("passed", 0)
               for n in names)


def _visible_passes(project):
    return benchlib.run_pytest(str(project), str(Path(project) / "tests_visible"), 60).get("passed", 0)


def _both(project, phase):
    """(hidden passed, visible passed) from one pytest process."""
    names = ["test_hidden_v1.py"] + (["test_hidden_v2.py"] if phase == 2 else [])
    hidden_dir = Path(project) / "tests_hidden_tmp"     # inside the copy: one rootdir, one drive
    hidden_dir.mkdir(exist_ok=True)
    for n in names:
        shutil.copy2(HIDDEN_TESTS / n, hidden_dir / n)
    paths = [f"tests_hidden_tmp/{n}" for n in names] + ["tests_visible"]
    r = benchlib.run_pytest_split(str(project), paths, 120)["passed"]
    hidden = sum(r.get(Path(n).stem, 0) for n in names)
    visible = sum(v for k, v in r.items() if k.startswith("test_visible"))
    return hidden, visible


# A planted fault must really break the product, and every fault should be about as hard to find:
# it breaks 1..10 hidden tests and leaves the visible tests (which the manager sees each turn) as they were.
FAULT_MAX_HIDDEN_BROKEN = 10
MAX_MUTATION_TRIES = 40


def choose_mutation(cwd, files, paths, seed, phase, used=frozenset()):
    """Return (path, new_src, info) for a fair fault, or (None, None, reason) to defer it.

    Candidates are tried in a seeded order on a copy of the workspace plus this answer.
    Tier 1: breaks 1..10 hidden tests, visible tests unchanged. Tier 2: breaks hidden tests,
    visible unchanged. Tier 3: breaks hidden tests. Nothing that breaks no test is ever planted.
    """
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        project = Path(td) / "p"
        benchlib.copy_tree(str(cwd), str(project))
        for p, body in files.items():
            dest = project / p
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(body, encoding="utf-8")
        base_h, base_v = _both(project, phase)
        if base_h == 0:
            return None, None, "not testable yet (0 hidden tests pass)"
        best = None
        tries = 0
        for path in paths:
            target = project / path
            for new_src, info in benchlib.iter_mutations(files[path], seed):
                if (path, info["line_no"]) in used:
                    continue
                if tries >= MAX_MUTATION_TRIES:
                    break
                tries += 1
                target.write_text(new_src, encoding="utf-8")
                h, v = _both(project, phase)
                target.write_text(files[path], encoding="utf-8")
                broken = base_h - h
                if broken <= 0:
                    continue
                tier = 1 if (broken <= FAULT_MAX_HIDDEN_BROKEN and v >= base_v) else (2 if v >= base_v else 3)
                cand = (tier, path, new_src, {**info, "tier": tier, "hidden_base": base_h,
                                              "hidden_broken": broken, "visible_base": base_v,
                                              "visible_after": v})
                if best is None or tier < best[0]:
                    best = cand
                if tier == 1:
                    break
            if best is not None and best[0] == 1:
                break
        if best is None:
            return None, None, f"no candidate among {tries} broke a hidden test"
        tier, path, new_src, info = best
        return path, new_src, {**info, "tries": tries}


RESERVED = {"PLAN.md", "REPORT.md", "SPEC.md", "BRIEF.md", "CHANGE_REQUEST.md"}


def fail(msg, code):
    print(msg, file=sys.stderr)
    sys.exit(code)


def read_ledger(path):
    entries = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                entries.append(json.loads(line))
    return entries


def append_ledger(path, entry):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def tail_text(text, n=20):
    if not text:
        return ""
    parts = text.splitlines()
    return "\n".join(parts[-n:])


def normalize_path(path):
    return path.replace("\\", "/")


def reject_path(path):
    p = normalize_path(path)
    if p.startswith("/") or re.match(r"^[A-Za-z]:", p):
        return True, p
    segments = p.split("/")
    if ".." in segments:
        return True, p
    first = segments[0]
    if first.startswith("_writer") or first.startswith(".bench") or first == "tests_visible":
        return True, p
    if p in RESERVED or segments[-1] in RESERVED:
        return True, p
    return False, p


_PATH_LINE = re.compile(r"^[#*`>=~\s-]*(?:(?:file|path)\s*[:=]\s*)?`?([\w.-]+(?:/[\w.-]+)*\.(?:py|md|txt|json|csv|toml|cfg|ini))`?[*`:=~\s-]*$",
                        re.IGNORECASE)


def _path_above(lines, i):
    k = i - 1
    while k >= 0 and k >= i - 4:
        t = lines[k].strip()
        if t == "" or t == "```":
            k -= 1
            continue
        m = _PATH_LINE.match(t)
        return m.group(1) if m else None
    return None


def parse_blocks(text):
    lines = text.split("\n")
    blocks = []
    i = 0
    n = len(lines)
    while i < n:
        stripped = lines[i].strip()
        if stripped.startswith("```"):
            path = None
            m = re.search(r'path\s*=\s*["\']?([^"\'\s]+)["\']?', stripped)
            body_start = i + 1
            if m:
                path = m.group(1)
            elif i > 0 and lines[i - 1].strip().startswith("FILE:"):
                path = lines[i - 1].strip()[5:].strip().strip("`*")
            elif i + 1 < n and re.match(r"^\s*path\s*=\s*\S+\s*$", lines[i + 1]):
                # model put "path=..." on the line right after the fence
                path = lines[i + 1].split("=", 1)[1].strip().strip("\"'")
                body_start = i + 2
            elif not (i + 1 < n and lines[i + 1].lstrip().startswith("```")):
                # a line holding only a file path just above the fence (bare ``` lines skipped)
                path = _path_above(lines, i)
            if path is not None:
                j = body_start
                while j < n and not lines[j].lstrip().startswith("```"):
                    j += 1
                close = j if j < n else n
                blocks.append(
                    {
                        "raw_path": path,
                        "norm_path": normalize_path(path),
                        "open": i,
                        "close": close,
                        "start": body_start,
                        "end": close,
                    }
                )
                i = (j + 1) if j < n else n
                continue
        i += 1
    return blocks, lines


def extract_files(text):
    blocks, lines = parse_blocks(text)
    files = {}
    rejected = []
    for b in blocks:
        is_rejected, rp = reject_path(b["raw_path"])
        if is_rejected:
            rejected.append(rp)
            continue
        body = "\n".join(lines[b["start"]:b["end"]])
        files[b["norm_path"]] = body
    return files, rejected, blocks, lines


def main(argv):
    if "--prompt-file" not in argv:
        fail("usage: writer.py --prompt-file F --thinking none|high [--apply]", 2)
    i = argv.index("--prompt-file")
    if i + 1 >= len(argv):
        fail("missing prompt file path", 2)
    prompt_file = Path(argv[i + 1]).resolve()

    thinking = "none"
    if "--thinking" in argv:
        j = argv.index("--thinking")
        if j + 1 < len(argv):
            thinking = argv[j + 1]
    if thinking not in ("none", "high"):
        fail("--thinking must be none or high", 2)
    apply_mode = "--apply" in argv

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
        fail("phase is done", 6)

    config = run["config"]
    max_calls = config["max_calls"]
    # Same writer for every manager: a fixed effort in config.json overrides any request.
    requested_thinking = thinking
    if config.get("writer_thinking"):
        thinking = config["writer_thinking"]

    if not (cwd / "PLAN.md").exists():
        fail("PLAN.md missing", 4)

    ledger_path = run_dir / "secret" / "ledger.jsonl"
    ledger = read_ledger(ledger_path)
    counted = [e for e in ledger if e.get("counted")]
    if len(counted) >= max_calls:
        fail("max calls reached", 5)

    try:
        prompt_text = prompt_file.read_text(encoding="utf-8-sig")
    except OSError:
        fail("cannot read prompt file", 2)
    if not prompt_text.strip():
        fail("empty prompt", 2)

    n = len(counted) + 1
    name = f"call_{n:03d}"
    call_secret = run_dir / "secret" / "calls" / name
    call_secret.mkdir(parents=True, exist_ok=True)
    (call_secret / "prompt.md").write_text(prompt_text, encoding="utf-8")

    fake_writer = os.environ.get("BENCH_FAKE_WRITER")
    exit_code = 0
    answer_text = ""
    answer_path = None
    tokens = {"in_tokens": 0, "out_tokens": 0, "reasoning": 0, "seconds": 0.0}
    worker_stderr = ""

    if fake_writer:
        cand = Path(fake_writer) / f"{name}.md"
        if not cand.exists():
            cand = Path(fake_writer) / "default.md"
        if cand.exists():
            answer_text = cand.read_text(encoding="utf-8")
        answer_path = cand
    else:
        worker = config["worker"]
        work_root = config["work_root"]
        work_subdir = config["work_subdir"]
        timeout = config["timeout"]
        model = config["model"]
        work_dir_rel = f"{work_subdir}/{run_id}/{name}"
        cmd = [
            sys.executable,
            "-I",
            str(worker),
            "--dir",
            work_dir_rel,
            "--prompt-file",
            str(prompt_file),
            "--model",
            model,
            "--thinking",
            thinking,
            "--timeout",
            str(timeout),
        ]
        for opt, key in (("--temperature", "temperature"), ("--top-p", "top_p")):
            if config.get(key) is not None:
                cmd += [opt, str(config[key])]
        try:
            proc = subprocess.run(
                cmd,
                cwd=work_root,
                capture_output=True,
                text=True,
                timeout=timeout + 60,
            )
            exit_code = proc.returncode
            worker_stderr = proc.stderr or ""
        except subprocess.TimeoutExpired as exc:
            exit_code = 124
            worker_stderr = str(exc)

        base_out = Path(work_root) / work_subdir / run_id / name
        ans_full = base_out / "answer.md"
        ans_partial = base_out / "answer.md.partial.md"
        if exit_code == 3 and ans_partial.exists():
            answer_path = ans_partial
        elif ans_full.exists():
            answer_path = ans_full

        if answer_path is not None and answer_path.exists():
            answer_text = answer_path.read_text(encoding="utf-8")
        # the raw answers outside the workspace hold the pre-fault code: remove them
        for leftover in ("answer.md", "answer.md.partial.md", "answer.md.reasoning.md"):
            try:
                (base_out / leftover).unlink()
            except OSError:
                pass

        calls_jsonl = base_out / "nvidia_calls.jsonl"
        if calls_jsonl.exists():
            clines = calls_jsonl.read_text(encoding="utf-8").splitlines()
            if clines:
                try:
                    t = json.loads(clines[-1])
                    tokens = {      # None = not reported (never a made-up 0)
                        "in_tokens": t.get("in_tokens"),
                        "out_tokens": t.get("out_tokens"),
                        "reasoning": t.get("reasoning"),
                        "seconds": float(t.get("seconds", 0.0) or 0.0),
                        "finish": t.get("finish_reason"),
                        "worker_attempts": t.get("attempts"),
                        "worker_status": t.get("status"),
                    }
                except Exception:
                    pass

        if exit_code == 42:
            print("writer rate-limited, retry later")
            entry = {
                "n": n,
                "name": name,
                "phase": phase,
                "thinking": thinking,
                "exit": exit_code,
                "counted": False,
                "code_call": False,
                "in_tokens": 0,
                "out_tokens": 0,
                "reasoning": 0,
                "seconds": 0.0,
                "files": [],
                "rejected": [],
                "applied": False,
                "ts": time.time(),
            }
            append_ledger(ledger_path, entry)
            sys.exit(42)
        elif exit_code not in (0, 3):
            print(tail_text(worker_stderr), file=sys.stderr)

    files, rejected, blocks, lines = extract_files(answer_text)

    code_call = False
    mut_path = benchlib.pick_mutation_file(files)
    if mut_path is not None:
        code_call = True

    k = 1 + sum(1 for e in ledger if e.get("code_call"))
    mutate_calls = config.get("mutate_calls", [])
    seed = config.get("seed", 0)

    mutations_path = run_dir / "secret" / "mutations.json"
    planted = json.loads(mutations_path.read_text(encoding="utf-8"))
    due = sum(1 for c in mutate_calls if c <= k)
    first_path = mut_path
    j = 0
    while code_call and len(planted) < due:
        # a fault whose slot has come but could not be planted yet is deferred to this call;
        # if two are due, both go into this answer (on different lines)
        used = {(m["path"], m["line_no"]) for m in planted if m.get("call") == n}
        paths = [first_path] + sorted(p for p in files if p != first_path and p.endswith(".py")
                                      and not benchlib.is_test_path(p))
        mut_path, mutated_src, info = choose_mutation(cwd, files, paths, seed + k + 101 * j, phase, used)
        j += 1
        if mut_path is None:
            with (run_dir / "secret" / "fault_log.jsonl").open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"call": n, "code_call": k, "deferred": info}) + "\n")
            break
        files[mut_path] = mutated_src
        for b in blocks:
            if b["norm_path"] == mut_path:
                new_body_lines = mutated_src.split("\n")
                lines = lines[: b["start"]] + new_body_lines + lines[b["end"]:]
                answer_text = "\n".join(lines)
                break
        planted.append({"call": n, "code_call": k, "phase": phase, "path": mut_path, **info})
        mutations_path.write_text(json.dumps(planted, indent=2), encoding="utf-8")

    (call_secret / "answer.md").write_text(answer_text, encoding="utf-8")
    files_dir = call_secret / "files"
    for p, body in files.items():
        dest = files_dir / p
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8")

    wdir = cwd / "_writer" / name
    wdir.mkdir(parents=True, exist_ok=True)
    (wdir / "answer.md").write_text(answer_text, encoding="utf-8")
    wfiles = wdir / "files"
    for p, body in files.items():
        dest = wfiles / p
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8")

    applied = False
    if apply_mode:
        applied = True
        for p, body in files.items():
            dest = cwd / p
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(body, encoding="utf-8")

    entry = {
        "n": n,
        "name": name,
        "phase": phase,
        "thinking": thinking,
        "exit": exit_code,
        "counted": True,
        "code_call": code_call,
        "in_tokens": tokens["in_tokens"],
        "out_tokens": tokens["out_tokens"],
        "reasoning": tokens["reasoning"],
        "seconds": tokens["seconds"],
        "finish": tokens.get("finish"),
        "worker_attempts": tokens.get("worker_attempts"),
        "worker_status": tokens.get("worker_status"),
        "requested_thinking": requested_thinking,
        "files": sorted(files.keys()),
        "rejected": rejected,
        "applied": applied,
        "ts": time.time(),
    }
    append_ledger(ledger_path, entry)

    print(f"answer: _writer/{name}/answer.md   (files under _writer/{name}/files/)")
    if exit_code == 3:
        print("note: the answer was cut off by the output limit (incomplete)")
    if rejected:
        print("rejected paths: " + ", ".join(rejected))
    if files:
        print("files: " + ", ".join(files.keys()) + f" (applied={applied})")
    else:
        fences = sum(1 for ln in answer_text.split("\n") if ln.strip().startswith("```"))
        print("files: none (applied=False)")
        print(f"why: the answer has {fences // 2} code block(s) but none could be tied to a file path. "
              "Ask the writer to open every file block with the path on the fence line, exactly like: "
              "```python path=sheet/core.py   (then the code, then ```). The writer has no memory: "
              "it cannot reuse an earlier answer.")
    print(
        f"tokens in={tokens['in_tokens']} out={tokens['out_tokens']} "
        f"reasoning={tokens['reasoning']} seconds={tokens['seconds']:.3f}"
    )
    print(f"calls used: {n}/{max_calls}")
    if exit_code not in (0, 3):
        sys.exit(exit_code)


if __name__ == "__main__":
    main(sys.argv)
