"""Capability-Werkzeuge (render, critic, ...) aus der Upstream-Registry als LangChain-Werkzeuge."""

from __future__ import annotations

import json

from langchain_core.tools import StructuredTool

from .text_safety import safe_value

PREFIX = "mcp__cap__"  # wie bei Claude, damit Prompts und Wind-down-Regeln passen


# Baut für jeden Namen aus tool_names ein Werkzeug "mcp__cap__<name>".
# Schema und Beschreibung kommen aus der Registry, ausgeführt wird über registry.build_invocation.
def make_capability_tools(registry, tool_names, scene_path) -> list:
    return [_make_tool(registry, name, scene_path) for name in tool_names]


def _make_tool(registry, name: str, scene_path) -> StructuredTool:
    deklaration = registry.get_tool(name)
    if deklaration is None:
        raise KeyError(f"unbekanntes Capability-Werkzeug: {name}")
    funktion = deklaration.schema["function"]

    # Führt das Werkzeug aus; Fehler kommen als Text "Error: ..." zurück, nie als Absturz.
    async def ausfuehren(**args) -> str:
        auftrag = await registry.build_invocation(name, args)
        if auftrag is None:
            return f"Error: unbekanntes Werkzeug {name}"
        if hasattr(auftrag, "bind"):
            auftrag.bind(str(scene_path), None)
        try:
            ergebnis = await auftrag.execute()
        except Exception as fehler:  # noqa: BLE001
            return f"Error: {type(fehler).__name__}: {fehler}"
        text = json.dumps(safe_value(ergebnis.to_dict()), ensure_ascii=False, default=str)
        return text if ergebnis.is_success() else f"Error: {text}"

    return StructuredTool.from_function(
        coroutine=ausfuehren,
        name=PREFIX + name,
        description=funktion["description"],
        args_schema=funktion["parameters"],
    )
