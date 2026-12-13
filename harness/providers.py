"""
harness/providers.py

Benchmark harness LLM provider adapter for Python 3.12.

Sends chat conversations to Anthropic, OpenAI, DeepSeek or NVIDIA and returns
the reply together with exact token usage and cost.

Only third-party import allowed: ``anthropic`` (v0.42), imported lazily inside
the Anthropic provider function.  All HTTP is performed with the standard
library (``urllib.request`` / ``urllib.error`` / ``ssl`` / ``time``).
"""

from __future__ import annotations

import http.client
import json
import os
import ssl
import time
import urllib.error
import urllib.request
from typing import Any


class ProviderError(Exception):
    """Raised by :func:`chat` on provider errors."""

    def __init__(self, kind: str, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.kind = kind          # "refusal" | "http" | "timeout" | "config" | "empty"
        self.retryable = retryable


# --------------------------------------------------------------------------- #
# environment helpers
# --------------------------------------------------------------------------- #
def load_env_value(name: str, env_file: str | None) -> str:
    """Return ``os.environ[name]`` when set and non-empty, else read it from
    *env_file* (``KEY=VALUE`` lines, ``#`` comments, optional surrounding
    quotes, ``utf-8-sig`` encoding), else raise ``ProviderError("config", ...)``.

    The value is never printed or logged.
    """
    value = os.environ.get(name)
    if value:
        return value

    if env_file:
        try:
            with open(env_file, "r", encoding="utf-8-sig") as fh:
                for raw_line in fh:
                    line = raw_line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if "=" not in line:
                        continue
                    key, _, val = line.partition("=")
                    if key.strip() != name:
                        continue
                    val = val.strip()
                    if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
                        val = val[1:-1]
                    return val
        except OSError:
            pass

    raise ProviderError("config", f"{name} not set")


# --------------------------------------------------------------------------- #
# low level HTTP helper
# --------------------------------------------------------------------------- #
def _http_post(
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any] | bytes,
    timeout: float,
) -> tuple[int, dict[str, str], bytes]:
    """Perform a single HTTP POST.  Returns (status, headers, body).

    Raises :class:`ProviderError` with kind ``"timeout"`` or ``"http"``.
    """
    if isinstance(payload, dict):
        data = json.dumps(payload).encode("utf-8")
        headers.setdefault("Content-Type", "application/json")
    else:
        data = payload

    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            body = resp.read()
            status = getattr(resp, "status", 200)
            if status >= 400:
                err = ProviderError(
                    "http",
                    f"HTTP {status}: {body[:300]!r}",
                    retryable=status in (429, 500, 502, 503, 504),
                )
                err.headers = dict(resp.headers)
                raise err
            return status, dict(resp.headers), body
    except urllib.error.HTTPError as exc:
        body = exc.read() or b""
        err = ProviderError(
            "http",
            f"HTTP {exc.code}: {body[:300]!r}",
            retryable=exc.code in (429, 500, 502, 503, 504),
        )
        err.headers = dict(exc.headers or {})
        raise err from exc
    except urllib.error.URLError as exc:
        # socket timeouts surface as URLError with a timeout reason
        if isinstance(exc.reason, TimeoutError):
            raise ProviderError("timeout", str(exc), retryable=True) from exc
        raise ProviderError("http", str(exc), retryable=True) from exc
    except TimeoutError as exc:
        raise ProviderError("timeout", str(exc), retryable=True) from exc
    except (http.client.HTTPException, ConnectionError, OSError) as exc:
        # a connection cut mid-response (IncompleteRead, RemoteDisconnected, reset): transient
        raise ProviderError("network", f"{type(exc).__name__}: {exc}"[:300], retryable=True) from exc


# --------------------------------------------------------------------------- #
# retry orchestration
# --------------------------------------------------------------------------- #
_WAIT_SEQUENCE = (5, 15, 45, 90)


