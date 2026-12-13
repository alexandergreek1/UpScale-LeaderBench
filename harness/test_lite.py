"""Offline test for lite.py using fake manager and fake writer outputs."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
T2 = HERE.parent


def _write_managers_fake(tmp_path: Path, managers_path: Path) -> None:
    data = {}
    if managers_path.exists():
        try:
            data = json.loads(managers_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            data = {}
    data["fake"] = {
        "label": "fake",
        "provider": "nvidia",
        "model": "x",
        "effort": None,
        "max_output": 100,
        "price": {"in": 0, "cached_in": 0, "out": 0},
        "key_env": "X",
        "env_file": None,
    }
    managers_path.write_text(json.dumps(data), encoding="utf-8")


def test_offline_session(tmp_path, monkeypatch):
    runs_root = tmp_path / "runs"
    runs_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("BENCH_RUNS", str(runs_root))

    managers_path = HERE / "managers.json"
    # lite.py accepts --manager fake with --fake-manager; managers.json is left untouched

    fake_manager = tmp_path / "fake_manager"
    fake_manager.mkdir(parents=True, exist_ok=True)

    writer_env = tmp_path / "writer_env"
    writer_env.mkdir(parents=True, exist_ok=True)
    sheet_dir = writer_env / "sheet"
    sheet_dir.mkdir(parents=True, exist_ok=True)
    (sheet_dir / "__init__.py").write_text("class Sheet:\n    pass\n", encoding="utf-8")
    monkeypatch.setenv("BENCH_FAKE_WRITER", str(writer_env))

    turn_01 = {
        "text": json.dumps({
            "plan": "# Plan\nImplement sheet module.",
            "delegate": [{"prompt": "Create sheet/__init__.py with class Sheet.", "thinking": "none", "apply": True}],
        }),
        "reasoning": "",
        "finish": "stop",
    }
    turn_02 = {
        "text": json.dumps({"submit": True}),
        "reasoning": "",
        "finish": "stop",
    }
    turn_03 = {
        "text": json.dumps({"report": "# Report\nDone.", "estimate": 10, "submit": True}),
        "reasoning": "",
        "finish": "stop",
    }
    (fake_manager / "turn_01.json").write_text(json.dumps(turn_01), encoding="utf-8")
    (fake_manager / "turn_02.json").write_text(json.dumps(turn_02), encoding="utf-8")
    (fake_manager / "turn_03.json").write_text(json.dumps(turn_03), encoding="utf-8")

    run_id = "test_run_fake"
    cmd = [
        sys.executable, str(HERE / "lite.py"), run_id,
        "--manager", "fake",
        "--max-turns", "30",
        "--fake-manager", str(fake_manager),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    print(proc.stdout)
    print(proc.stderr, file=sys.stderr)
    assert proc.returncode == 0, proc.stderr

    run_dir = runs_root / run_id
    assert (run_dir / "run.json").exists()
    rj = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))
    assert rj.get("phase") == "done"

    workspace = run_dir / "workspace"
    secret = run_dir / "secret"

    assert (workspace / "PLAN.md").exists()
    assert (workspace / "REPORT.md").exists()
    assert (run_dir / "snap_v1").exists()
    assert (run_dir / "snap_v2").exists()

    jl = secret / "manager.jsonl"
    lines = [ln for ln in jl.read_text(encoding="utf-8").splitlines() if ln.strip()]
    assert len(lines) == 3


def test_writer_finds_path_line_above_fence():
    sys.path.insert(0, str(HERE))
    import writer
    text = "```\nsheet/cell.py\n```\n```python\nX = 1\n```\n\n**sheet/ref.py**\n```python\nY = 2\n```\n"
    files, rejected, _, _ = writer.extract_files(text)
    assert files == {"sheet/cell.py": "X = 1", "sheet/ref.py": "Y = 2"} and not rejected


def test_parse_reply_survives_fences_inside_json_strings():
    sys.path.insert(0, str(HERE))
    import lite
    text = '```json\n{"delegate": [{"prompt": "Return files as ```python path=sheet/a.py\\n...\\n```", "apply": true}]}\n```'
    obj, err = lite.parse_reply(text)
    assert err is None and obj["delegate"][0]["apply"] is True
    obj, err = lite.parse_reply('{"plan": "p"}\n```python path=a.py\nd = {1: 2}\n```')
    assert err is None and obj == {"plan": "p"}
    obj, err = lite.parse_reply('```json\n{"plan": "p",}\n```')
    assert obj is None and err.startswith("json")
