"""Datei-Werkzeuge mit Claude-Code-Namen (Read, Write, Edit, Glob, Grep).

Jedes Werkzeug fragt zuerst die PathPolicy; Fehler gehen als Text "Error: ..." ans Modell zurück.
"""

import asyncio
import hashlib
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from tempfile import NamedTemporaryFile

from langchain_core.tools import tool

from .sandbox import PathDenied, PathPolicy

BILD_ENDUNGEN = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
MAX_ERGEBNISSE = 100
MAX_LESEZEILEN = 200
MAX_AUSGABEZEICHEN = 16_000
_VISION_CACHE_LOCK = threading.RLock()


# Baut die fünf Werkzeuge; sie teilen sich dieselbe PathPolicy.
def make_file_tools(policy: PathPolicy) -> list:

    # Liest Text mit Zeilennummern (offset ab 1, limit Zeilen) oder gibt ein Bild als Bild-Block zurück.
    @tool("Read")
    def read(file_path: str, offset: int = 1, limit: int = MAX_LESEZEILEN):
        """Read a file progressively. Default is 200 lines; set limit=-1 to read the whole file."""
        try:
            pfad = policy.readable(file_path)
            if not pfad.is_file():
                return _missing_path_result(file_path, "file")
            if pfad.suffix.lower() in BILD_ENDUNGEN:
                # The coding model is text-only. Route authorized image paths through the
                # explicit Qwen tool instead of placing image blocks in its chat history.
                return f"Image not sent to the coding model. Use analyze_images with this path: {policy.agent_path(pfad)}"
            zeilen = pfad.read_text(encoding="utf-8", errors="replace").splitlines()
            start = max(offset, 1) - 1
            if limit == -1:
                ende = len(zeilen)
            else:
                ende = min(len(zeilen), start + min(max(limit, 1), MAX_LESEZEILEN))
            ausschnitt = zeilen[start:ende]
            text = "\n".join(f"{start + i + 1:>6}\t{z}" for i, z in enumerate(ausschnitt))
            if limit != -1 and len(text) > MAX_AUSGABEZEICHEN:
                text = text[:MAX_AUSGABEZEICHEN] + "\n[output clipped; request a smaller line range]"
            if ende < len(zeilen):
                text += f"\n[showing lines {start + 1}-{ende} of {len(zeilen)}; continue with offset={ende + 1}]"
            return text
        except PathDenied as fehler:
            return _blocked_path_result(fehler)
        except OSError as fehler:
            return f"Error: {fehler}"

    # Schreibt eine Datei komplett neu (nur im Arbeitsordner).
    @tool("Write")
    def write(file_path: str, content: str) -> str:
        """Write a file (overwrites it if it exists)."""
        try:
            pfad = policy.writable(file_path)
            pfad.parent.mkdir(parents=True, exist_ok=True)
            guard = _validate_replacement(pfad, content)
            if guard:
                return guard
            _atomic_write_text(pfad, content)
            return f"OK: {len(content)} Zeichen nach {policy.agent_path(pfad)} geschrieben"
        except PathDenied as fehler:
            return _blocked_path_result(fehler)
        except OSError as fehler:
            return f"Error: {fehler}"

    # Ersetzt old_string durch new_string; old_string muss eindeutig sein, außer bei replace_all.
    @tool("Edit")
    def edit(file_path: str, old_string: str, new_string: str, replace_all: bool = False) -> str:
        """Replace old_string with new_string in an existing file. old_string must be unique unless replace_all."""
        try:
            pfad = policy.writable(file_path)
            if not pfad.is_file():
                return _missing_path_result(file_path, "file")
            text = pfad.read_text(encoding="utf-8")
            anzahl = text.count(old_string)
            if old_string == "" or anzahl == 0:
                return "Error: old_string nicht gefunden"
            if anzahl > 1 and not replace_all:
                return f"Error: old_string kommt {anzahl}-mal vor; mehr Kontext angeben oder replace_all=true"
            neu = text.replace(old_string, new_string) if replace_all else text.replace(old_string, new_string, 1)
            guard = _validate_replacement(pfad, neu)
            if guard:
                return guard
            _atomic_write_text(pfad, neu)
            return f"OK: {anzahl if replace_all else 1} Ersetzung(en) in {policy.agent_path(pfad)}"
        except PathDenied as fehler:
            return _blocked_path_result(fehler)
        except OSError as fehler:
            return f"Error: {fehler}"

    # Sucht Dateien nach Muster; Treffer außerhalb der erlaubten Ordner werden verworfen.
    @tool("Glob")
    def glob(pattern: str, path: str = "") -> str:
        """Find files by glob pattern, e.g. '**/*.py'."""
        try:
            start = policy.readable(path or policy.cwd)
            treffer = []
            for p in sorted(start.glob(pattern)):
                try:
                    treffer.append(policy.agent_path(p))
                except PathDenied:
                    continue
            return _compact_lines(treffer, "(keine Treffer)")
        except PathDenied as fehler:
            return _blocked_path_result(fehler)
        except (OSError, ValueError, NotImplementedError) as fehler:
            return f"Error: {fehler}"

    # Sucht per Regex in Textdateien; Ausgabe "datei:zeile:text".
    @tool("Grep")
    def grep(pattern: str, path: str = "", glob: str = "*") -> str:
        """Search file contents with a regular expression. Returns 'file:line:text' lines."""
        try:
            regex = re.compile(pattern)
            start = policy.readable(path or policy.cwd)
            dateien = [start] if start.is_file() else sorted(p for p in start.rglob(glob) if p.is_file())
            treffer = []
            for datei in dateien:
                try:
                    echt = policy.readable(datei)
                    for nr, zeile in enumerate(echt.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                        if regex.search(zeile):
                            treffer.append(f"{policy.agent_path(echt)}:{nr}:{zeile}")
                except (PathDenied, UnicodeDecodeError, OSError):
                    continue
                if len(treffer) >= MAX_ERGEBNISSE:
                    break
            return _compact_lines(treffer, "(keine Treffer)")
        except PathDenied as fehler:
            return _blocked_path_result(fehler)
        except (re.error, OSError) as fehler:
            return f"Error: {fehler}"

    # Listet einen Ordner (Unterordner mit "/" am Ende), nur in erlaubten Ordnern.
    @tool("ls")
    def ls(path: str = "") -> str:
        """List the entries of a directory."""
        try:
            ordner = policy.readable(path or policy.cwd)
            if not ordner.is_dir():
                return _missing_path_result(path, "directory")
            eintraege = sorted(f"{p.name}/" if p.is_dir() else p.name for p in ordner.iterdir())
            return _compact_lines(eintraege, "(leer)")
        except PathDenied as fehler:
            return _blocked_path_result(fehler)
        except OSError as fehler:
            return f"Error: {fehler}"

    @tool("analyze_images")
    async def analyze_images(image_paths: list[str], question: str, labels: list[str] | None = None,
                             json_mode: bool = False, timeout_seconds: float = 360.0,
                             max_image_dimension: int | None = None) -> str:
        """Ask Qwen to inspect authorized images. The coding model receives only textual findings."""
        try:
            if not image_paths:
                return "Error: provide at least one image path"
            paths = [policy.readable(p) for p in image_paths]
            if any(not p.is_file() or p.suffix.lower() not in BILD_ENDUNGEN for p in paths):
                return _missing_path_result(", ".join(str(path) for path in image_paths), "image file")
            if labels is not None and len(labels) != len(paths):
                return "Error: labels must match image_paths length"
            try:
                timeout_value = float(timeout_seconds)
            except (TypeError, ValueError):
                return "Error: timeout_seconds must be between 1 and 600"
            if not 1 <= timeout_value <= 600:
                return "Error: timeout_seconds must be between 1 and 600"
            if max_image_dimension is not None and not 320 <= int(max_image_dimension) <= 4096:
                return "Error: max_image_dimension must be between 320 and 4096"
            max_image_dimension = int(max_image_dimension) if max_image_dimension is not None else None
            cache_path = os.environ.get("LR_VISION_CACHE")
            cache_key = _vision_cache_key(paths, question, labels, json_mode, max_image_dimension)
            if cache_path:
                with _VISION_CACHE_LOCK:
                    cached = _load_vision_cache(Path(cache_path)).get(cache_key)
                if isinstance(cached, dict) and isinstance(cached.get("result"), str):
                    return cached["result"]
            from litereality_agent.models.gateway_vlm import vlm

            def request_parts(image_files):
                parts: list = []
                for index, path in enumerate(image_files):
                    label = labels[index] if labels else paths[index].name
                    parts.extend([f"IMAGE {index + 1} — {label}", path])
                parts.append(question)
                return parts

            if max_image_dimension is None:
                result = await asyncio.to_thread(
                    vlm.ask, "vision", request_parts(paths),
                    json_object=json_mode, timeout=timeout_value,
                )
            else:
                # Spatial review needs the room context, not full-resolution pixel detail.
                # Send small temporary derivatives to reduce multimodal token load while
                # keeping the original captures and reference images untouched.
                from PIL import Image

                with tempfile.TemporaryDirectory(prefix=".qwen-vision-", dir=policy.cwd) as temporary:
                    resized = []
                    for index, path in enumerate(paths):
                        target = Path(temporary) / f"image-{index:02d}.jpg"
                        with Image.open(path) as original:
                            image = original.convert("RGB")
                            image.thumbnail((max_image_dimension, max_image_dimension), Image.Resampling.LANCZOS)
                            image.save(target, format="JPEG", quality=90, optimize=True)
                        resized.append(target)
                    result = await asyncio.to_thread(
                        vlm.ask, "vision", request_parts(resized),
                        json_object=json_mode, timeout=timeout_value,
                    )
            if cache_path and isinstance(result, str) and result and not result.startswith("Error:"):
                with _VISION_CACHE_LOCK:
                    cache = _load_vision_cache(Path(cache_path))
                    cache[cache_key] = {"result": result, "image_sha256": [
                        hashlib.sha256(path.read_bytes()).hexdigest() for path in paths
                    ]}
                    _write_vision_cache(Path(cache_path), cache)
            return result
        except PathDenied as error:
            return _blocked_path_result(error)
        except Exception as error:  # noqa: BLE001 - visual failure must reach the agent explicitly
            return f"Error: visual analysis failed: {type(error).__name__}: {error}"

    return [read, write, edit, glob, grep, ls, analyze_images]


def _validate_replacement(path: Path, content: str) -> str | None:
    """Keep a saved room recipe intact when an agent submits a truncated rewrite."""
    if path.name.casefold() != "room.py" or not path.is_file():
        return None
    current_size = path.stat().st_size
    replacement_size = len(content.encode("utf-8"))
    minimum_size = max(4096, current_size // 2)
    if current_size >= 16_384 and replacement_size < minimum_size:
        return (
            f"Error: refusing to replace the existing {current_size}-byte Room.py with a "
            f"suspiciously short {replacement_size}-byte rewrite. The saved recipe was preserved; "
            "use Edit for a focused change."
        )
    return None


def _atomic_write_text(path: Path, content: str) -> None:
    """Replace text files atomically so a process exit cannot leave a partial file."""
    temporary_name = None
    try:
        with NamedTemporaryFile(
            "w", encoding="utf-8", newline="", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as temporary:
            temporary_name = temporary.name
            temporary.write(content)
        _observe_edit(path, "edit.input")
        Path(temporary_name).replace(path)
        _observe_edit(path, "edit.output")
    finally:
        if temporary_name:
            Path(temporary_name).unlink(missing_ok=True)


def _blocked_path_result(error: PathDenied) -> str:
    """Treat sandbox boundaries as actionable guidance, not transient tool failures."""
    return (
        "BLOCKED: This path is outside the authorized workspace or is read-only. This is a policy "
        "boundary, not a transient failure. Do not retry or probe parent paths. Continue with files "
        f"inside the current room workspace. ({error})"
    )


def _missing_path_result(path: str, kind: str) -> str:
    """Treat an absent in-scope path as a recoverable lookup miss."""
    return (
        f"NOT_FOUND: No {kind} exists at `{path}` in the current workspace. Do not retry this exact "
        "path; use `ls .` and continue with an existing workspace file."
    )


def _compact_lines(lines: list[str], empty: str) -> str:
    selected = lines[:MAX_ERGEBNISSE]
    text = "\n".join(selected) or empty
    if len(lines) > len(selected):
        text += f"\n[showing {len(selected)} of {len(lines)} results]"
    if len(text) > MAX_AUSGABEZEICHEN:
        text = text[:MAX_AUSGABEZEICHEN] + "\n[output clipped; narrow the search]"
    return text


def _vision_cache_key(paths, question, labels, json_mode, max_image_dimension=None) -> str:
    payload = {
        "schema": 1,
        "model_route": "vision",
        "images": [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths],
        "question": question,
        "labels": labels,
        "json_mode": bool(json_mode),
    }
    if max_image_dimension is not None:
        payload["max_image_dimension"] = int(max_image_dimension)
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def _load_vision_cache(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("schema") == 1 and isinstance(data.get("entries"), dict):
            return data["entries"]
    except (OSError, ValueError, AttributeError):
        pass
    return {}


def _write_vision_cache(path: Path, entries: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"schema": 1, "entries": entries}, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)

def _observe_edit(path, stage):
    import os
    scene = os.getenv("LR_OBSERVE_SCENE")
    if not scene or path.name not in {"Room.py", "object.py", "textures.json", "manifest.json"}:
        return
    try:
        if path.is_file() and path.resolve().is_relative_to(Path(scene).resolve()):
            from stage_capture import observe
            observe(stage, path.parent if path.name == "Room.py" else None, extra=path)
    except Exception as exc:
        print(f"SPATIAL CAPTURE FAILED {stage}: {exc}", flush=True)