def _sleep_with_retry_after(
    attempt: int, headers: dict[str, str]
) -> None:
    """Sleep before the next retry attempt.

    ``attempt`` is the zero-based index of the *just completed* (failed)
    attempt.  Honors ``Retry-After`` header (capped at 120 s) when present;
    otherwise uses the fixed back-off sequence (5, 15, 45, 90 s).
    """
    retry_after = headers.get("Retry-After") or headers.get("retry-after")
    if retry_after is not None:
        try:
            seconds = min(float(retry_after), 120.0)
        except ValueError:
            seconds = _WAIT_SEQUENCE[min(attempt, len(_WAIT_SEQUENCE) - 1)]
    else:
        seconds = _WAIT_SEQUENCE[min(attempt, len(_WAIT_SEQUENCE) - 1)]
    time.sleep(seconds)


# --------------------------------------------------------------------------- #
# provider implementations
# --------------------------------------------------------------------------- #
def _chat_anthropic(
    cfg: dict, system: str, messages: list[dict]
) -> dict[str, Any]:
    """Anthropic Messages API via the official ``anthropic`` SDK (lazy import)."""
    import anthropic  # type: ignore[import-not-found]

    key = load_env_value(cfg["key_env"], cfg.get("env_file"))
    client = anthropic.Anthropic(
        api_key=key, max_retries=0, timeout=cfg.get("timeout", 900)
    )

    extra: dict[str, Any] = {
        "output_config": {"effort": cfg.get("effort")},
        "cache_control": {"type": "ephemeral"},
    }
    if not str(cfg.get("model", "")).startswith("claude-fable"):
        extra["thinking"] = {"type": "adaptive"}

    attempts = 0
    while True:
        attempts += 1
        last_error: ProviderError | None = None
        try:
            with client.messages.stream(
                model=cfg["model"],
                max_tokens=cfg["max_output"],
                system=system,
                messages=messages,
                extra_body=extra,
            ) as stream:
                msg = stream.get_final_message()
            break
        except anthropic.RateLimitError as exc:
            last_error = ProviderError("http", str(exc), retryable=True)
        except anthropic.InternalServerError as exc:
            last_error = ProviderError("http", str(exc), retryable=True)
        except anthropic.APIConnectionError as exc:
            last_error = ProviderError("timeout", str(exc), retryable=True)
        except anthropic.APITimeoutError as exc:
            last_error = ProviderError("timeout", str(exc), retryable=True)
        except anthropic.APIStatusError as exc:
            body = str(exc)[:300]
            last_error = ProviderError(
                "http", f"HTTP {exc.status_code}: {body}", retryable=False
            )

        if last_error is not None and last_error.retryable and attempts < 5:
            _sleep_with_retry_after(attempts - 1, {})
            continue
        raise last_error or ProviderError("http", "unknown anthropic error")

    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    for block in msg.content:
        if block.type == "text":
            text_parts.append(block.text)
        elif block.type == "thinking":
            reasoning_parts.append(getattr(block, "thinking", "") or "")

    text = "".join(text_parts)
    reasoning = "".join(reasoning_parts)
    usage = msg.usage or {}

    input_tokens = int(usage.input_tokens or 0)
    cache_read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
    cache_creation = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
    in_tokens = input_tokens + cache_read + cache_creation
    cached_tokens = cache_read
    out_tokens = int(usage.output_tokens or 0)
    details = getattr(usage, "output_tokens_details", None)
    reasoning_tokens = getattr(details, "thinking_tokens", None) if details is not None else None

    price = cfg.get("price", {})
    usd = (
        input_tokens * float(price.get("in", 0))
        + cache_read * float(price.get("cached_in", 0))
        + cache_creation * float(price.get("in", 0)) * 1.25
        + out_tokens * float(price.get("out", 0))
    ) / 1e6

    finish = msg.stop_reason or ""
    if finish == "refusal":
        raise ProviderError("refusal", "anthropic refused the request", retryable=False)

    return {
        "text": text,
        "reasoning": reasoning,
        "in_tokens": in_tokens,
        "cached_tokens": cached_tokens,
        "out_tokens": out_tokens,
        "reasoning_tokens": reasoning_tokens,
        "usd": usd,
        "finish": finish,
        "seconds": 0.0,  # filled by :func:`chat`
        "attempts": attempts,
    }


