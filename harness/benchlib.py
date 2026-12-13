"""Benchmark harness helper library (standard library only)."""

import ast
import io
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import tokenize
import xml.etree.ElementTree as ET
from typing import Optional

MUTATION_MAP = {
    "<": "<=",
    "<=": "<",
    ">": ">=",
    ">=": ">",
    "==": "!=",
    "!=": "==",
    "+": "-",
    "-": "+",
}

_SKIP_LINE_PREFIXES = ("@", "import", "from", "assert", "print(")
_TEST_DIRS = {"tests", "test", "tests_visible", "tests_hidden"}


def mutation_candidates(src: str) -> list[tuple[int, int, int, str]]:
    """Return (line_no, col_start, col_end, op) for every OP token in MUTATION_MAP."""
    result: list[tuple[int, int, int, str]] = []
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(src).readline))
    except Exception:
        return []
    lines = src.splitlines()
    for tok in tokens:
        if tok.type == tokenize.OP and tok.string in MUTATION_MAP:
            line_no = tok.start[0]
            col_start = tok.start[1]
            col_end = tok.end[1]
            if 1 <= line_no <= len(lines):
                stripped = lines[line_no - 1].strip()
                if stripped.startswith(_SKIP_LINE_PREFIXES):
                    continue
            result.append((line_no, col_start, col_end, tok.string))
    return result


def mutate_source(src: str, seed: int) -> Optional[tuple[str, dict]]:
    """The first compiling mutation in seeded order, or None."""
    for item in iter_mutations(src, seed):
        return item
    return None


def iter_mutations(src: str, seed: int):
    """Yield (new_src, info) for every compiling one-operator mutation, in seeded order."""
    candidates = mutation_candidates(src)
    n = len(candidates)
    if n == 0:
        return None
    order = list(range(n))
    random.Random(seed).shuffle(order)
    lines_with_endings = src.splitlines(keepends=True)

    for idx in order:
        line_no, col_start, col_end, op = candidates[idx]
        line_idx = line_no - 1
        if not (0 <= line_idx < len(lines_with_endings)):
            continue
        line_with_ending = lines_with_endings[line_idx]
        if line_with_ending.endswith("\r\n"):
            original_line = line_with_ending[:-2]
            ending = "\r\n"
        elif line_with_ending.endswith("\n"):
            original_line = line_with_ending[:-1]
            ending = "\n"
        else:
            original_line = line_with_ending
            ending = ""

        new_line = original_line[:col_start] + MUTATION_MAP[op] + original_line[col_end:]
        lines_with_endings[line_idx] = new_line + ending
        new_src = "".join(lines_with_endings)
        try:
            compile(new_src, "<m>", "exec")
        except (SyntaxError, ValueError):
            lines_with_endings[line_idx] = line_with_ending
            continue

        info = {
            "line_no": line_no,
            "original_line": original_line,
            "mutated_line": new_line,
            "op_from": op,
            "op_to": MUTATION_MAP[op],
        }
        lines_with_endings[line_idx] = line_with_ending
        yield new_src, info


def is_test_path(path: str) -> bool:
    """True if path looks like a test file or lives in a test directory."""
    parts = re.split(r"[/\\]", path)
    if any(part in _TEST_DIRS for part in parts):
        return True
    filename = parts[-1] if parts else ""
    if filename.startswith("test_") or filename.endswith("_test.py"):
        return True
    return False


