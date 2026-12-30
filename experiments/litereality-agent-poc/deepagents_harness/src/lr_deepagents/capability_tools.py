"""Capability-Werkzeuge (render, critic, ...) aus der Upstream-Registry als LangChain-Werkzeuge."""

from __future__ import annotations

import json
import hashlib
import os
import shutil
import threading
import time
from pathlib import Path

from langchain_core.tools import StructuredTool

from .text_safety import safe_value

PREFIX = "mcp__cap__"  # wie bei Claude, damit Prompts und Wind-down-Regeln passen
_FAILED_RENDER_LOCK = threading.RLock()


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
        # A room overview is useful for authoring, but the pinned renderer's four 1440x1920
        # EEVEE frames are prohibitively slow on the available CPU-only container. Keep each
        # frame at full quality and use one overview even when select_views supplied a list.
        if name == "render" and args.get("target") == "room":
            frames = args.get("frames")
            if isinstance(frames, list) and len(frames) > 1:
                args["frames"] = frames[:1]
            elif not frames:
                args["n"] = 1
        render_key = _render_failure_key(args, scene_path) if name == "render" else None
        checkpoint = _render_failure_path(scene_path) if render_key else None
        if render_key and checkpoint:
            with _FAILED_RENDER_LOCK:
                failures = _read_failures(checkpoint)
                if render_key in failures:
                    return "Error: identical render already failed for this unchanged Room.py; " + failures[render_key]
                cached = _read_render_success(scene_path, render_key)
                if cached is not None:
                    return json.dumps({"result": cached}, ensure_ascii=False, default=str)
        started_ns = time.time_ns()
        auftrag = await registry.build_invocation(name, args)
        if auftrag is None:
            return f"Error: unbekanntes Werkzeug {name}"
        if hasattr(auftrag, "bind"):
            auftrag.bind(str(scene_path), None)
        try:
            ergebnis = await auftrag.execute()
        except Exception as fehler:  # noqa: BLE001
            result = f"Error: {type(fehler).__name__}: {fehler}"
            _record_render_failure(checkpoint, render_key, result)
            return result
        result = safe_value(ergebnis.to_dict())
        if name == "render" and ergebnis.is_success() and render_key:
            payload = result.get("result") if isinstance(result, dict) else None
            files = _fresh_render_images(scene_path, started_ns)
            if files:
                if not isinstance(payload, dict):
                    payload = {"output": payload}
                    result["result"] = payload
                if not payload.get("images"):
                    payload["images"] = {f"render frame {i + 1}": path for i, path in enumerate(files)}
                if (set(payload["images"].values()).issubset(files)
                        and render_key == _render_failure_key(args, scene_path)):
                    _record_render_success(scene_path, render_key, payload)
                _clear_render_failure(checkpoint, render_key)
        if execution and name == "fetch_material" and ergebnis.is_success():
            _stage_procedural_textures(result, scene_path)
        result = _rewrite_strings(result, execution.rewrite_prompt) if execution else result
        text = json.dumps(result, ensure_ascii=False, default=str)
        if not ergebnis.is_success():
            failure = f"Error: {text}"
            _record_render_failure(checkpoint, render_key, failure)
            return failure
        return text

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


def _render_failure_path(scene_path) -> Path:
    return Path(scene_path).resolve().parent / ".render_failures.json"


def _render_success_path(scene_path) -> Path:
    return Path(scene_path).resolve().parent / ".render_successes.json"


def _fresh_render_images(scene_path, started_ns: int) -> list[str]:
    render_dir = Path(scene_path).resolve().parent / "_image_render_tool" / "scene" / "_renders"
    if not render_dir.is_dir():
        return []
    images = []
    for path in sorted(render_dir.glob("*.png")):
        try:
            if path.stat().st_mtime_ns >= started_ns and path.stat().st_size > 8:
                with path.open("rb") as image:
                    if image.read(8) == b"\x89PNG\r\n\x1a\n":
                        images.append(str(path))
        except OSError:
            continue
    return images


def _read_render_success(scene_path, key: str) -> dict | None:
    path = _render_success_path(scene_path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        entry = data.get("successes", {}).get(key)
        if data.get("schema") != 1 or not isinstance(entry, dict):
            return None
        payload = entry.get("result")
        images = payload.get("images") if isinstance(payload, dict) else None
        if not isinstance(images, dict) or not images:
            return None
        for image in images.values():
            image_path = Path(image)
            allowed = Path(scene_path).resolve().parent / "_image_render_tool/scene/_renders"
            if (image_path.resolve().parent != allowed or not image_path.is_file()
                    or image_path.stat().st_size <= 8
                    or entry.get("sha256", {}).get(image) != _file_digest(image_path)):
                return None
            with image_path.open("rb") as handle:
                if handle.read(8) != b"\x89PNG\r\n\x1a\n":
                    return None
        return payload
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def _record_render_success(scene_path, key: str, result: dict) -> None:
    path = _render_success_path(scene_path)
    with _FAILED_RENDER_LOCK:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            successes = data.get("successes", {}) if data.get("schema") == 1 else {}
        except (OSError, ValueError, AttributeError):
            successes = {}
        successes[key] = {"result": result, "recorded_ns": time.time_ns(),
                          "sha256": {image: _file_digest(Path(image)) for image in result["images"].values()}}
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"schema": 1, "successes": successes}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)


def _clear_render_failure(path: Path | None, key: str) -> None:
    if path is None:
        return
    with _FAILED_RENDER_LOCK:
        failures = _read_failures(path)
        if key not in failures:
            return
        failures.pop(key, None)
        temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"schema": 1, "failures": failures}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)


def _file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _render_failure_key(args, scene_path) -> str:
    room = Path(scene_path).resolve()
    sources = {p.relative_to(room).as_posix(): _file_digest(p)
               for p in room.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    settings = {key: os.getenv(key) for key in ("LR_RENDER_BACKEND", "LR_NATIVE_BLENDER_PATH",
                "LR_BLENDER_RENDER_ENGINE", "LR_UPSTREAM_REVISION", "LR_OBSERVE_REVISION")}
    capture = os.getenv("LR_BLENDER_SCAN_ROOT")
    if capture:
        for path in Path(capture).rglob("*.json"):
            if path.is_file():
                sources["capture/" + path.relative_to(capture).as_posix()] = _file_digest(path)
    payload = json.dumps({"args": args, "sources": sources, "settings": settings,
                          "author_render_res_div": os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "4"),
                          "retry_generation": os.environ.get("LR_RENDER_RETRY_GENERATION", "")},
                         sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


def _read_failures(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data.get("failures", {}) if data.get("schema") == 1 else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _record_render_failure(path: Path | None, key: str | None, error: str) -> None:
    if path is None or key is None:
        return
    with _FAILED_RENDER_LOCK:
        failures = _read_failures(path)
        failures[key] = error[:2000]
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
        temporary.write_text(json.dumps({"schema": 1, "failures": failures}, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
