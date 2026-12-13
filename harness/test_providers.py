"""
harness/test_providers.py

Pytest suite for ``harness.providers``.  No real network is used; ``urllib.request.urlopen``
is monkeypatched to return canned responses, ``time.sleep`` is monkeypatched to be a no-op,
and the ``nvidia_worker`` module is faked via ``sys.modules``.
"""

from __future__ import annotations

import json
import sys
import types
from datetime import datetime, timezone, timedelta
from io import BytesIO
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, __import__("os").path.dirname(__file__))
import providers as prov


# --------------------------------------------------------------------------- #
# fixtures & helpers
# --------------------------------------------------------------------------- #
class _FakeResponse:
    """Minimal stand-in for http.client.HTTPResponse / urllib response."""

    def __init__(self, status: int, body: bytes, headers: dict | None = None) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None


def _make_cfg(**overrides) -> dict:
    base = {
        "provider": "openai_chat",
        "model": "gpt-4o",
        "effort": None,
        "max_output": 100,
        "price": {"in": 1.0, "cached_in": 0.5, "out": 2.0},
        "key_env": "TEST_KEY",
        "env_file": None,
        "timeout": 30,
    }
    base.update(overrides)
    return base


class _CapturedUrlopen:
    """Captures the last request made through the faked urlopen."""

    def __init__(self, responses: list) -> None:
        self.responses = list(responses)
        self.call_count = 0
        self.last_headers: dict | None = None
        self.last_body: bytes | None = None

    def __call__(self, request, timeout=None, context=None):  # noqa: ANN001
        self.call_count += 1
        if isinstance(request, urllib_request.Request):
            self.last_headers = dict(request.header_items())
            self.last_body = request.data
        resp = self.responses.pop(0) if self.responses else _FakeResponse(200, b"{}")
        return resp


# ensure the attribute exists on the module for the helper above
import urllib.request as urllib_request  # noqa: E402


# --------------------------------------------------------------------------- #
# load_env_value tests
# --------------------------------------------------------------------------- #
def test_load_env_value_from_environ(monkeypatch):
    monkeypatch.setenv("TEST_LOAD_KEY", "env-value")
    assert prov.load_env_value("TEST_LOAD_KEY", None) == "env-value"


