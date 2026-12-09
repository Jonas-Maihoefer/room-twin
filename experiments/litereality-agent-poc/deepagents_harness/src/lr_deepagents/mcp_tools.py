"""Werkzeuge aus spec.extra_mcp (z. B. render_object) als LangChain-Werkzeuge."""

from __future__ import annotations

from langchain_core.tools import StructuredTool
from mcp.client import Client

from .text_safety import text_only


# Verbindet sich im Speicher mit jedem SDK-Server aus extra_mcp und baut "mcp__<server>__<werkzeug>".
# Die Verbindungen hängen am stack und enden mit der Sitzung.
async def make_mcp_tools(stack, extra_mcp) -> list:
    tools = []
    for server, config in extra_mcp.items():
        if not isinstance(config, dict) or config.get("type") != "sdk":
            raise NotImplementedError(f"extra_mcp '{server}': nur SDK-Server werden unterstützt")
        client = await stack.enter_async_context(Client(config["instance"]))
        for t in (await client.list_tools()).tools:
            tools.append(_make_tool(client, server, t))
    return tools


def _make_tool(client, server: str, t) -> StructuredTool:
    # Ruft das Werkzeug auf; Fehler kommen als Text "Error: ..." zurück.
    async def ausfuehren(**args) -> str:
        try:
            ergebnis = await client.call_tool(t.name, args)
        except Exception as fehler:  # noqa: BLE001
            return f"Error: {type(fehler).__name__}: {fehler}"
        text = "\n".join(text_only(getattr(c, "text", None) or {
            "type": getattr(c, "type", "unknown"),
            "data": getattr(c, "data", None),
            "mimeType": getattr(c, "mimeType", None),
        }) for c in ergebnis.content)
        return f"Error: {text}" if ergebnis.is_error else text

    return StructuredTool.from_function(
        coroutine=ausfuehren,
        name=f"mcp__{server}__{t.name}",
        description=t.description or t.name,
        args_schema=t.input_schema,
    )
