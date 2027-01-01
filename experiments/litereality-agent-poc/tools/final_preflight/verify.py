"""Read-only checks for two private installations and fresh State B geometry."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

PIN = "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"
STATE_B = "58b3aea22386a8872f8764e2da0c420030b65d37d83bf86db583c4d33f99cac2"


def hashes(root):
    revision = subprocess.check_output(
        ["git", "-C", root, "rev-parse", "HEAD"], text=True
    ).strip()
    if revision != PIN:
        raise ValueError(f"Unexpected upstream revision in {root}")
    result = {}
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if rel.parts[0] == ".git" or "__pycache__" in rel.parts:
            continue
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"Linked dependency at {path}")
        if path.is_file():
            with path.open("rb") as stream:
                result[rel] = hashlib.file_digest(stream, "sha256").hexdigest()
    return result


def verify(scene, fresh, installed, reference):
    from spatial_fidelity.pipeline import _compiled_evidence, load_baseline, compare, Policy
    from litereality_agent.pipeline import runner

    if installed.samefile(reference) or not Path(runner.__file__).resolve().is_relative_to(
        installed / "src"
    ):
        raise ValueError("Expected distinct checkouts and imports from the installed adapter")
    actual, expected = hashes(installed), hashes(reference)
    changed = [str(k) for k in actual.keys() | expected.keys()
               if actual.get(k) != expected.get(k)]
    if changed:
        raise ValueError(f"Installation differs from clean reference: {sorted(changed)[:10]}")
    preview = scene / "scene_init/scene_stage/room_init/room_preview"
    saved = preview / "spatial_evidence.json"
    if fresh.samefile(saved) or json.loads(fresh.read_bytes()) != json.loads(saved.read_bytes()):
        raise ValueError("Supply a separate matching Blender extraction")
    snapshot = _compiled_evidence(fresh, preview / "Room.blend",
                                  preview / "room_layout.json", preview / "manifest.json")
    baseline = load_baseline(scene / ".litereality/reconciled_layout.json")
    report = compare(baseline, snapshot, Policy.strict())
    if not report["passed"] or report["baseline_fingerprint"] != STATE_B:
        raise ValueError("Strict State B comparison failed")
    print(json.dumps(dict(files=len(actual), fingerprint=STATE_B,
                          counts=report["checked_counts"], strict=True)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("scene", "fresh", "installed", "reference"):
        parser.add_argument(name, type=Path)
    verify(*(path.resolve(strict=True) for path in vars(parser.parse_args()).values()))