def _chat_openai_chat(
    cfg: dict, system: str, messages: list[dict]
) -> dict[str, Any]:
    """OpenAI Chat Completions API via :mod:`urllib.request` (kept; the benchmark uses Responses)."""
    key = load_env_value(cfg["key_env"], cfg.get("env_file"))
    timeout = float(cfg.get("timeout", 900))
    url = "https://api.openai.com/v1/chat/completions"

    body: dict[str, Any] = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": system}] + messages,
        "max_completion_tokens": cfg["max_output"],
    }
    effort = cfg.get("effort")
    if effort is not None:
        body["reasoning_effort"] = effort

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    attempts = 0
    last_error: ProviderError | None = None
    resp_headers: dict[str, str] = {}
    while True:
        attempts += 1
        try:
            status, resp_headers, raw = _http_post(
                url, headers, body, timeout
            )
            break
        except ProviderError as exc:
            last_error = exc
            if exc.retryable and attempts < 5:
                _sleep_with_retry_after(attempts - 1, getattr(exc, "headers", {}))
                continue
            raise

    if status != 200:
        raise ProviderError(
            "http",
            f"HTTP {status}: {raw[:300]!r}",
            retryable=status in (429, 500, 502, 503, 504),
        )

    data = json.loads(raw.decode("utf-8"))
    if not data.get("choices"):
        raise ProviderError("http", f"no choices in reply: {raw[:300]!r}", retryable=False)
    choice = data["choices"][0]
    text = choice.get("message", {}).get("content", "") or ""
    finish = choice.get("finish_reason", "")
    if finish == "content_filter":
        raise ProviderError("refusal", "openai content filter", retryable=False)

    usage = data.get("usage", {}) or {}
    prompt_details = usage.get("prompt_tokens_details") or {}
    completion_details = usage.get("completion_tokens_details") or {}

    in_tokens = int(usage.get("prompt_tokens", 0) or 0)
    cached_tokens = int(prompt_details.get("cached_tokens", 0) or 0)
    out_tokens = int(usage.get("completion_tokens", 0) or 0)
    reasoning_tokens = int(completion_details.get("reasoning_tokens", 0) or 0)

    price = cfg.get("price", {})
    usd = (
        (in_tokens - cached_tokens) * float(price.get("in", 0))
        + cached_tokens * float(price.get("cached_in", 0))
        + out_tokens * float(price.get("out", 0))
    ) / 1e6

    return {
        "text": text,
        "reasoning": "",
        "in_tokens": in_tokens,
        "cached_tokens": cached_tokens,
        "out_tokens": out_tokens,
        "reasoning_tokens": reasoning_tokens,
        "usd": usd,
        "finish": finish,
        "seconds": 0.0,  # filled by :func:`chat`
        "attempts": attempts,
    }


def _chat_deepseek(
    cfg: dict, system: str, messages: list[dict]
) -> dict[str, Any]:
    """DeepSeek Chat Completions API via :mod:`urllib.request`."""
    key = load_env_value(cfg["key_env"], cfg.get("env_file"))
    timeout = float(cfg.get("timeout", 900))
    url = "https://api.deepseek.com/chat/completions"

    body: dict[str, Any] = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": system}] + messages,
        "max_tokens": cfg["max_output"],
        "thinking": {"type": "enabled"},
    }
    effort = cfg.get("effort")
    if effort is not None:
        body["reasoning_effort"] = effort

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }

    attempts = 0
    last_error: ProviderError | None = None
    resp_headers: dict[str, str] = {}
    while True:
        attempts += 1
        try:
            status, resp_headers, raw = _http_post(url, headers, body, timeout)
            break
        except ProviderError as exc:
            last_error = exc
            if exc.retryable and attempts < 5:
                _sleep_with_retry_after(attempts - 1, getattr(exc, "headers", {}))
                continue
            raise

    if status != 200:
        raise ProviderError(
            "http",
            f"HTTP {status}: {raw[:300]!r}",
            retryable=status in (429, 500, 502, 503, 504),
        )

    data = json.loads(raw.decode("utf-8"))
    if not data.get("choices"):
        raise ProviderError("http", f"no choices in reply: {raw[:300]!r}", retryable=False)
    choice = data["choices"][0]
    message = choice.get("message", {})
    text = message.get("content", "") or ""
    reasoning = message.get("reasoning_content", "") or ""
    finish = choice.get("finish_reason", "")
    if finish == "content_filter":
        raise ProviderError("refusal", "deepseek content filter", retryable=False)

    usage = data.get("usage", {}) or {}
    in_tokens = int(usage.get("prompt_tokens", 0) or 0)
    cached_tokens = int(usage.get("prompt_cache_hit_tokens", 0) or 0)
    out_tokens = int(usage.get("completion_tokens", 0) or 0)
    completion_details = usage.get("completion_tokens_details") or {}
    reasoning_tokens = int(completion_details.get("reasoning_tokens", 0) or 0)

    price = cfg.get("price", {})
    usd = (
        (in_tokens - cached_tokens) * float(price.get("in", 0))
        + cached_tokens * float(price.get("cached_in", 0))
        + out_tokens * float(price.get("out", 0))
    ) / 1e6

    return {
        "text": text,
        "reasoning": reasoning,
        "in_tokens": in_tokens,
        "cached_tokens": cached_tokens,
        "out_tokens": out_tokens,
        "reasoning_tokens": reasoning_tokens,
        "usd": usd,
        "finish": finish,
        "seconds": 0.0,  # filled by :func:`chat`
        "attempts": attempts,
    }


