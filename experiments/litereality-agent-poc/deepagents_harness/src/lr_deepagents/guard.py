"""Schutz-Middleware: der Agent darf nur freigegebene Werkzeuge sehen und benutzen.

Deep Agents bringt eigene Werkzeuge mit (write_file, task, ...), die die PathPolicy umgehen würden.
"""

from __future__ import annotations

import asyncio
import re
import time
from datetime import datetime, timezone

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage


_LOCAL_REQUEST_LIMIT = re.compile(
    r"Rate limit exceeded for api_key:\s*\S+\. Limit type: requests\. "
    r"Current limit: \d+, Remaining: 0\. Limit resets at: (\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}) UTC"
)
_PROVIDER_RETRY_HINT = re.compile(
    r"\b(?:try again|retry)\s+(?:in|after)\s+(?P<count>\d+|a|an|one)\s*"
    r"(?P<unit>seconds?|secs?|minutes?|mins?)\b",
    re.IGNORECASE,
)


def _local_request_retry_delay(error: Exception) -> float | None:
    """Retry only rate-limit rejections with explicit reset or wait guidance."""
    detail = str(error)
    if "429" not in detail and "rate limit" not in detail.lower():
        return None
    match = _LOCAL_REQUEST_LIMIT.search(detail)
    if match:
        try:
            reset = datetime.strptime(match[1], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            return None
        seconds = (reset - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, seconds) + 0.5 if seconds <= 65 else None
    hint = _PROVIDER_RETRY_HINT.search(detail)
    if not hint:
        return None
    count_text = hint.group("count").lower()
    count = 1.0 if count_text in {"a", "an", "one"} else float(count_text)
    unit = hint.group("unit").lower()
    multiplier = 60.0 if unit.startswith("min") else 1.0
    return count * multiplier + 0.5


def _transient_stream_retry_delay(error: Exception) -> float | None:
    """Retry a failed OpenAI-compatible response stream a bounded number of times.

    This exact LiteLLM failure can occur after the provider connection drops while a
    streamed model turn is being read. The failed stream has not yielded a complete
    assistant tool call to the agent, so retrying the same turn preserves the saved
    agent/tool state and cannot replay a completed tool operation.
    """
    detail = str(error)
    if "APIConnectionError" not in type(error).__name__ and "APIConnectionError" not in detail:
        return None
    if "Chat completion stream failed" not in detail:
        return None
    return 2.0


def _model_retry_delay(error: Exception) -> float | None:
    return _local_request_retry_delay(error) or _transient_stream_retry_delay(error)


def redact_gateway_key_identifier(detail: str) -> str:
    return re.sub(r"(?i)(api_key:\s*)[a-z0-9_-]{24,}", r"\1[redacted]", detail)


class LocalRequestLimitRetry(AgentMiddleware):
    """Preserve agent state when only LiteLLM's minute window is exhausted."""

    def wrap_model_call(self, request, handler):
        for _ in range(2):
            try:
                return handler(request)
            except Exception as error:
                delay = _model_retry_delay(error)
                if delay is None:
                    raise
                time.sleep(delay)
        return handler(request)

    async def awrap_model_call(self, request, handler):
        for _ in range(2):
            try:
                return await handler(request)
            except Exception as error:
                delay = _model_retry_delay(error)
                if delay is None:
                    raise
                await asyncio.sleep(delay)
        return await handler(request)


# Name eines Werkzeugs (Objekt oder Dictionary).
def _name(tool) -> str:
    return tool.get("name", "") if isinstance(tool, dict) else getattr(tool, "name", "")


class ToolAllowlist(AgentMiddleware):
    """Erlaubt nur Werkzeuge aus einer festen Namensliste."""

    def __init__(self, erlaubt):
        super().__init__()
        self.erlaubt = frozenset(erlaubt)

    # Entfernt nicht erlaubte Werkzeuge aus der Anfrage ans Modell.
    def _gefiltert(self, request):
        return request.override(tools=[t for t in request.tools if _name(t) in self.erlaubt])

    def wrap_model_call(self, request, handler):
        return handler(self._gefiltert(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self._gefiltert(request))

    # Zweite Sicherung: nicht erlaubter Aufruf -> Fehler-ToolMessage, sonst None.
    def _verweigert(self, request):
        aufruf = request.tool_call
        if aufruf["name"] in self.erlaubt:
            return None
        return ToolMessage(
            content=f"Error: Werkzeug '{aufruf['name']}' ist nicht erlaubt",
            tool_call_id=aufruf["id"],
            name=aufruf["name"],
            status="error",
        )

    def wrap_tool_call(self, request, handler):
        return self._verweigert(request) or handler(request)

    async def awrap_tool_call(self, request, handler):
        return self._verweigert(request) or await handler(request)
