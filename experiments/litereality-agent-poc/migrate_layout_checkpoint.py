"""Restore legacy layout inputs before the supported pipeline resume command."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

PIN = "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"
FLOOR_POLICY = b"\nroom-twin-layout-floor-top-v1"
LEDGER = "layout_checkpoint_migration.json"
INVALIDATED_STAGES = ("ingest", "reconstruct", "seed", "author", "publish", "simulate")


def _sha256(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".layout-migration-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(value, handle, indent=2, sort_keys=True)
            handle.write("\n")
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _pre_layout_matches_baseline(scene: Path, pre_layout: Path, baseline: dict,
                                upstream_root: Path) -> bool:
    """Prove the backup is the geometry represented by the immutable layout baseline."""
    import tempfile
    sys.path.insert(0, str(upstream_root / "src"))
    from litereality_agent.pipeline.scene_init.layout.adapter import shell_from_scene_data

    with tempfile.TemporaryDirectory(prefix="room-twin-layout-check-") as temporary:
        probe = Path(temporary)
        shutil.copy2(pre_layout, probe / "objects.pkl")
        for name in ("walls.pkl", "floor.pkl", "wall_holes.pkl"):
            source = scene / name
            if source.is_file():
                shutil.copy2(source, probe / name)
        source_shell = baseline.get("shell")
        if not isinstance(source_shell, dict):
            return False
        restored_shell = shell_from_scene_data(probe)
        expected = source_shell.get("objects")
        actual = restored_shell.get("objects")
        if not isinstance(expected, dict) or not isinstance(actual, dict) or set(expected) != set(actual):
            return False
        for object_id, before in expected.items():
            after = actual[object_id]
            for field in ("center", "size"):
                left, right = before.get(field), after.get(field)
                if not isinstance(left, list) or not isinstance(right, list) or len(left) != len(right):
                    return False
                if any(abs(float(a) - float(b)) > 1e-4 for a, b in zip(left, right)):
                    return False
            if abs(float(before.get("yaw", 0.0)) - float(after.get("yaw", 0.0))) > 0.02:
                return False
    return True


def migrate(scene: Path, upstream_root: Path) -> str:
    """Return `current`, `migrated`, or raise when compatibility cannot be proven."""
    scene = scene.resolve()
    upstream_root = upstream_root.resolve()
    if not (upstream_root / ".git").exists():
        raise RuntimeError(f"Pinned LiteReality-Agent checkout is missing: {upstream_root}")
    import subprocess

    head = subprocess.run(["git", "-C", str(upstream_root), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()
    if head != PIN:
        raise RuntimeError(f"Pinned LiteReality-Agent revision mismatch: {head}")
    sys.path.insert(0, str(upstream_root / "src"))
    from litereality_agent.pipeline.scene_init.layout.stage import layout_checkpoint_current
    from litereality_agent.pipeline.scene_init.ingest import merge_boxes

    if layout_checkpoint_current(scene):
        return "current"
    try:
        ledger = json.loads((scene / LEDGER).read_text(encoding="utf-8"))
        if (ledger.get("schema") == "room-twin-layout-migration/1"
                and ledger.get("objects_sha256") == _sha256(scene / "objects.pkl")
                and ledger.get("pre_layout_sha256") == _sha256(scene / "objects.pre_layout.pkl")
                and ledger.get("baseline_sha256") == _sha256(scene / "layout_baseline.json")
                and ledger.get("merge_review_sha256") == _sha256(scene / "merge_review.json")):
            return "migrated"
    except (OSError, ValueError, TypeError):
        pass
    report_path = scene / "layout_report.json"
    if not report_path.is_file():
        ledger_path = scene / LEDGER
        try:
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
            if (ledger.get("schema") == "room-twin-layout-migration/1"
                    and ledger.get("objects_sha256") == _sha256(scene / "objects.pkl")
                    and ledger.get("pre_layout_sha256") == _sha256(scene / "objects.pre_layout.pkl")
                    and ledger.get("baseline_sha256") == _sha256(scene / "layout_baseline.json")):
                return "migrated"
        except (OSError, ValueError, TypeError):
            pass
        raise RuntimeError("Layout checkpoint has no report or verifiable migration ledger; refusing resume.")

    extracted = scene / "objects.extracted.pkl"
    pre_layout = scene / "objects.pre_layout.pkl"
    baseline_path = scene / "layout_baseline.json"
    required = (extracted, pre_layout, baseline_path, scene / "objects.pkl")
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise RuntimeError("Cannot establish original layout input; missing: " + ", ".join(missing))
    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        extracted_key = hashlib.sha256(extracted.read_bytes() + FLOOR_POLICY).hexdigest()
        raw_key = _sha256(extracted)
        if baseline.get("source_key") not in {extracted_key, raw_key}:
            raise RuntimeError("Immutable layout baseline does not match extracted source bytes.")
        if not merge_boxes.policy_current(scene):
            raise RuntimeError("Box merge provenance is absent or incompatible; cannot safely reuse pre-layout geometry.")
        if not _pre_layout_matches_baseline(scene, pre_layout, baseline, upstream_root):
            raise RuntimeError("Pre-layout geometry does not match the immutable extraction baseline; refusing migration.")
        saved_report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise RuntimeError(f"Layout provenance is incomplete; refusing migration: {exc}") from exc

    # Current checkpoints were ruled out above. A legacy/rejected report is never treated as proof.
    # The pre-layout copy is accepted only with an extraction-baseline identity and current merge policy.
    if saved_report.get("layout_checkpoint", {}).get("policy") == "room-twin-layout-v1":
        raise RuntimeError("Layout checkpoint claims current policy but its geometry hashes do not match; refusing migration.")
    state_path = scene / ".litereality" / "pipeline.json"
    state = None
    if state_path.is_file():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            if not isinstance(state.get("stages"), dict):
                raise ValueError("pipeline stage state is not an object")
        except (OSError, ValueError, TypeError) as exc:
            raise RuntimeError(f"Could not validate pipeline stage state; refusing migration: {exc}") from exc
    migration_id = hashlib.sha256(
        (_sha256(extracted) + _sha256(pre_layout) + _sha256(baseline_path)).encode("ascii")
    ).hexdigest()[:20]
    quarantine = scene / ".layout-migrations" / migration_id
    quarantine.mkdir(parents=True, exist_ok=True)
    for relative in (Path("scene_init") / "scene_stage" / "room_init", Path("realism_authoring")):
        source = scene / relative
        destination = quarantine / relative
        if source.exists():
            if destination.exists():
                raise RuntimeError(f"Both stale checkpoint and quarantine exist: {source} / {destination}")
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
    shutil.copy2(pre_layout, scene / "objects.pkl")
    if state is not None:
        for name in INVALIDATED_STAGES:
            state["stages"].pop(name, None)
        _atomic_json(state_path, state)

    ledger = {
        "schema": "room-twin-layout-migration/1",
        "reason": "legacy layout policy is not proven current",
        "extraction_sha256": _sha256(extracted),
        "baseline_sha256": _sha256(baseline_path),
        "pre_layout_sha256": _sha256(pre_layout),
        "objects_sha256": _sha256(scene / "objects.pkl"),
        "merge_review_sha256": _sha256(scene / "merge_review.json"),
        "restored_from_pre_layout": True,
        "quarantined_seed_and_author_outputs": str(quarantine),
        "invalidated_stages": list(INVALIDATED_STAGES),
    }
    _atomic_json(scene / LEDGER, ledger)
    for name in ("layout_report.json", "layout_validation.json", "layout_shell.json", "layout.html"):
        (scene / name).unlink(missing_ok=True)
    return "migrated"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path, help="<output-root>/<scan> pipeline scene directory")
    parser.add_argument("--upstream-root", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = migrate(args.scene, args.upstream_root)
    except Exception as exc:
        print(f"[layout-migration] ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"[layout-migration] {result}: {args.scene}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