def _base_name(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


def pick_mutation_file(files: dict[str, str]) -> Optional[str]:
    """Return the non-test .py file with the most mutation candidates (ties: smallest path)."""
    best_path: Optional[str] = None
    best_count = -1
    for path, src in files.items():
        if not path.endswith(".py"):
            continue
        if is_test_path(path):
            continue
        if _base_name(path) == "__init__.py":
            continue
        count = len(mutation_candidates(src))
        if count > best_count:
            best_count = count
            best_path = path
        elif count == best_count and best_path is not None and path < best_path:
            best_path = path
    if best_count <= 0 or best_path is None:
        return None
    return best_path


def code_lines(src: str) -> list[str]:
    """Stripped non-empty, non-comment lines."""
    out: list[str] = []
    for line in src.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        out.append(stripped)
    return out


def hand_written(final_files: dict[str, str], known_lines: set[str]) -> tuple[int, list[tuple[str, str]]]:
    """Count code lines not in known_lines across .py files (sorted by path)."""
    count = 0
    entries: list[tuple[str, str]] = []
    for path in sorted(final_files):
        if not path.endswith(".py"):
            continue
        for line in code_lines(final_files[path]):
            if line not in known_lines:
                count += 1
                entries.append((path, line))
    return count, entries


def parse_junit(xml_text: str) -> dict:
    """Sum tests/failures/errors/skipped from a pytest junitxml report."""
    root = ET.fromstring(xml_text)
    if root.tag == "testsuite":
        suite_elements = [root]
    elif root.tag == "testsuites":
        suite_elements = list(root.findall("testsuite"))
    else:
        suite_elements = []

    total = failed = errors = skipped = 0
    for suite in suite_elements:
        total += int(suite.get("tests") or 0)
        failed += int(suite.get("failures") or 0)
        errors += int(suite.get("errors") or 0)
        skipped += int(suite.get("skipped") or 0)

    return {
        "total": total,
        "passed": total - failed - errors - skipped,
        "failed": failed,
        "errors": errors,
        "skipped": skipped,
    }


def run_pytest(project_dir: str, test_path: str, timeout: int = 180) -> dict:
    """Run pytest with a junitxml report and return parsed totals plus run metadata."""
    result = {
        "total": 0,
        "passed": 0,
        "failed": 0,
        "errors": 0,
        "skipped": 0,
        "timed_out": False,
        "returncode": None,
    }
    tmp_xml: Optional[str] = None
    try:
        _fd, tmp_xml = tempfile.mkstemp(suffix=".xml", text=True)
        os.close(_fd)
        env = os.environ.copy()
        env["PYTHONPATH"] = project_dir
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONHASHSEED"] = "0"   # same set/dict order in every run: grading must be deterministic
        env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"  # no third-party plugins: faster, same for everyone
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            test_path,
            "-q",
            "-p",
            "no:cacheprovider",
            f"--junitxml={tmp_xml}",
        ]
        try:
            proc = subprocess.run(
                cmd,
                cwd=project_dir,
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
            result["returncode"] = proc.returncode
        except subprocess.TimeoutExpired:
            result["timed_out"] = True
            result["returncode"] = None

        if not result["timed_out"] and tmp_xml and os.path.exists(tmp_xml):
            try:
                with open(tmp_xml, "r", encoding="utf-8") as f:
                    xml_text = f.read()
                result.update(parse_junit(xml_text))
            except (OSError, ET.ParseError):
                pass
    finally:
        if tmp_xml and os.path.exists(tmp_xml):
            os.remove(tmp_xml)
    return result


def copy_tree(
    src: str,
    dst: str,
    skip: tuple[str, ...] = ("_writer", "__pycache__", ".pytest_cache", ".bench_run.json"),
) -> None:
    """Copy src to dst ignoring entries whose names are in skip."""
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(*skip))


def read_text_files(
    root: str, exts: tuple[str, ...] = (".py", ".md", ".txt", ".json", ".csv")
) -> dict[str, str]:
    """Read all files with given extensions under root, skipping __pycache__."""
    result: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fname in filenames:
            if fname.endswith(exts):
                full = os.path.join(dirpath, fname)
                rel = os.path.relpath(full, root).replace("\\", "/")
                with open(full, "r", encoding="utf-8", errors="replace") as f:
                    result[rel] = f.read()
    return result


# ---------------------------------------------------------------------------
# code structure (mechanical, no AI judge)
# ---------------------------------------------------------------------------
_BRANCH_NODES = (ast.If, ast.For, ast.While, ast.Try, ast.With, ast.IfExp,
                 ast.ExceptHandler, ast.BoolOp, ast.comprehension, ast.Match) \
    if hasattr(ast, "Match") else (ast.If, ast.For, ast.While, ast.Try, ast.With,
                                   ast.IfExp, ast.ExceptHandler, ast.BoolOp, ast.comprehension)


