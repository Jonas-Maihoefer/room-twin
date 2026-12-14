"""Fingerprint fully validated procedural deliverables for safe checkpoint reuse."""

import hashlib
import json
import os
from pathlib import Path


VERSION = "room-twin-procedural-checkpoint/v1"
CHECKPOINT = ".room-twin-procedural-validation.json"


def _digest(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _files(directory, reference):
    glbs = sorted(directory.glob("*.glb"))
    previews = sorted((directory / "previews").glob("*.png"))
    if len(glbs) != 1 or len(previews) < 2:
        raise ValueError("A validated procedural asset needs one GLB and at least two previews")
    textures = sorted(path for path in (directory / "textures").rglob("*") if path.is_file())
    return [glbs[0], directory / "object.py", directory / "object.md", reference, *previews, *textures]


def checkpoint_current(directory, expected_reference=None):
    directory = Path(directory)
    try:
        data = json.loads((directory / CHECKPOINT).read_text(encoding="utf-8"))
        if data.get("schema") != VERSION or not data.get("reference"):
            return False
        if expected_reference is not None and Path(data["reference"]).resolve() != Path(expected_reference).resolve():
            return False
        files = _files(directory, Path(data["reference"]))
        return data.get("fingerprints") == {str(path.resolve()): _digest(path) for path in files}
    except (OSError, ValueError, TypeError, KeyError):
        return False


def publish_checkpoint(directory, reference):
    directory = Path(directory)
    reference = Path(reference)
    files = _files(directory, reference)
    record = {"schema": VERSION, "reference": str(reference.resolve()),
              "fingerprints": {str(path.resolve()): _digest(path) for path in files}}
    target = directory / CHECKPOINT
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(record, sort_keys=True, indent=2), encoding="utf-8")
    os.replace(temporary, target)
