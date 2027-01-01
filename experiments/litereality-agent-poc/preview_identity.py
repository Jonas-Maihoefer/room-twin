"""Content identities for local object builds. Installed beside build_from_room."""
import hashlib
import json
import os
import tempfile
from pathlib import Path


def asset_name(name):
    if (not isinstance(name, str) or not name.strip() or name in {".", ".."}
            or any(c in name for c in "/\\:") or name.rstrip(" .") != name
            or Path(name).is_reserved()):
        raise ValueError(f"Unsafe asset name {name!r}")
    return name


def validate_assets(rows):
    names = [asset_name(row["object"]).casefold() for row in rows]
    if len(set(names)) != len(names):
        raise ValueError("Duplicate object in build manifest")


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inputs(obj, textures, name, procedural, blender, *, output=None, candidate=None):
    # A caller may build in the recipe directory. Other GLBs and build
    # records remain inputs, even when they have the same basename.
    excluded = set()
    if output is not None:
        excluded.update((output.absolute(), output.with_suffix(".build.json").absolute()))
    if candidate is not None:
        excluded.add(candidate.absolute())
    result = {"policy": 1, "id": asset_name(name), "procedural": procedural, "blender": str(blender)}
    for label, root in (("object", obj), ("textures", textures)):
        if label == "textures" and root == obj:
            continue
        result[label] = {}
        for path in sorted(root.rglob("*")):
            if path.resolve() != path.absolute():
                raise ValueError("Linked build dependency")
            if path.is_file() and path.absolute() not in excluded:
                result[label][path.relative_to(root).as_posix()] = digest(path)
    return result


def current(output, key):
    try:
        record = json.loads(output.with_suffix(".build.json").read_text(encoding="utf-8"))
        return record == {"inputs": key, "output": digest(output)} and "object.py" in key["object"]
    except (OSError, ValueError):
        return False


def save(output, key):
    with tempfile.NamedTemporaryFile(mode="w", dir=output.parent, delete=False) as stream:
        json.dump({"inputs": key, "output": digest(output)}, stream, sort_keys=True)
    os.replace(stream.name, output.with_suffix(".build.json"))
