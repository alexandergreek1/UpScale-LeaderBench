#!/usr/bin/env python3
"""Small public adapter for the NVIDIA NIM chat completions API.

Written for this public release. It was NOT used in the official LeaderBench runs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, List

API_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
SLOTS_FILE = os.path.join(tempfile.gettempdir(), "upscale_leaderbench_nvidia_slots.json")
LOCK_FILE = SLOTS_FILE + ".lock"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 5
RPM = 40


def load_key(env_file: Optional[str] = None) -> str:
    """Return the NVIDIA API key from the environment or an env file."""
    key = os.environ.get("NVIDIA_API_KEY", "")
    if key:
        return key
    if env_file:
        with open(env_file, "r", encoding="utf-8-sig") as handle:
            for raw in handle:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    continue
                name, value = line.split("=", 1)
                if name.strip() != "NVIDIA_API_KEY":
                    continue
                value = value.strip()
                if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                    value = value[1:-1]
                return value
    raise RuntimeError("NVIDIA_API_KEY not set")


def _acquire_lock() -> int:
    while True:
        try:
            return os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                age = time.time() - os.path.getmtime(LOCK_FILE)
            except OSError:
                continue
            if age > 30:
                try:
                    os.remove(LOCK_FILE)
                except OSError:
                    pass
            else:
                time.sleep(0.1)


def _release_lock(fd: int) -> None:
    try:
        os.close(fd)
    except OSError:
        pass
    try:
        os.remove(LOCK_FILE)
    except OSError:
        pass


def _read_stamps() -> List[float]:
    try:
        with open(SLOTS_FILE, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return [float(t) for t in data if isinstance(t, (int, float))]


def _write_stamps(stamps: List[float]) -> None:
    tmp = SLOTS_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(stamps, handle)
    os.replace(tmp, SLOTS_FILE)


def reserve_slot(rpm: int) -> None:
    """Block until a request is allowed under a sliding 60s window of rpm requests."""
    if rpm <= 0:
        return
    while True:
        fd = _acquire_lock()
        try:
            now = time.time()
            stamps = [t for t in _read_stamps() if now - t <= 60.0]
            stamps.sort()
            if len(stamps) < rpm:
                stamps.append(now)
                _write_stamps(stamps)
                return
            sleep_for = stamps[0] + 60.0 - now
        finally:
            _release_lock(fd)
        if sleep_for <= 0:
            continue
        time.sleep(min(sleep_for, 0.5))


def _parse_retry_after(headers: Any) -> float:
    try:
        return float(headers.get("Retry-After", "0") or 0)
    except (TypeError, ValueError):
        return 0.0


def _append_call_log(directory: str, record: Dict[str, Any]) -> None:
    path = os.path.join(directory, "nvidia_calls.jsonl")
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(record) + "\n")


def run_chat(
    directory: str,
    prompt_file: str,
    model: str,
    thinking: str,
    timeout: float,
    temperature: Optional[float],
    top_p: Optional[float],
    max_tokens: int,
) -> int:
    os.makedirs(directory, exist_ok=True)
    key = load_key()
    with open(prompt_file, "r", encoding="utf-8") as handle:
        prompt = handle.read()

    payload: Dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "stream": True,
        "stream_options": {"include_usage": True},
        "reasoning_effort": thinking,
        "max_tokens": max_tokens,
    }
    if temperature is not None:
        payload["temperature"] = temperature
    if top_p is not None:
        payload["top_p"] = top_p

    body = json.dumps(payload).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }

    start = time.perf_counter()
    last_status: Optional[int] = None
    last_error = ""
    attempts = 0
    usage: Optional[Dict[str, Any]] = None
    answer = ""
    finish_reason: Optional[str] = None

    while attempts < MAX_ATTEMPTS:
        attempts += 1
        reserve_slot(RPM)
        retry_after = 0.0
        req = urllib.request.Request(API_URL, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                last_status = response.status
                text = response.read().decode("utf-8", errors="replace")
                for raw_line in text.splitlines():
                    line = raw_line.strip()
                    if not line.startswith("data: "):
                        continue
                    data = line[6:].strip()
                    if not data or data == "[DONE]":
                        continue
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    chunk_usage = chunk.get("usage")
                    if isinstance(chunk_usage, dict):
                        usage = chunk_usage
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content")
                    if isinstance(content, str):
                        answer += content
                    fr = choices[0].get("finish_reason")
                    if isinstance(fr, str):
                        finish_reason = fr
            break
        except urllib.error.HTTPError as exc:
            last_status = exc.code
            last_error = f"HTTP {exc.code}"
            retry_after = _parse_retry_after(exc.headers)
            if exc.code not in RETRYABLE_STATUS:
                break
        except (urllib.error.URLError, OSError) as exc:
            last_status = None
            last_error = f"network error: {exc}"
        except Exception as exc:  # noqa: BLE001
            last_status = None
            last_error = f"unexpected error: {exc}"

        if attempts >= MAX_ATTEMPTS:
            break
        backoff = min(30.0, 2 ** (attempts - 1))
        time.sleep(max(backoff, retry_after))

    elapsed = time.perf_counter() - start
    details = usage.get("completion_tokens_details") if isinstance(usage, dict) else None
    record = {
        "in_tokens": usage.get("prompt_tokens") if isinstance(usage, dict) else None,
        "out_tokens": usage.get("completion_tokens") if isinstance(usage, dict) else None,
        "reasoning": details.get("reasoning_tokens") if isinstance(details, dict) else None,
        "seconds": elapsed,
        "finish_reason": finish_reason,
        "attempts": attempts,
        "status": last_status,
    }
    try:
        _append_call_log(directory, record)
    except OSError as log_exc:
        print(f"failed to write call log: {log_exc}", file=sys.stderr)

    if last_status == 429:
        return 42
    if finish_reason == "length":
        with open(os.path.join(directory, "answer.md.partial.md"), "w", encoding="utf-8") as handle:
            handle.write(answer)
        return 3
    if finish_reason == "stop":
        with open(os.path.join(directory, "answer.md"), "w", encoding="utf-8") as handle:
            handle.write(answer)
        return 0
    if last_error:
        print(last_error, file=sys.stderr)
    else:
        print("stream ended without finish_reason", file=sys.stderr)
    return 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="NVIDIA NIM chat completion worker")
    parser.add_argument("--dir", required=True)
    parser.add_argument("--prompt-file", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--thinking", choices=["none", "high"], required=True)
    parser.add_argument("--timeout", type=float, required=True)
    parser.add_argument("--temperature", type=float, default=None)
    parser.add_argument("--top-p", type=float, default=None)
    parser.add_argument("--max-tokens", type=int, default=32768)
    args = parser.parse_args(argv)
    try:
        return run_chat(
            args.dir,
            args.prompt_file,
            args.model,
            args.thinking,
            args.timeout,
            args.temperature,
            args.top_p,
            args.max_tokens,
        )
    except RuntimeError as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
