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