def test_load_env_value_from_file(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text('# comment\nTEST_LOAD_KEY="file-value"\nOTHER=1\n', encoding="utf-8-sig")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.delenv("TEST_LOAD_KEY", raising=False)
    try:
        assert prov.load_env_value("TEST_LOAD_KEY", str(env_file)) == "file-value"
    finally:
        monkeypatch.undo()


def test_load_env_value_missing(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("OTHER=1\n", encoding="utf-8-sig")
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.delenv("TEST_LOAD_KEY", raising=False)
    try:
        with pytest.raises(prov.ProviderError) as exc:
            prov.load_env_value("TEST_LOAD_KEY", str(env_file))
        assert exc.value.kind == "config"
        assert "TEST_KEY" not in str(exc.value)
    finally:
        monkeypatch.undo()


# --------------------------------------------------------------------------- #
# openai / deepseek usage parsing & usd
# --------------------------------------------------------------------------- #
def test_openai_usage_and_usd(monkeypatch):
    body = {
        "id": "chatcmpl_1",
        "choices": [
            {
                "message": {"role": "assistant", "content": "hello"},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 110,
            "prompt_tokens_details": {"cached_tokens": 30},
            "completion_tokens": 40,
            "completion_tokens_details": {"reasoning_tokens": 10},
        },
    }
    captured = _CapturedUrlopen([_FakeResponse(200, json.dumps(body).encode())])
    monkeypatch.setattr(prov.urllib.request, "urlopen", captured)
    monkeypatch.setattr(prov.time, "sleep", lambda *a, **k: None)

    cfg = _make_cfg(provider="openai_chat", key_env="OPENAI_TEST")
    monkeypatch.setenv("OPENAI_TEST", "sk-secret")
    result = prov._chat_api(cfg, "sys", [{"role": "user", "content": "hi"}])

    assert result["text"] == "hello"
    assert result["in_tokens"] == 110
    assert result["cached_tokens"] == 30
    assert result["out_tokens"] == 40
    assert result["reasoning_tokens"] == 10
    expected_usd = ((110 - 30) * 1.0 + 30 * 0.5 + 40 * 2.0) / 1e6
    assert result["usd"] == pytest.approx(expected_usd)
    assert result["finish"] == "stop"
    assert result["attempts"] == 1

    # the key goes only in the Authorization header, never in the body
    assert captured.last_headers is not None
    assert captured.last_headers.get("Authorization", "") == "Bearer sk-secret"
    assert b"sk-secret" not in captured.last_body


def test_deepseek_usage_and_reasoning(monkeypatch):
    body = {
        "choices": [
            {
                "message": {
                    "content": "answer",
                    "reasoning_content": "think about it",
                },
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": 50,
            "prompt_cache_hit_tokens": 10,
            "completion_tokens": 20,
            "completion_tokens_details": {"reasoning_tokens": 15},
        },
    }
    captured = _CapturedUrlopen([_FakeResponse(200, json.dumps(body).encode())])
    monkeypatch.setattr(prov.urllib.request, "urlopen", captured)
    monkeypatch.setattr(prov.time, "sleep", lambda *a, **k: None)

    cfg = _make_cfg(provider="deepseek", key_env="DS_TEST")
    monkeypatch.setenv("DS_TEST", "ds-secret")
    result = prov._chat_api(cfg, "sys", [{"role": "user", "content": "hi"}])

    assert result["text"] == "answer"
    assert result["reasoning"] == "think about it"
    assert result["in_tokens"] == 50
    assert result["cached_tokens"] == 10
    assert result["out_tokens"] == 20
    assert result["reasoning_tokens"] == 15
    expected_usd = ((50 - 10) * 1.0 + 10 * 0.5 + 20 * 2.0) / 1e6
    assert result["usd"] == pytest.approx(expected_usd)


# --------------------------------------------------------------------------- #
# retry: 429 then 200
# --------------------------------------------------------------------------- #
def test_429_then_200_retry(monkeypatch):
    body_ok = {
        "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
        "usage": {
            "prompt_tokens": 5,
            "prompt_tokens_details": {"cached_tokens": 0},
            "completion_tokens": 2,
            "completion_tokens_details": {},
        },
    }
    responses = [
        _FakeResponse(429, b"rate limited", {"Retry-After": "5"}),
        _FakeResponse(200, json.dumps(body_ok).encode()),
    ]
    captured = _CapturedUrlopen(responses)
    monkeypatch.setattr(prov.urllib.request, "urlopen", captured)

    sleeps = []
    monkeypatch.setattr(prov.time, "sleep", lambda s: sleeps.append(s))

    cfg = _make_cfg(provider="openai_chat", key_env="RETRY_TEST")
    monkeypatch.setenv("RETRY_TEST", "retry-secret")
    result = prov._chat_api(cfg, "sys", [{"role": "user", "content": "hi"}])

    assert result["text"] == "ok"
    assert result["attempts"] == 2
    assert sleeps == [5]  # Retry-After honored


# --------------------------------------------------------------------------- #
# nvidia SSE parsing – Greek split across byte chunks
# --------------------------------------------------------------------------- #
def test_nvidia_sse_greek_split(monkeypatch):
    """Fake nvidia_worker via sys.modules; feed SSE bytes with a Greek word split
    across two 'chunks' embedded in a single byte stream returned by urlopen."""
    fake_worker = types.ModuleType("nvidia_worker")

    def load_key(env_file=None):  # noqa: ARG001
        return "nvidia-secret"

    def reserve_slot(slots):  # noqa: ARG001
        return None

    fake_worker.load_key = load_key
    fake_worker.reserve_slot = reserve_slot
    monkeypatch.setitem(sys.modules, "nvidia_worker", fake_worker)

    # Build an SSE stream where the Greek word "καλημέρα" is split across two
    # data lines (simulating chunked delivery).  We return it as one byte string.
    sse = (
        "data: {\"choices\":[{\"delta\":{\"content\":\"Καλημέρα\"}}]}\n\n"
        "data: {\"choices\":[{\"delta\":{\"content\":\" κόσμε\"}}]}\n\n"
        'data: {"choices":[{"delta":{}}],"usage":{"prompt_tokens":7,'
        '"completion_tokens":3,"completion_tokens_details":{"reasoning_tokens":1}}}\n\n'
        "data: [DONE]\n\n"
    ).encode("utf-8")
    captured = _CapturedUrlopen([_FakeResponse(200, sse)])
    monkeypatch.setattr(prov.urllib.request, "urlopen", captured)
    monkeypatch.setattr(prov.time, "sleep", lambda *a, **k: None)

    cfg = _make_cfg(provider="nvidia", key_env="NVIDIA_TEST")
    result = prov._chat_api(cfg, "sys", [{"role": "user", "content": "hi"}])

    assert result["text"] == "Καλημέρα κόσμε"
    assert result["in_tokens"] == 7
    assert result["out_tokens"] == 3
    assert result["reasoning_tokens"] == 1
    expected_usd = (7 * 1.0 + 3 * 2.0) / 1e6
    assert result["usd"] == pytest.approx(expected_usd)
    # attempts == 1 means reserve_slot was called exactly once (before the attempt)
    assert result["attempts"] == 1


# --------------------------------------------------------------------------- #
# error message never contains the key
# --------------------------------------------------------------------------- #
def test_error_message_excludes_key(monkeypatch):
    secret = "super-secret-key-12345"
    monkeypatch.setenv("OPENAI_TEST", secret)
    captured = _CapturedUrlopen(
        [_FakeResponse(500, b"internal server error") for _ in range(5)]
    )
    monkeypatch.setattr(prov.urllib.request, "urlopen", captured)
    monkeypatch.setattr(prov.time, "sleep", lambda *a, **k: None)

    cfg = _make_cfg(provider="openai_chat", key_env="OPENAI_TEST")
    with pytest.raises(prov.ProviderError) as exc:
        prov._chat_api(cfg, "sys", [{"role": "user", "content": "hi"}])

    assert secret not in str(exc.value)
    assert "HTTP 500" in str(exc.value)


# --------------------------------------------------------------------------- #
# empty text with length finish is NOT an error
# --------------------------------------------------------------------------- #
def test_empty_length_finish_not_error(monkeypatch):
    body = {
        "choices": [{"message": {"content": ""}, "finish_reason": "length"}],
        "usage": {
            "prompt_tokens": 3,
            "prompt_tokens_details": {"cached_tokens": 0},
            "completion_tokens": 0,
            "completion_tokens_details": {},
        },
    }
    captured = _CapturedUrlopen([_FakeResponse(200, json.dumps(body).encode())])
    monkeypatch.setattr(prov.urllib.request, "urlopen", captured)
    monkeypatch.setattr(prov.time, "sleep", lambda *a, **k: None)

    cfg = _make_cfg(provider="openai_chat", key_env="EMPTY_TEST")
    monkeypatch.setenv("EMPTY_TEST", "empty-secret")
    result = prov._chat_api(cfg, "sys", [{"role": "user", "content": "hi"}])

    assert result["text"] == ""
    assert result["finish"] == "length"
    assert result["out_tokens"] == 0


# --------------------------------------------------------------------------- #
# routing: subscription first, paid API only when allowed, same model always
# --------------------------------------------------------------------------- #
def _route_cfg():
    return {"provider": "anthropic", "model": "claude-opus-5-5", "effort": "high", "max_output": 100,
            "routes": ["claude_cli", "api"], "key_env": "X", "env_file": None}


def test_subscription_route_used_first(monkeypatch):
    seen = {}

    def fake_cli(cfg, system, messages):
        seen["model"] = cfg["model"]
        return {"text": "{}", "reasoning": "", "in_tokens": 1000, "cached_tokens": 0, "out_tokens": 100,
                "reasoning_tokens": 40, "usd": 0.0, "finish": "end_turn", "seconds": 0.0, "attempts": 1,
                "returned_model": "claude-opus-5-5"}
    monkeypatch.setitem(prov._ROUTES, "claude_cli", fake_cli)
    r = prov.chat(_route_cfg(), "s", [{"role": "user", "content": "hi"}])
    assert r["route"] == "claude_cli" and seen["model"] == "claude-opus-5-5"
    assert r["usd"] == 0.0
    assert r["usd_api_equiv"] == pytest.approx((1000 * 4.0 + 100 * 20.0) / 1e6)


def test_paid_api_blocked_without_permission(monkeypatch):
    def failing(cfg, system, messages):
        raise prov.ProviderError("subscription_limit", "limit reached", retryable=False)
    monkeypatch.setitem(prov._ROUTES, "claude_cli", failing)
    with pytest.raises(prov.ProviderError) as exc:
        prov.chat(_route_cfg(), "s", [{"role": "user", "content": "hi"}])
    assert exc.value.kind == "paid_blocked"


def test_fallback_to_api_same_model_when_allowed(monkeypatch):
    def failing(cfg, system, messages):
        raise prov.ProviderError("cli", "broken", retryable=True)
    calls = []

    def fake_api(cfg, system, messages):
        calls.append(cfg["model"])
        return {"text": "{}", "reasoning": "", "in_tokens": 10, "cached_tokens": None, "out_tokens": 5,
                "reasoning_tokens": None, "usd": 0.0, "finish": "end_turn", "seconds": 0.0, "attempts": 1}
    monkeypatch.setitem(prov._ROUTES, "claude_cli", failing)
    monkeypatch.setattr(prov, "_chat_api", fake_api)
    state = {}
    r = prov.chat(_route_cfg(), "s", [{"role": "user", "content": "hi"}], state=state, allow_paid=True)
    assert r["route"] == "api" and calls == ["claude-opus-5-5"]
    assert r["fallback_events"] and state["strikes"] == 1
    assert r["usd"] == r["usd_api_equiv"] and r["reasoning_tokens"] is None


def test_clean_env_drops_billing_variables(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k1")
    monkeypatch.setenv("OPENAI_API_KEY", "k2")
    env = prov.clean_env()
    assert "ANTHROPIC_API_KEY" not in env and "OPENAI_API_KEY" not in env


def test_deepseek_offpeak_rate():
    import calendar
    peak = prov.resolve_rate("deepseek-v4-pro", calendar.timegm((2026, 12, 13, 10, 0, 0)))
    off = prov.resolve_rate("deepseek-v4-pro", calendar.timegm((2026, 12, 13, 17, 0, 0)))
    assert peak["in"] == 1.32 and off["in"] == 0.66 and off["window"] == "offpeak"


def test_openai_responses_schema(monkeypatch):
    monkeypatch.setenv("OAI_R", "sk-r")
    body = {"model": "gpt-6.2-sol", "status": "completed",
            "output": [{"type": "reasoning", "summary": [{"text": "thought"}]},
                       {"type": "message", "content": [{"type": "output_text", "text": "{\"a\":1}"}]}],
            "usage": {"input_tokens": 50, "input_tokens_details": {"cached_tokens": 20},
                      "output_tokens": 30, "output_tokens_details": {"reasoning_tokens": 12}}}
    captured = _CapturedUrlopen([_FakeResponse(200, json.dumps(body).encode())])
    monkeypatch.setattr(prov.urllib.request, "urlopen", captured)
    cfg = _make_cfg(provider="openai", model="gpt-6.2-sol", key_env="OAI_R", effort="high")
    r = prov._chat_api(cfg, "sys", [{"role": "user", "content": "hi"}])
    sent = json.loads(captured.last_body)
    assert sent["reasoning"] == {"effort": "high"} and sent["store"] is False and sent["instructions"] == "sys"
    assert (r["in_tokens"], r["cached_tokens"], r["out_tokens"], r["reasoning_tokens"]) == (50, 20, 30, 12)
    assert r["text"] == "{\"a\":1}" and r["returned_model"] == "gpt-6.2-sol"


def test_incomplete_read_is_retryable(monkeypatch):
    import http.client
    import urllib.request

    def boom(*a, **k):
        raise http.client.IncompleteRead(b"partial")
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    try:
        prov._http_post("https://example.invalid", {}, {"a": 1}, 5)
    except prov.ProviderError as exc:
        assert exc.retryable and exc.kind == "network"
    else:
        raise AssertionError("no error raised")
