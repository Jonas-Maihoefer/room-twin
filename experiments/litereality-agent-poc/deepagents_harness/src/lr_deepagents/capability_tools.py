"""Capability-Werkzeuge (render, critic, ...) aus der Upstream-Registry als LangChain-Werkzeuge."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from langchain_core.tools import StructuredTool

from .text_safety import safe_value

PREFIX = "mcp__cap__"  # wie bei Claude, damit Prompts und Wind-down-Regeln passen


# Baut für jeden Namen aus tool_names ein Werkzeug "mcp__cap__<name>".
# Schema und Beschreibung kommen aus der Registry, ausgeführt wird über registry.build_invocation.
def make_capability_tools(registry, tool_names, scene_path, *, execution=None) -> list:
    return [_make_tool(registry, name, scene_path, execution=execution) for name in tool_names]


def _make_tool(registry, name: str, scene_path, *, execution=None) -> StructuredTool:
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
        result = safe_value(ergebnis.to_dict())
        if execution and name == "fetch_material" and ergebnis.is_success():
            _stage_procedural_textures(result, scene_path)
        result = _rewrite_strings(result, execution.rewrite_prompt) if execution else result
        text = json.dumps(result, ensure_ascii=False, default=str)
        return text if ergebnis.is_success() else f"Error: {text}"

    return StructuredTool.from_function(
        coroutine=ausfuehren,
        name=PREFIX + name,
        description=funktion["description"],
        args_schema=funktion["parameters"],
    )


def _stage_procedural_textures(result, scene_path) -> None:
    """Copy the trusted fetch_material output into the procedural job's textures directory."""
    payload = result.get("result") if isinstance(result, dict) else None
    files = payload.get("files") if isinstance(payload, dict) else None
    if not isinstance(files, dict):
        return

    job = Path(scene_path).resolve()
    source_root = (job / "materials").resolve()
    texture_root = job / "textures"
    staged = {}
    replacements = {}
    for kind, raw_path in files.items():
        if not isinstance(raw_path, str):
            continue
        source = Path(raw_path).resolve()
        if source.parent != source_root or not source.is_file():
            continue
        texture_root.mkdir(parents=True, exist_ok=True)
        destination = texture_root / source.name
        if source != destination.resolve():
            shutil.copy2(source, destination)
        staged[kind] = str(destination.resolve())
        replacements[raw_path] = staged[kind]
    if not staged:
        return

    payload["files"] = staged
    images = payload.get("images")
    if isinstance(images, dict):
        payload["images"] = {
            label: replacements.get(path, path) if isinstance(path, str) else path
            for label, path in images.items()
        }
    payload["usage"] = (
        "PBR maps are in textures/. Load textures/<filename> in the Blender build script; "
        "the procedural job directory is /workspace."
    )


def _rewrite_strings(value, rewrite):
    if isinstance(value, str):
        return rewrite(value)
    if isinstance(value, list):
        return [_rewrite_strings(item, rewrite) for item in value]
    if isinstance(value, dict):
        return {key: _rewrite_strings(item, rewrite) for key, item in value.items()}
    return value