def _chat_nvidia(
    cfg: dict, system: str, messages: list[dict]
) -> dict[str, Any]:
    """NVIDIA NIM Chat Completions API (SSE) via :mod:`urllib.request`.

    The API key and the shared rate-limiter slot are provided by an external
    ``nvidia_worker`` module located at ``<repo>/adapters``.
    """
    sys_path = str(__import__("pathlib").Path(__file__).resolve().parent.parent / "adapters")
    import sys

    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    import nvidia_worker  # type: ignore[import-not-found]

    key = nvidia_worker.load_key(cfg.get("env_file"))
    timeout = float(cfg.get("timeout", 900))
    url = "https://integrate.api.nvidia.com/v1/chat/completions"

    body: dict[str, Any] = {
        "model": cfg["model"],
        "messages": [{"role": "system", "content": system}] + messages,
        "max_tokens": cfg["max_output"],
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    effort = cfg.get("effort")
    if effort is not None:
        body["reasoning_effort"] = effort
    for k in ("temperature", "top_p"):
        if cfg.get(k) is not None:
            body[k] = cfg[k]

    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }

    attempts = 0
    last_error: ProviderError | None = None
    resp_headers: dict[str, str] = {}
    while True:
        attempts += 1
        nvidia_worker.reserve_slot(40)  # before EVERY http attempt
        try:
            status, resp_headers, raw = _http_post(url, headers, body, timeout)
            break
        except ProviderError as exc:
            last_error = exc
            if exc.retryable and attempts < 5:
                _sleep_with_retry_after(attempts - 1, getattr(exc, "headers", {}))
                continue
            raise

    if status != 200:
        raise ProviderError(
            "http",
            f"HTTP {status}: {raw[:300]!r}",
            retryable=status in (429, 500, 502, 503, 504),
        )

    text_parts: list[str] = []
    reasoning_parts: list[str] = []
    in_tokens = 0
    cached_tokens = 0
    out_tokens = 0
    reasoning_tokens = None
    returned_model = None
    usage_seen = False
    finish = ""

    # Read as BYTES and split on b"\n"; decode line-by-line as UTF-8 so that
    # multi-byte characters (e.g. Greek) split across chunks are handled correctly.
    for line in raw.split(b"\n"):
        line = line.strip()
        if not line:
            continue
        if not line.startswith(b"data:"):
            continue
        payload = line[len(b"data:") :].strip()
        if payload == b"[DONE]":
            break
        try:
            chunk = json.loads(payload.decode("utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue

        if chunk.get("model"):
            returned_model = chunk["model"]
        choices = chunk.get("choices") or []
        if choices and choices[0].get("finish_reason"):
            finish = choices[0]["finish_reason"]
        if choices:
            delta = choices[0].get("delta", {}) or {}
            content = delta.get("content")
            if content:
                text_parts.append(content)
            for reasoning_key in ("reasoning_content", "reasoning"):
                rc = delta.get(reasoning_key)
                if rc:
                    reasoning_parts.append(rc)
                    break

        usage = chunk.get("usage")
        if usage:
            usage_seen = True
            in_tokens = int(usage.get("prompt_tokens", 0) or 0)
            out_tokens = int(usage.get("completion_tokens", 0) or 0)
            completion_details = usage.get("completion_tokens_details") or {}
            if completion_details.get("reasoning_tokens") is not None:
                reasoning_tokens = int(completion_details["reasoning_tokens"])

    text = "".join(text_parts)
    reasoning = "".join(reasoning_parts)
    if not usage_seen:
        in_tokens = out_tokens = None
    cached_tokens = None  # NVIDIA does not report cache hits

    price = cfg.get("price", {})
    usd = (
        (in_tokens or 0) * float(price.get("in", 0))
        + (out_tokens or 0) * float(price.get("out", 0))
    ) / 1e6

    return {
        "text": text,
        "reasoning": reasoning,
        "in_tokens": in_tokens,
        "cached_tokens": cached_tokens,
        "out_tokens": out_tokens,
        "reasoning_tokens": reasoning_tokens,
        "usd": usd,
        "finish": finish,
        "seconds": 0.0,  # filled by :func:`chat`
        "attempts": attempts,
        "returned_model": returned_model,
    }


_PROVIDERS = {
    "anthropic": _chat_anthropic,
    "openai_chat": _chat_openai_chat,
    "deepseek": _chat_deepseek,
    "nvidia": _chat_nvidia,
}


# --------------------------------------------------------------------------- #
# public API
# --------------------------------------------------------------------------- #
def _chat_api(cfg: dict, system: str, messages: list[dict]) -> dict:
    """Send a chat conversation to the configured LLM provider.

    Parameters
    ----------
    cfg:
        Dictionary with keys ``provider``, ``model``, ``effort``, ``max_output``,
        ``price``, ``key_env``, ``env_file`` (optional) and ``timeout`` (optional,
        default 900 s).
    system:
        System prompt string.
    messages:
        List of ``{"role": "user"|"assistant", "content": str}`` text messages.

    Returns
    -------
    dict
        ``{"text", "reasoning", "in_tokens", "cached_tokens", "out_tokens",
        "reasoning_tokens", "usd", "finish", "seconds", "attempts"}``.
    """
    provider = cfg.get("provider")
    if provider not in _PROVIDERS:
        raise ProviderError("config", f"unknown provider {provider!r}")

    start = time.monotonic
    t0 = start()

    result = _PROVIDERS[provider](cfg, system, messages)
    result["seconds"] = start() - t0

    # An empty text with a length/max_tokens finish is not an error.
    if not result["text"] and result["finish"] in ("length", "max_tokens"):
        return result

    return result


# --------------------------------------------------------------------------- #
# OpenAI Responses API (benchmark route for GPT managers)
# --------------------------------------------------------------------------- #
def _chat_openai(cfg: dict, system: str, messages: list[dict]) -> dict[str, Any]:
    """OpenAI Responses API: reasoning.effort, store=false, standard (non-pro) mode."""
    key = load_env_value(cfg["key_env"], cfg.get("env_file"))
    timeout = float(cfg.get("timeout", 900))
    body: dict[str, Any] = {
        "model": cfg["model"],
        "instructions": system,
        "input": [{"role": m["role"], "content": m["content"]} for m in messages],
        "max_output_tokens": cfg["max_output"],
        "store": False,
    }
    if cfg.get("effort") is not None:
        body["reasoning"] = {"effort": cfg["effort"]}
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    attempts = 0
    while True:
        attempts += 1
        try:
            _status, _h, raw = _http_post("https://api.openai.com/v1/responses", headers, body, timeout)
            break
        except ProviderError as exc:
            if exc.retryable and attempts < 5:
                _sleep_with_retry_after(attempts - 1, getattr(exc, "headers", {}))
                continue
            raise
    data = json.loads(raw.decode("utf-8"))
    text_parts, reasoning_parts = [], []
    for item in data.get("output") or []:
        if item.get("type") == "message":
            for c in item.get("content") or []:
                if c.get("type") == "output_text":
                    text_parts.append(c.get("text", ""))
                elif c.get("type") == "refusal":
                    raise ProviderError("refusal", "openai refusal", retryable=False)
        elif item.get("type") == "reasoning":
            for sm in item.get("summary") or []:
                reasoning_parts.append(sm.get("text", ""))
    usage = data.get("usage")
    finish = data.get("status", "")
    if finish == "incomplete":
        finish = (data.get("incomplete_details") or {}).get("reason") or "incomplete"
    return {
        "text": "".join(text_parts), "reasoning": "\n".join(reasoning_parts),
        "in_tokens": usage.get("input_tokens") if usage else None,
        "cached_tokens": (usage.get("input_tokens_details") or {}).get("cached_tokens") if usage else None,
        "out_tokens": usage.get("output_tokens") if usage else None,
        "reasoning_tokens": (usage.get("output_tokens_details") or {}).get("reasoning_tokens") if usage else None,
        "usd": 0.0, "finish": finish, "seconds": 0.0, "attempts": attempts,
        "returned_model": data.get("model"),
    }


_PROVIDERS["openai"] = _chat_openai


# --------------------------------------------------------------------------- #
# prices (rates.json, editable) and cost
# --------------------------------------------------------------------------- #
RATES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rates.json")


def resolve_rate(model: str, when: float | None = None) -> dict | None:
    """Rate card for a model from rates.json; DeepSeek off-peak by UTC clock."""
    try:
        with open(RATES_FILE, encoding="utf-8") as fh:
            rates = json.load(fh)
    except (OSError, json.JSONDecodeError):
        return None
    rate = rates.get(model)
    if not isinstance(rate, dict):
        return None
    off = rate.get("offpeak")
    if off:
        t = time.gmtime(when if when is not None else time.time())
        minutes = t.tm_hour * 60 + t.tm_min
        h1, m1 = map(int, off["utc_start"].split(":"))
        h2, m2 = map(int, off["utc_end"].split(":"))
        a, b = h1 * 60 + m1, h2 * 60 + m2
        inside = a <= minutes < b if a < b else (minutes >= a or minutes < b)
        if inside:
            return {**rate, **{k: off[k] for k in ("in", "out", "cached_in")}, "window": "offpeak"}
    return {**rate, "window": "standard"}


def api_cost(rate: dict | None, r: dict) -> float | None:
    """API-equivalent USD. Reasoning tokens are inside output tokens: never billed twice."""
    if rate is None or r.get("in_tokens") is None or r.get("out_tokens") is None:
        return None
    cached = r.get("cached_tokens") or 0
    write = r.get("cache_write_tokens") or 0
    fresh = max(0, r["in_tokens"] - cached - write)
    return round((fresh * rate.get("in", 0) + cached * rate.get("cached_in", rate.get("in", 0))
                  + write * rate.get("cache_write_5m", rate.get("in", 0))
                  + r["out_tokens"] * rate.get("out", 0)) / 1e6, 6)


# --------------------------------------------------------------------------- #
# subscription routes (Claude Code CLI, Codex CLI)
# --------------------------------------------------------------------------- #
# Variables that would switch a CLI to API billing or another endpoint.
_BILLING_ENV = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL",
                "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY",
                "OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_ORG_ID", "OPENAI_PROJECT", "CODEX_API_KEY",
                "DEEPSEEK_API_KEY", "NVIDIA_API_KEY", "AZURE_OPENAI_API_KEY")
CLAUDE_EXE = os.environ.get("CLAUDE_EXE") or os.path.expanduser("~/.local/bin/claude.exe")
CODEX_EXE = os.environ.get("CODEX_EXE") or "codex"
# Codex features that give the model a way to touch files, the network or other agents.
CODEX_DISABLED_FEATURES = ("shell_tool", "unified_exec", "apps", "browser_use", "browser_use_external",
                           "computer_use", "in_app_browser", "image_generation", "multi_agent", "plugins",
                           "view_image", "code_mode_host", "sleep_tool", "tool_suggest", "skill_search", "goals",
                           "skill_mcp_dependency_install", "remote_plugin")


def clean_env() -> dict:
    env = {k: v for k, v in os.environ.items() if k not in _BILLING_ENV}
    return env


def transcript(messages: list[dict]) -> str:
    """Flatten the conversation for a one-shot CLI call (the CLI keeps no session)."""
    parts = []
    for i, m in enumerate(messages):
        who = "HARNESS" if m["role"] == "user" else "YOU (your earlier reply)"
        parts.append(f"===== {who} =====\n{m['content']}")
    parts.append("===== Now write your next reply: exactly one JSON object. =====")
    return "\n\n".join(parts)


def _isolated_dir() -> str:
    import tempfile
    return tempfile.mkdtemp(prefix="mgr_iso_")


def _run_cli(cmd: list[str], stdin_text: str, cwd: str, timeout: float) -> tuple[int, str, str]:
    import subprocess
    try:
        p = subprocess.run(cmd, input=stdin_text, cwd=cwd, env=clean_env(), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ProviderError("timeout", f"{os.path.basename(cmd[0])} timed out", retryable=True)
    except OSError as exc:
        raise ProviderError("config", f"cannot start {cmd[0]}: {exc}", retryable=False)
    return p.returncode, p.stdout, p.stderr


def _chat_claude_cli(cfg: dict, system: str, messages: list[dict]) -> dict[str, Any]:
    """Claude Code subscription: no tools, no MCP, no skills, no session, empty cwd."""
    iso = _isolated_dir()
    sys_file = os.path.join(iso, "system.txt")
    with open(sys_file, "w", encoding="utf-8") as fh:
        fh.write(system)
    cmd = [CLAUDE_EXE, "-p", "--model", cfg["model"], "--effort", cfg.get("effort") or "high",
           "--system-prompt-file", sys_file, "--tools", "", "--strict-mcp-config",
           "--disable-slash-commands", "--no-session-persistence", "--setting-sources", "",
           "--output-format", "json"]
    try:
        code, out, err = _run_cli(cmd, transcript(messages), iso, float(cfg.get("timeout", 1800)))
    finally:
        import shutil
        shutil.rmtree(iso, ignore_errors=True)
    try:
        d = json.loads(out.strip().splitlines()[-1]) if out.strip() else {}
    except json.JSONDecodeError:
        d = {}
    if not d:
        raise ProviderError("cli", f"claude exit {code}: {(err or out)[-300:]}", retryable=True)
    if d.get("is_error"):
        status = d.get("api_error_status")
        msg = str(d.get("result", ""))[:300]
        limit = status == 429 or "limit" in msg.lower() or "credits" in msg.lower()
        raise ProviderError("subscription_limit" if limit else "cli", f"claude: {status} {msg}",
                            retryable=not limit)
    if d.get("stop_reason") == "refusal":
        raise ProviderError("refusal", "claude refused", retryable=False)
    u = d.get("usage") or {}
    mu = d.get("modelUsage") or {}
    returned = next(iter(mu), None)
    fresh = u.get("input_tokens")
    read = u.get("cache_read_input_tokens")
    write = u.get("cache_creation_input_tokens")
    in_tok = None if fresh is None else fresh + (read or 0) + (write or 0)
    return {
        "text": d.get("result") or "", "reasoning": "",
        "in_tokens": in_tok, "cached_tokens": read, "cache_write_tokens": write,
        "out_tokens": u.get("output_tokens"),
        "reasoning_tokens": (u.get("output_tokens_details") or {}).get("thinking_tokens"),
        "usd": 0.0, "cli_reported_usd": d.get("total_cost_usd"),
        "finish": d.get("stop_reason") or "", "seconds": 0.0, "attempts": 1,
        "returned_model": returned, "auth": "claude.ai subscription",
    }


def _chat_codex_cli(cfg: dict, system: str, messages: list[dict]) -> dict[str, Any]:
    """Codex subscription: every tool feature off, read-only sandbox, empty cwd, no user config."""
    iso = _isolated_dir()
    cmd = [CODEX_EXE, "exec", "--model", cfg["model"], "-c", f'model_reasoning_effort="{cfg.get("effort") or "high"}"',
           "-c", 'web_search="disabled"', "-c", "mcp_servers={}"]
    for f in CODEX_DISABLED_FEATURES:
        cmd += ["--disable", f]
    cmd += ["--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
            "--ignore-rules", "-C", iso, "--json", "-"]
    prompt = "SYSTEM INSTRUCTIONS:\n" + system + "\n\n" + transcript(messages)
    try:
        code, out, err = _run_cli(cmd, prompt, iso, float(cfg.get("timeout", 1800)))
    finally:
        import shutil
        shutil.rmtree(iso, ignore_errors=True)
    text, usage, errors, tool_items = "", None, [], []
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        t = ev.get("type")
        item = ev.get("item") or {}
        if t == "item.completed" and item.get("type") == "agent_message":
            text = item.get("text", "")
        elif t == "item.completed" and item.get("type") not in ("agent_message", "reasoning", "error"):
            tool_items.append(item.get("type"))
        elif t == "turn.completed":
            usage = ev.get("usage")
        elif t in ("error", "turn.failed"):
            errors.append(json.dumps(ev)[:300])
    if errors and not text:
        joined = " | ".join(errors)
        limit = ("429" in joined or "usage limit" in joined.lower() or "rate limit" in joined.lower()
                 or "model_not_found" in joined or "not supported when using codex" in joined.lower())
        raise ProviderError("subscription_limit" if limit else "cli", f"codex: {joined}",
                            retryable=False)
    if tool_items:
        raise ProviderError("isolation", f"codex used tools {tool_items}: reply discarded", retryable=True)
    return {
        "text": text, "reasoning": "",
        "in_tokens": usage.get("input_tokens") if usage else None,
        "cached_tokens": usage.get("cached_input_tokens") if usage else None,
        "out_tokens": usage.get("output_tokens") if usage else None,
        "reasoning_tokens": usage.get("reasoning_output_tokens") if usage else None,
        "usd": 0.0, "finish": "stop" if text else "", "seconds": 0.0, "attempts": 1,
        "returned_model": None, "auth": "ChatGPT subscription",
    }


_ROUTES = {"claude_cli": _chat_claude_cli, "codex_cli": _chat_codex_cli}
SUBSCRIPTION_STRIKES = 3   # consecutive subscription failures before a run moves to the API


def chat(cfg: dict, system: str, messages: list[dict], state: dict | None = None,
         allow_paid: bool = False) -> dict:
    """One manager turn: subscription route first, then the API of the SAME model.

    ``state`` (kept by the caller for the whole run) remembers subscription failures.
    The paid API is used only with ``allow_paid``; NVIDIA is free and always allowed.
    Adds: route, fallback_events, usd (real extra cost), usd_api_equiv, requested_model/effort.
    """
    state = state if state is not None else {}
    state.setdefault("strikes", 0)
    events: list[str] = []
    routes = list(cfg.get("routes") or ["api"])
    rate = resolve_rate(cfg["model"])
    if rate is not None:
        cfg = {**cfg, "price": rate}
    t0 = time.monotonic()
    last: ProviderError | None = None
    for route in routes:
        if route == "api":
            paid = cfg.get("provider") != "nvidia"
            if paid and not allow_paid:
                raise ProviderError("paid_blocked", "paid API needed but not allowed "
                                    f"({'; '.join(events) or 'no subscription route'})", retryable=False)
            r = _chat_api(cfg, system, messages)
            r["route"] = "api"
            r["usd_api_equiv"] = api_cost(rate, r) if rate is not None else r.get("usd")
            r["usd"] = r["usd_api_equiv"] if paid else 0.0
            break
        if state["strikes"] >= SUBSCRIPTION_STRIKES:
            events.append(f"{route} skipped after {state['strikes']} failures")
            continue
        try:
            r = _ROUTES[route](cfg, system, messages)
        except ProviderError as exc:
            if exc.kind == "refusal":
                raise
            state["strikes"] += 1
            events.append(f"{route} failed: {exc.kind}: {str(exc)[:200]}")
            last = exc
            if exc.kind == "subscription_limit":
                state["strikes"] = SUBSCRIPTION_STRIKES
            continue
        state["strikes"] = 0
        r["route"] = route
        r["usd"] = 0.0                      # no extra money: covered by the subscription
        # Claude Code prices its own calls at list rates, including its 1-hour cache writes
        r["usd_api_equiv"] = r.get("cli_reported_usd") if r.get("cli_reported_usd") is not None \
            else api_cost(rate, r)
        break
    else:
        raise last or ProviderError("config", "no usable route", retryable=False)
    r["seconds"] = round(time.monotonic() - t0, 3)
    r["fallback_events"] = events
    r["requested_model"] = cfg["model"]
    r["requested_effort"] = cfg.get("effort")
    r.setdefault("returned_model", None)
    r.setdefault("cache_write_tokens", None)
    return r
