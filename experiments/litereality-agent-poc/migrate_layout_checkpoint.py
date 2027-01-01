"""Migrate legacy layout data before the supported pipeline resume command.

The command accepts the pipeline scene root (``<output>/<scan>``). Layout files
live below the upstream ``paths.scene_data_dir(scan)`` object-init work tree;
pipeline stage records live at ``RunContext.state_path``. The journal is kept
beside that state file at ``<scene>/.litereality/layout_checkpoint_migration.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

PIN = "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"
FLOOR_POLICY = b"\nroom-twin-layout-floor-top-v1"
LEDGER = "layout_checkpoint_migration_v3.json"
LEGACY_LEDGER = "layout_checkpoint_migration.json"
MIGRATION_SCHEMA = "room-twin-layout-migration/3"
LAYOUT_POLICY = "room-twin-layout-v3"
INVALIDATED_STAGES = ("ingest", "reconstruct", "seed", "author", "publish", "simulate")
LAYOUT_ARTIFACTS = (
    "objects.pkl", "objects.pre_layout.pkl", "objects.extracted.pkl", "layout_baseline.json",
    "layout_report.json", "layout_validation.json", "layout_shell.json",
    "layout.html", "semantic_shell.json",
)
STALE_OUTPUTS = (
    Path("scene_init/scene_stage/room_init"),
    Path("realism_authoring"),
)
STALE_LAYOUT_REPORTS = (
    "layout_report.json", "layout_validation.json", "layout_shell.json",
    "layout.html", "semantic_shell.json",
)
STALE_SPATIAL_ATTESTATIONS = tuple(
    Path(".litereality/spatial_fidelity") / f"{stage}.json"
    for stage in INVALIDATED_STAGES
) + (Path(".litereality/reconciled_layout.json"),)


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


def _resolve_paths(scene_root: Path, scan: str, upstream_root: Path):
    """Use upstream composition/path helpers and reject mismatched scan roots."""
    sys.path.insert(0, str(upstream_root / "src"))
    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.scene_init import paths

    output_root = scene_root.parent.resolve()
    context = RunContext.resolve(scan, output_root=output_root)
    if context.scene_dir.resolve() != scene_root.resolve():
        raise RuntimeError(
            f"Pipeline scene root does not match scan/output root: {context.scene_dir}"
        )
    with patch.dict(os.environ, context.environment, clear=True):
        paths.set_scan(scan)
        scene_data = paths.scene_data_dir(scan).resolve()
    return context, scene_data


def _pre_layout_matches_baseline(scene_data: Path, pre_layout: Path, baseline: dict,
                                 upstream_root: Path) -> bool:
    """Prove the backup is the geometry represented by the immutable baseline."""
    sys.path.insert(0, str(upstream_root / "src"))
    from litereality_agent.pipeline.scene_init.layout.adapter import shell_from_scene_data

    with tempfile.TemporaryDirectory(prefix="room-twin-layout-check-") as temporary:
        probe = Path(temporary)
        shutil.copy2(pre_layout, probe / "objects.pkl")
        for name in ("walls.pkl", "floor.pkl", "wall_holes.pkl"):
            source = scene_data / name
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


def _atomic_copy(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".layout-restore-", suffix=".tmp", dir=destination.parent)
    os.close(fd)
    try:
        shutil.copy2(source, name)
        os.replace(name, destination)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def _move_once(source: Path, destination: Path, relative: str) -> None:
    if source.exists() and destination.exists():
        raise RuntimeError(
            f"Migration recovery found both source and quarantine for {relative}: "
            f"{source} / {destination}; preserve both and resolve manually."
        )
    if source.exists():
        destination.parent.mkdir(parents=True, exist_ok=True)
        os.replace(source, destination)
    elif not destination.exists():
        raise RuntimeError(
            f"Migration recovery cannot find planned artifact {relative} in either its "
            f"original or quarantine location; preserve the run and restore that artifact."
        )


def _architecture(scene_data):
    return {name: _sha256(scene_data / name) for name in ("walls.pkl", "wall_holes.pkl", "floor.pkl")}


def _valid_completed_ledger(ledger_path: Path, scene_root: Path, scene_data: Path,
                            upstream_root: Path | None = None,
                            state_path: Path | None = None) -> bool:
    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        quarantine = scene_root / ".layout-migrations" / ledger["migration_id"]
        required_hashes = ("extraction_sha256", "pre_layout_sha256", "baseline_sha256",
                           "legacy_objects_sha256", "objects_sha256")
        immutable_evidence_matches = (
            ledger.get("schema") == MIGRATION_SCHEMA
            and ledger.get("layout_policy") == LAYOUT_POLICY
            and ledger.get("phase") == "complete"
            and ledger.get("architecture") == _architecture(scene_data)
            and ledger.get("extraction_sha256") == _sha256(scene_data / "objects.extracted.pkl")
            and all(isinstance(ledger.get(name), str) and len(ledger[name]) == 64
                    for name in required_hashes)
            and ledger.get("pre_layout_sha256") == _sha256(scene_data / "objects.pre_layout.pkl")
            and ledger.get("baseline_sha256") == _sha256(scene_data / "layout_baseline.json")
            and _sha256(quarantine / "scene_data" / "objects.pkl.before-migration")
                == ledger.get("legacy_objects_sha256")
            and all((quarantine / relative).exists()
                    for relative in ledger.get("quarantine_items", []))
        )
        if not immutable_evidence_matches:
            return False
        if state_path is not None and state_path.is_file():
            state = json.loads(state_path.read_text(encoding="utf-8"))
            stages = state.get("stages", {})
            if any(isinstance(stages.get(name), dict)
                   and stages[name].get("status") in {"completed", "reused"}
                   for name in INVALIDATED_STAGES):
                return False
        if ledger.get("objects_sha256") == _sha256(scene_data / "objects.pkl"):
            return True
        # A rejected layout pass is allowed to reserialize the original objects.pkl while
        # preserving identical source geometry. Permit that failed diagnostic to be rerun,
        # but only when its saved report is explicitly unaccepted and the current geometry
        # still matches the immutable pre-layout baseline. Never bless changed object geometry.
        if upstream_root is None:
            return False
        report = json.loads((scene_data / "layout_report.json").read_text(encoding="utf-8"))
        validation = report.get("validation") or {}
        if validation.get("passed") is not False:
            return False
        baseline = json.loads((scene_data / "layout_baseline.json").read_text(encoding="utf-8"))
        return _pre_layout_matches_baseline(
            scene_data, scene_data / "objects.pkl", baseline, upstream_root
        )
    except (OSError, ValueError, TypeError, KeyError):
        return False


def _validate_legacy_ledger(ledger_path: Path, scene_root: Path, scene_data: Path) -> None:
    """A completed v2 journal may prove history, but can never authorize v3 reuse."""
    if not ledger_path.exists():
        return
    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        quarantine = scene_root / ".layout-migrations" / ledger["migration_id"]
        if ledger.get("schema") != "room-twin-layout-migration/2":
            raise RuntimeError("Legacy layout migration journal has an unsupported schema")
        if ledger.get("phase") != "complete":
            raise RuntimeError(
                "A previous layout migration is interrupted. Recover that journal before starting the v3 policy migration."
            )
        checks = (
            all(isinstance(ledger.get(name), str) and len(ledger[name]) == 64
                for name in ("extraction_sha256", "pre_layout_sha256", "baseline_sha256",
                             "legacy_objects_sha256", "objects_sha256")),
            ledger.get("pre_layout_sha256") == _sha256(scene_data / "objects.pre_layout.pkl"),
            ledger.get("baseline_sha256") == _sha256(scene_data / "layout_baseline.json"),
            ledger.get("extraction_sha256") == _sha256(scene_data / "objects.extracted.pkl"),
            _sha256(quarantine / "scene_data" / "objects.pkl.before-migration")
                == ledger.get("legacy_objects_sha256"),
            all((quarantine / relative).exists() for relative in ledger.get("quarantine_items", [])),
        )
        if not all(checks):
            raise RuntimeError("Legacy layout migration journal fingerprints or archive contents are stale")
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise RuntimeError(f"Legacy layout migration journal is corrupt; preserve artifacts: {exc}") from exc


def _has_stale_outputs(scene_root: Path) -> bool:
    return (any((scene_root / relative).exists() for relative in STALE_OUTPUTS)
            or any((scene_root / relative).exists() for relative in STALE_SPATIAL_ATTESTATIONS))


def migrate(scene_root: Path, upstream_root: Path, scan: str | None = None) -> str:
    """Return ``fresh``, ``current`` or ``migrated``; refuse ambiguous states."""
    scene_root = scene_root.resolve()
    upstream_root = upstream_root.resolve()
    scan = scan or scene_root.name
    if not (upstream_root / ".git").exists():
        raise RuntimeError(f"Pinned LiteReality-Agent checkout is missing: {upstream_root}")
    head = subprocess.run(["git", "-C", str(upstream_root), "rev-parse", "HEAD"],
                          check=True, capture_output=True, text=True).stdout.strip()
    if head != PIN:
        raise RuntimeError(f"Pinned LiteReality-Agent revision mismatch: {head}")

    context, scene_data = _resolve_paths(scene_root, scan, upstream_root)
    state_path = context.state_path
    ledger_path = state_path.parent / LEDGER
    legacy_ledger_path = state_path.parent / LEGACY_LEDGER
    from litereality_agent.pipeline.scene_init.layout.stage import layout_checkpoint_current
    from litereality_agent.pipeline.scene_init.ingest import merge_boxes

    _validate_legacy_ledger(legacy_ledger_path, scene_root, scene_data)
    if layout_checkpoint_current(scene_data):
        return "current"
    if _valid_completed_ledger(ledger_path, scene_root, scene_data, upstream_root, state_path):
        return "migrated"

    sentinel_paths = [scene_data / name for name in LAYOUT_ARTIFACTS]
    ledger_exists = ledger_path.exists()
    any_migration_ledger = ledger_exists or legacy_ledger_path.exists()
    state = None
    if state_path.exists():
        try:
            state = json.loads(state_path.read_text(encoding="utf-8"))
            if not isinstance(state.get("stages"), dict):
                raise ValueError("pipeline stage state is not an object")
        except (OSError, ValueError, TypeError) as exc:
            raise RuntimeError(f"Could not validate pipeline stage state; refusing migration: {exc}") from exc
    completed = set()
    if state:
        completed = {
            name for name, value in state["stages"].items()
            if isinstance(value, dict) and value.get("status") in {"completed", "reused"}
        }

    if not any_migration_ledger and not any(path.exists() for path in sentinel_paths):
        if completed.intersection(INVALIDATED_STAGES) or _has_stale_outputs(scene_root):
            raise RuntimeError(
                "Layout artifacts are absent but completed dependent stages or seed/authoring "
                "outputs exist; this is not a fresh run. Preserve the run and restore its "
                "scene-data checkpoint before resuming."
            )
        return "fresh"

    extracted = scene_data / "objects.extracted.pkl"
    pre_layout = scene_data / "objects.pre_layout.pkl"
    baseline_path = scene_data / "layout_baseline.json"
    report_path = scene_data / "layout_report.json"
    required = (extracted, pre_layout, baseline_path, scene_data / "objects.pkl", report_path)
    missing = [str(path) for path in required if not path.is_file()]
    if missing and not ledger_exists:
        raise RuntimeError("Conflicting/incomplete layout checkpoint; missing: " + ", ".join(missing))

    migration_id = hashlib.sha256(
        (str(scene_root) + "\0" + scan + "\0" + (_sha256(extracted) or "") + "\0"
         + (_sha256(pre_layout) or "") + "\0" + (_sha256(baseline_path) or "")
         + "\0" + LAYOUT_POLICY).encode("utf-8")
    ).hexdigest()[:20]
    quarantine = scene_root / ".layout-migrations" / migration_id
    backup_objects = quarantine / "scene_data" / "objects.pkl.before-migration"

    if ledger_exists:
        try:
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"Migration journal is corrupt at {ledger_path}; preserve artifacts and repair it: {exc}") from exc
        if (ledger.get("schema") != MIGRATION_SCHEMA
                or ledger.get("layout_policy") != LAYOUT_POLICY
                or ledger.get("migration_id") != migration_id
                or ledger.get("scene_data") != str(scene_data)):
            raise RuntimeError(f"Migration journal conflicts with this checkpoint: {ledger_path}")
        if ledger.get("phase") == "complete":
            raise RuntimeError("Migration ledger is marked complete but its fingerprints or stage invalidation disagree; do not resume until the checkpoint is inspected.")
    else:
        try:
            baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
            extracted_key = hashlib.sha256(extracted.read_bytes() + FLOOR_POLICY).hexdigest()
            if baseline.get("source_key") not in {extracted_key, _sha256(extracted)}:
                raise RuntimeError("Immutable layout baseline does not match extracted source bytes.")
            if not merge_boxes.policy_current(scene_data):
                raise RuntimeError("Box merge provenance is absent or incompatible; cannot safely reuse pre-layout geometry.")
            if not _pre_layout_matches_baseline(scene_data, pre_layout, baseline, upstream_root):
                raise RuntimeError("Pre-layout geometry does not match the immutable extraction baseline; refusing migration.")
            saved_report = json.loads(report_path.read_text(encoding="utf-8"))
            record = saved_report.get("layout_checkpoint", {})
            if record and record.get("policy") in {"room-twin-layout-v1", "room-twin-layout-v2"}:
                expected = {
                    "baseline_source_key": baseline.get("source_key"),
                    "baseline_sha256": _sha256(baseline_path),
                    "extraction_sha256": _sha256(extracted),
                    "pre_layout_sha256": _sha256(pre_layout),
                    "accepted_objects_sha256": _sha256(scene_data / "objects.pkl"),
                    "accepted_shell_sha256": _sha256(scene_data / "layout_shell.json"),
                }
                if any(record.get(name) != value for name, value in expected.items()):
                    raise RuntimeError(
                        "Existing legacy layout checkpoint fingerprints do not match; "
                        "preserve artifacts and inspect provenance before migrating."
                    )
            elif record and record.get("policy") not in {LAYOUT_POLICY}:
                raise RuntimeError("Existing layout checkpoint policy is unknown; refusing migration.")
            elif record and record.get("policy") == LAYOUT_POLICY:
                expected = {
                    "baseline_source_key": baseline.get("source_key"),
                    "baseline_sha256": _sha256(baseline_path),
                    "extraction_sha256": _sha256(extracted),
                    "pre_layout_sha256": _sha256(pre_layout),
                    "accepted_objects_sha256": _sha256(scene_data / "objects.pkl"),
                    "accepted_shell_sha256": _sha256(scene_data / "layout_shell.json"),
                }
                if any(record.get(name) != value for name, value in expected.items()):
                    raise RuntimeError("Current layout checkpoint fingerprints do not match; refusing migration.")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise RuntimeError(f"Layout provenance is incomplete; refusing migration: {exc}") from exc
        if state is None:
            raise RuntimeError("Pipeline state is missing; cannot safely invalidate dependent stages.")
        plan = [str(path) for path in STALE_OUTPUTS
                if (scene_root / path).exists()]
        plan.extend(
            str((scene_data / name).relative_to(scene_root))
            for name in STALE_LAYOUT_REPORTS if (scene_data / name).exists()
        )
        plan.extend(str(relative) for relative in STALE_SPATIAL_ATTESTATIONS
                    if (scene_root / relative).exists())
        plan = list(dict.fromkeys(plan))
        ledger = {
            "schema": MIGRATION_SCHEMA, "layout_policy": LAYOUT_POLICY, "phase": "prepared",
            "migration_id": migration_id, "scan": scan, "scene_data": str(scene_data),
            "architecture": _architecture(scene_data),
            "reason": "legacy layout policy is not proven current",
            "extraction_sha256": _sha256(extracted), "baseline_sha256": _sha256(baseline_path),
            "pre_layout_sha256": _sha256(pre_layout),
            "legacy_objects_sha256": _sha256(scene_data / "objects.pkl"),
            "quarantine_items": plan, "invalidated_stages": list(INVALIDATED_STAGES),
        }
        _atomic_json(ledger_path, ledger)

    # Validate immutable inputs on every recovery attempt before changing anything.
    if (_architecture(scene_data) != ledger.get("architecture")
            or _sha256(extracted) != ledger.get("extraction_sha256")
            or _sha256(pre_layout) != ledger.get("pre_layout_sha256")
            or _sha256(baseline_path) != ledger.get("baseline_sha256")):
        raise RuntimeError("Migration source fingerprints changed since preparation; preserve the journal and recover the original files.")

    for relative in ledger.get("quarantine_items", []):
        source = scene_root / relative
        destination = quarantine / relative
        _move_once(source, destination, relative)

    current_objects = _sha256(scene_data / "objects.pkl")
    if current_objects == ledger.get("legacy_objects_sha256"):
        if not backup_objects.exists():
            _atomic_copy(scene_data / "objects.pkl", backup_objects)
        elif _sha256(backup_objects) != ledger.get("legacy_objects_sha256"):
            raise RuntimeError("Quarantined legacy objects.pkl fingerprint disagrees; preserve both copies and inspect the migration.")
        _atomic_copy(pre_layout, scene_data / "objects.pkl")
    elif current_objects != _sha256(pre_layout):
        raise RuntimeError("objects.pkl is neither the recorded legacy file nor the verified pre-layout input; refusing overwrite.")

    state = json.loads(state_path.read_text(encoding="utf-8"))
    if not isinstance(state.get("stages"), dict):
        raise RuntimeError("Pipeline stage state changed to an invalid structure during migration.")
    for name in INVALIDATED_STAGES:
        state["stages"].pop(name, None)
    _atomic_json(state_path, state)

    ledger.update({
        "phase": "complete", "objects_sha256": _sha256(scene_data / "objects.pkl"),
        "quarantined_seed_author_and_layout_evidence": str(quarantine),
        "restored_from_pre_layout": True,
        "accepted_reference_invalidated": True,
        "layout_policy": LAYOUT_POLICY,
    })
    _atomic_json(ledger_path, ledger)
    return "migrated"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene_root", type=Path, help="<output-root>/<scan> pipeline scene directory")
    parser.add_argument("--scan", help="scan name (defaults to the scene-root leaf name)")
    parser.add_argument("--upstream-root", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = migrate(args.scene_root, args.upstream_root, args.scan)
    except Exception as exc:
        print(f"[layout-migration] ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"[layout-migration] {result}: {args.scene_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
