"""Schutz-Middleware: der Agent darf nur freigegebene Werkzeuge sehen und benutzen.

Deep Agents bringt eigene Werkzeuge mit (write_file, task, ...), die die PathPolicy umgehen würden.
"""

from __future__ import annotations

from langchain.agents.middleware import AgentMiddleware
from langchain_core.messages import ToolMessage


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
