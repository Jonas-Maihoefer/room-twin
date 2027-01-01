"""Validate private Office restart destinations before any supervisor writes."""
import hashlib
import json
import os
import sys
from pathlib import Path


def check_controls(root):
    for key in ("LR_IMAGE_BUDGET_LEDGER", "LR_VISION_CACHE", "LR_CANCEL_FILE"):
        if raw := os.getenv(key):
            path = Path(raw)
            if (not path.is_absolute() or path.resolve() != path or root not in path.parents
                    or path.is_dir() or ":" in str(path.relative_to(root))):
                raise ValueError(f"{key} must name a private file under LR_RESTART_ROOT")


def guard(scene, root, scan, mode="check"):
    root, scene = Path(root).absolute(), Path(scene).absolute()
    if root.resolve() != root or scene.resolve() != scene or scene != root / "output/office_room":
        raise ValueError("Expected private LR_RESTART_ROOT/output/office_room")
    if "office-room-supervised-20261214-01" in str(root).casefold():
        raise ValueError("Historical run is read-only")
    capture = scene / "capture/office_room"
    if Path(scan).resolve(strict=True) != capture:
        raise ValueError("Use the private capture")
    for folder, dirs, names in os.walk(root, onerror=_raise):
        for name in dirs + names:
            path = Path(folder) / name
            if (path.is_symlink() or path.is_junction()
                    or (path.is_file() and path.stat().st_nlink != 1)):
                raise ValueError(f"Linked restart data: {path}")
    package = json.loads((scene / "scene.json").read_text(encoding="utf-8"))
    roots = package["roots"]
    if (package["scan"] != scene.name or Path(roots["output"]) != scene.parent
            or Path(roots["final"]) != scene.parent or Path(roots["scans"]) != capture.parent
            or Path(package["capture"]["source"]) != capture):
        raise ValueError("External scene root or capture")
    for value in package["paths"].values():
        if Path(value).anchor or ".." in Path(value).parts or not (scene / value).resolve().is_relative_to(scene):
            raise ValueError("External serialized scene path")
    if mode == "fresh":
        from docs.restart_preflight.check import check_package
        check_package(scene)
    seed = scene / "scene_init/scene_stage/room_init"
    for relative, expected in {
        "room/Room.py": "103d93ab9d77e1c00b17a12e48652f227dc01515d1a28a55542571c1f6cad16e",
        "room_preview/Room.blend": "0e4b62c6ce0d2b4fdc6522032dada20bcb7641c38db117d765c7377885d4ebb9",
        "room_preview/Room.glb": "2fb1234621048bded5c691701dd53db2288bdd3c66cd073b999cd29e82081e87",
        "room_preview/spatial_evidence.json": "d2935a2be171dbb951dd103f2f9a8c523273812206259e7dd2fd091edf42aa65",
    }.items():
        with (seed / relative).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                raise ValueError(f"Office seed differs from accepted evidence: {relative}")
    baseline = scene / ".litereality/reconciled_layout.json"
    if hashlib.sha256(baseline.read_bytes()).hexdigest() != (
        "e190a799209c316ca1975d61bcc9e13f0489192966cb70fdc12490eec9e25573"
    ):
        raise ValueError("Expected the immutable accepted Office Room State B")


def _raise(error):
    raise error


if __name__ == "__main__":
    check_controls(Path(sys.argv[2]).absolute())
    guard(*sys.argv[1:])
