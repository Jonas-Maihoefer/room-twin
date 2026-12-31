"""Fingerprint fully validated procedural deliverables for safe checkpoint reuse."""

import hashlib
import json
import os
import tempfile
from pathlib import Path


VERSION = "room-twin-procedural-checkpoint/v2"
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


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Duplicate checkpoint key")
    return result


def routed_reference(work, scan, name, reference):
    """Treat a legacy absolute prefix only as metadata, never as an IO target."""
    work = Path(work).resolve()
    for part in (scan, name):
        if not part or part in (".", "..") or Path(part).name != part or ":" in part:
            raise ValueError("Invalid route identity")
    path = Path(reference)
    suffix = Path("object_refs", scan, name, "reference_1024.png")
    if ".." in path.parts:
        raise ValueError("Parent traversal in routed reference")
    if path.parts[-4:] == suffix.parts:
        local = work / suffix
        if local.resolve() != local:
            raise ValueError("Linked reference outside expected route")
        return local
    if "object_refs" in path.parts or "opening_refs" in path.parts:
        raise ValueError("Wrong reference for routed object")
    return path  # standalone jobs bind the exact external read-only source


def _identity(directory, reference):
    if directory.is_symlink() or directory.resolve() != directory.absolute():
        raise ValueError("Linked procedural directory")
    directory = directory.resolve()
    reference = Path(reference).absolute()
    if reference.resolve() != reference or ".." in reference.parts:
        raise ValueError("Linked or escaping procedural reference")
    files = _files(directory, reference)
    if any(p.resolve() != p for p in files):
        raise ValueError("Linked asset dependency")
    record = {"schema": VERSION, "object": directory.name,
              "reference": str(reference), "reference_sha256": _digest(reference),
              "fingerprints": {p.relative_to(directory).as_posix(): _digest(p)
                               for p in files if p != reference}}
    if directory.parent.name == "reconstructed_objs":
        root = directory.parent.parent
        work = root / "object_init"
        if reference.is_relative_to(work):
            kind, scan, name, filename = reference.relative_to(work).parts
            if (kind not in ("opening_refs", "object_refs") or name != directory.name
                    or filename != "reference_1024.png" or files[0].stem != name):
                raise ValueError("Reference and procedural asset disagree")
            record["reference"] = reference.relative_to(root).as_posix()
            data = work / "input" / "scene_data" / scan
            source = data / ("wall_holes.pkl" if kind == "opening_refs" else "objects.pkl")
            record["geometry"] = _digest(source)
            if kind == "object_refs":
                routing = work / "routing" / "routing_manifest.json"
                rows = json.loads(routing.read_text(encoding="utf-8"), object_pairs_hook=_unique)["scans"][scan]
                row, = [r for r in rows if r["name"] == name]
                if row["route"] != "procedural" or routed_reference(work, scan, name, row["reference"]) != reference:
                    raise ValueError("Incompatible procedural route")
                record["category"] = row["category"]
    return record


def _legacy_matches(directory, reference, data, current):
    # v1 did not bind geometry. Only the independently inventoried Office assets
    # can be carried forward. Never dereference a serialized historical path.
    if _digest(directory / CHECKPOINT) not in {
        "aab23386dfc206bb2328941597ca1256398e1d0a6434b161083ce02000869bd6",
        "a54d90b29be260021562cbf5e3a6b7a0d52c2c076fe80f2fcbdf241fb9adc455",
        "76f6bc952d18d65050365ad7af8d4824fd9a88e9a91f79619a07f9b69d953991",
        "92d325135eca02d3221acf06f66b6e3adc7028a1c9d043d117cdee38c8fc1212",
    }:
        return False
    root = directory.parent.parent
    if current.get("geometry") not in {
        "a027009f2defbb73d97d21f4039e3e2c9d8452d0ba104ef2231571cca378a4c2",
        "04eeaa17acb5970304f4d7c28a011ac968f619404794fe9c8f5da28b0d47254d",
    } or _digest(root / "object_init/routing/routing_manifest.json") != (
        "13a829c473fd1c576a5f1b40a16f7e1bea3d7c5bf70f374470d3fc2010a78688"
    ):
        return False
    old_root = Path(data["reference"]).parents[4]
    expected = {str(old_root / p.relative_to(root)): _digest(p) for p in _files(directory, reference)}
    return data["fingerprints"] == expected


def checkpoint_current(directory, expected_reference=None):
    directory = Path(directory).absolute()
    try:
        data = json.loads((directory / CHECKPOINT).read_text(encoding="utf-8"), object_pairs_hook=_unique)
        reference = Path(expected_reference or data["reference"])
        if not reference.is_absolute():
            reference = directory.parent.parent / reference
        current = _identity(directory, reference)
        if data.get("schema") == "room-twin-procedural-checkpoint/v1":
            return _legacy_matches(directory, reference, data, current)
        return current == data
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError):
        return False


def publish_checkpoint(directory, reference):
    directory = Path(directory)
    record = _identity(directory, reference)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directory, delete=False) as stream:
        json.dump(record, stream, sort_keys=True, indent=2)
    os.replace(stream.name, directory / CHECKPOINT)