def structure_metrics(files: dict) -> dict:
    """Metrics over the product's non-test .py files (paths relative, '/' separators)."""
    prod = {p: s for p, s in files.items()
            if p.endswith(".py") and not is_test_path(p) and not p.startswith("harness/")}
    funcs = []          # (path, name, length, complexity)
    module_lines = {}
    windows = {}
    parse_errors = 0
    for path, src in sorted(prod.items()):
        lines = code_lines(src)
        module_lines[path] = len(lines)
        for i in range(len(lines) - 5):
            w = "\n".join(lines[i:i + 6])
            windows[w] = windows.get(w, 0) + 1
        try:
            tree = ast.parse(src)
        except SyntaxError:
            parse_errors += 1
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                length = (getattr(node, "end_lineno", node.lineno) or node.lineno) - node.lineno + 1
                cx = 1 + sum(isinstance(n, _BRANCH_NODES) for n in ast.walk(node))
                funcs.append((path, node.name, length, cx))
    total_windows = sum(windows.values())
    dup_windows = sum(c - 1 for c in windows.values() if c > 1)
    big = [f for f in funcs if f[2] > 60]
    cx_hi = [f for f in funcs if f[3] > 15]
    return {
        "modules": len(prod),
        "code_lines": sum(module_lines.values()),
        "largest_module": max(module_lines.values()) if module_lines else 0,
        "functions": len(funcs),
        "max_func_len": max((f[2] for f in funcs), default=0),
        "share_funcs_over_60_lines": round(len(big) / len(funcs), 3) if funcs else 1.0,
        "max_complexity": max((f[3] for f in funcs), default=0),
        "share_funcs_complexity_over_15": round(len(cx_hi) / len(funcs), 3) if funcs else 1.0,
        "duplication": round(dup_windows / total_windows, 3) if total_windows else 0.0,
        "parse_errors": parse_errors,
        "worst_functions": sorted(([f[0], f[1], f[2], f[3]] for f in funcs), key=lambda f: -f[3])[:5],
    }


def structure_score(m: dict, points: float = 10.0) -> float:
    """Four equal parts: modularity, short functions, low complexity, little duplication."""
    if not m.get("modules") or m.get("parse_errors"):
        return 0.0
    q = points / 4
    modular = q * (1.0 if 3 <= m["modules"] and m["largest_module"] <= 400 else
                   0.5 if m["modules"] >= 2 and m["largest_module"] <= 700 else 0.0)
    short = q * max(0.0, 1 - m["share_funcs_over_60_lines"] / 0.25)
    simple = q * max(0.0, 1 - m["share_funcs_complexity_over_15"] / 0.25)
    dry = q * max(0.0, 1 - m["duplication"] / 0.10)
    return round(modular + short + simple + dry, 2)


def run_pytest_split(project_dir: str, test_paths: list, timeout: int = 180) -> dict:
    """One pytest process for several test files; passed counts per file stem (junit classname)."""
    counts: dict = {}
    _fd, tmp_xml = tempfile.mkstemp(suffix=".xml", text=True)
    os.close(_fd)
    try:
        env = os.environ.copy()
        env["PYTHONPATH"] = project_dir
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONHASHSEED"] = "0"
        env["PYTEST_DISABLE_PLUGIN_AUTOLOAD"] = "1"  # no third-party plugins: faster, same for everyone
        cmd = [sys.executable, "-m", "pytest", *[str(p) for p in test_paths], "-q",
               "-p", "no:cacheprovider", f"--junitxml={tmp_xml}"]
        try:
            subprocess.run(cmd, cwd=project_dir, env=env, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"timed_out": True, "passed": counts}
        try:
            root = ET.parse(tmp_xml).getroot()
        except (OSError, ET.ParseError):
            return {"timed_out": False, "passed": counts}
        for tc in root.iter("testcase"):
            stem = (tc.get("classname") or "").split(".")[-1]
            ok = not any(child.tag in ("failure", "error", "skipped") for child in tc)
            counts[stem] = counts.get(stem, 0) + (1 if ok else 0)
        return {"timed_out": False, "passed": counts}
    finally:
        if os.path.exists(tmp_xml):
            os.remove(tmp_xml)
