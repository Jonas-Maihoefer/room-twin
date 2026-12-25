import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from lr_deepagents.guard import LocalRequestLimitRetry, redact_gateway_key_identifier


def test_local_quota_retries_only_the_rejected_model_turn(monkeypatch):
    reset = (datetime.now(timezone.utc) + timedelta(seconds=1)).strftime("%Y-%m-%d %H:%M:%S")
    key_id = "a" * 64
    error = RuntimeError(f"429 - Rate limit exceeded for api_key: {key_id}. Limit type: requests. "
                         f"Current limit: 30, Remaining: 0. Limit resets at: {reset} UTC")
    calls = []
    waits = []
    request = object()

    async def handler(current):
        calls.append(current)
        if len(calls) == 1:
            raise error
        return "accepted"

    async def sleep(delay):
        waits.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    assert asyncio.run(LocalRequestLimitRetry().awrap_model_call(request, handler)) == "accepted"
    assert calls == [request, request]
    assert len(waits) == 1 and 0.5 <= waits[0] <= 2
    assert key_id not in redact_gateway_key_identifier(str(error))


def test_provider_quota_does_not_retry():
    calls = []

    async def handler(request):
        calls.append(request)
        raise RuntimeError("429: TUDA hourly quota exhausted")

    request = object()
    with pytest.raises(RuntimeError, match="TUDA hourly quota exhausted"):
        asyncio.run(LocalRequestLimitRetry().awrap_model_call(request, handler))
    assert calls == [request]


def test_provider_minute_rate_limit_honors_explicit_retry_guidance(monkeypatch):
    error = RuntimeError(
        "OpenAIException - Rate limit: 10 chat requests per minute for gwdg/. "
        "Try again in a minute. No fallback was attempted."
    )
    calls = []
    waits = []
    request = object()

    async def handler(current):
        calls.append(current)
        if len(calls) == 1:
            raise error
        return "accepted after reset"

    async def sleep(delay):
        waits.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    assert asyncio.run(LocalRequestLimitRetry().awrap_model_call(request, handler)) == "accepted after reset"
    assert calls == [request, request]
    assert waits == [60.5]


def test_stream_connection_failure_retries_same_turn_once(monkeypatch):
    error = RuntimeError("litellm.APIConnectionError: OpenAIException - Chat completion stream failed")
    calls = []
    waits = []
    request = object()

    async def handler(current):
        calls.append(current)
        if len(calls) == 1:
            raise error
        return "accepted after reconnect"

    async def sleep(delay):
        waits.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    assert asyncio.run(LocalRequestLimitRetry().awrap_model_call(request, handler)) == "accepted after reconnect"
    assert calls == [request, request]
    assert waits == [2.0]


def test_unrelated_connection_failure_is_not_retried(monkeypatch):
    calls = []
    waits = []

    async def handler(request):
        calls.append(request)
        raise RuntimeError("invalid gateway configuration")

    async def sleep(delay):
        waits.append(delay)

    monkeypatch.setattr(asyncio, "sleep", sleep)
    with pytest.raises(RuntimeError, match="invalid gateway configuration"):
        asyncio.run(LocalRequestLimitRetry().awrap_model_call(object(), handler))
    assert len(calls) == 1
    assert waits == []
