"""Fail-closed spatial fidelity gate used by the pinned pipeline installer.

The original RoomPlan capture is the only baseline source.  Stage attestations are
recomputed from their current inputs and outputs, so a stale report cannot make a
checkpoint reusable.
"""
from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

from .core import (
    BaselineError, Policy, _angle, _canonical_hash, compare, from_room_layout, from_roomplan,
    from_shell, load_baseline, save_baseline,
)

PIN = "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"
VALIDATOR = "room-twin-spatial-fidelity/4"
BASELINE_NAME = "spatial_baseline.json"
RECONCILED_NAME = "reconciled_layout.json"
LAYOUT_POLICY_VERSION = "room-twin-layout-v3"
IDENTITY_MAP = Path(__file__).parent / "tests" / "fixtures" / "kitchen-identity-map.json"
ATTACHMENTS = Path(__file__).parent / "tests" / "fixtures" / "kitchen-attachments.json"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _literal_shell(path: Path) -> dict:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == "SHELL" for target in node.targets
        ):
            value = ast.literal_eval(node.value)
            if not isinstance(value, dict):
                raise ValueError(f"SHELL in {path} is not a mapping")
            return value
    raise ValueError(f"No literal SHELL assignment found in {path}")


def ensure_baseline(capture_dir: Path, state_dir: Path, evidence_dir: Path | None = None) -> tuple[dict, str]:
    """Create the source baseline once; refuse changed sources or mapping inputs."""
    room_path = capture_dir / "room.json"
    metadata_path = capture_dir / "metadata.json"
    usdz_path = next((path for path in (capture_dir / "room.usdz", capture_dir / "roomplan" / "room.usdz")
                      if path.is_file()), None)
    if not room_path.is_file() and usdz_path is None:
        raise RuntimeError(f"Spatial fidelity requires the original RoomPlan room.json or room.usdz: {capture_dir}")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8")) if metadata_path.is_file() else {}
    source_files = [room_path, IDENTITY_MAP, ATTACHMENTS] if room_path.is_file() else []
    if metadata_path.is_file():
        source_files.append(metadata_path)
    if usdz_path is not None:
        source_files.append(usdz_path)
    mesh_path = capture_dir / "mesh.obj"
    if mesh_path.is_file():
        source_files.append(mesh_path)
    fingerprints = {p.name: "sha256:" + sha256(p) for p in source_files}
    if evidence_dir is not None:
        frames = sorted(evidence_dir.glob("frame_*.jpg"))
        if not frames:
            raise RuntimeError(f"RGB-D source evidence has no frame_*.jpg files: {evidence_dir}")
        evidence_files = []
        for image in frames:
            stem = image.stem
            evidence_files.extend((image, evidence_dir / f"{stem}.json",
                                   evidence_dir / f"depth_{stem.rsplit('_', 1)[-1]}.png",
                                   evidence_dir / f"conf_{stem.rsplit('_', 1)[-1]}.png"))
        missing = [str(path) for path in evidence_files if not path.is_file()]
        if missing:
            raise RuntimeError(f"RGB-D source evidence is incomplete; missing {len(missing)} frame artifacts, first: {missing[0]}")
        fingerprints.update({f"rgbd/{p.name}": "sha256:" + sha256(p) for p in evidence_files})
    source_id = metadata.get("scanID", capture_dir.name)
    if room_path.is_file():
        snapshot = from_roomplan(
            json.loads(room_path.read_text(encoding="utf-8")), source_id=source_id, metadata=metadata,
            identity_map=json.loads(IDENTITY_MAP.read_text(encoding="utf-8")),
            attachments=json.loads(ATTACHMENTS.read_text(encoding="utf-8")), source_fingerprints=fingerprints,
        )
        method = "original RoomPlan JSON with explicit UUID mapping"
    else:
        from .usdz_source import read_roomplan_usdz

        snapshot = read_roomplan_usdz(usdz_path, source_id=source_id, fingerprints=fingerprints)
        method = "original RoomPlan USDZ parametric prims and composed transforms"
    # Keep older USDZ derivations available as evidence when the source adapter
    # expands its measurements. This is a new derivation from the same raw scan.
    baseline_path = state_dir / (BASELINE_NAME if room_path.is_file() else "spatial_baseline.usdz-v2.json")
    if baseline_path.is_file():
        # A validator upgrade changes provenance, but must not rewrite a create-once
        # source baseline. Reuse it only when the raw source fingerprints, source ID,
        # and complete canonical geometry still match exactly. A new measurement is
        # a separately versioned baseline, never an in-place replacement.
        existing = load_baseline(baseline_path)
        if (existing.get("source_id") != snapshot.get("source_id")
                or existing.get("source_fingerprints") != fingerprints
                or existing.get("geometry") != snapshot):
            raise BaselineError("immutable baseline already exists with different source or geometry")
        return existing, existing["baseline_fingerprint"]
    fp = save_baseline(baseline_path, snapshot, provenance={
        "method": method,
        "source_files": {p.name: str(p.resolve()) for p in source_files},
        "upstream_revision": PIN,
        "validator": VALIDATOR,
    })
    return load_baseline(baseline_path), fp


def _candidate_path(scene_dir: Path, stage: str) -> Path:
    if stage in {"ingest", "reconstruct"}:
        return (scene_dir / "scene_init" / "obj_stage" / "object_init" / "input"
                / "scene_data" / scene_dir.name / "layout_shell.json")
    if stage == "seed":
        return scene_dir / "scene_init" / "scene_stage" / "room_init" / "room" / "Room.py"
    if stage in {"author", "publish"}:
        return scene_dir / "realism_authoring" / "room" / "Room.py"
    raise ValueError(f"no spatial gate defined for stage {stage!r}")


def _compiled_paths(scene_dir: Path, stage: str) -> tuple[Path, Path]:
    base = scene_dir / "scene_init" / "scene_stage" / "room_init" if stage == "seed" else scene_dir / "realism_authoring"
    return base / "room_preview" / "room_layout.json", base / "room_preview" / "manifest.json"


def _layout_scene_data(scene_dir: Path) -> Path:
    return (scene_dir / "scene_init" / "obj_stage" / "object_init" / "input"
            / "scene_data" / scene_dir.name)


def _upstream_layout_checkpoint_current(scene_data: Path) -> bool:
    """Use the pinned install's content-bound layout checkpoint guard."""
    from litereality_agent.pipeline.scene_init.layout.stage import layout_checkpoint_current

    return bool(layout_checkpoint_current(scene_data))


def _inspect_upstream_layout(scene_data: Path) -> dict:
    """Re-run the deterministic geometric acceptance check before trusting State B."""
    from litereality_agent.pipeline.scene_init.layout.validation import inspect_layout

    result = inspect_layout(scene_data)
    if not isinstance(result, dict) or result.get("passed") is not True:
        raise RuntimeError("Upstream layout geometric validation did not pass")
    return result


def _layout_artifact_fingerprints(scene_data: Path) -> dict[str, str]:
    names = (
        "objects.extracted.pkl", "objects.pre_layout.pkl", "objects.pkl",
        "layout_baseline.json", "layout_report.json", "layout_validation.json",
        "layout_shell.json",
    )
    required = {"objects.extracted.pkl", "objects.pre_layout.pkl", "objects.pkl",
                "layout_baseline.json", "layout_report.json", "layout_shell.json"}
    missing = [name for name in sorted(required) if not (scene_data / name).is_file()]
    if missing:
        raise RuntimeError("Accepted layout evidence is incomplete: " + ", ".join(missing))
    return {name: "sha256:" + sha256(scene_data / name)
            for name in names if (scene_data / name).is_file()}


def _correction_records(source: dict, accepted: dict, layout_report: dict,
                        report_fingerprint: str) -> list[dict]:
    """Describe every accepted object delta without representing it as human approval."""
    source_geometry = source.get("geometry", source)
    accepted_geometry = accepted.get("geometry", accepted)
    calls = layout_report.get("agent_calls")
    method = ("deterministic-with-agent-assistance" if isinstance(calls, int) and calls > 0
              else "deterministic" if isinstance(calls, int)
              else "accepted-layout-solver-output; method not distinguished by evidence")
    records = []
    for collection in ("objects", "openings"):
        original = source_geometry.get(collection, {})
        corrected = accepted_geometry.get(collection, {})
        if not isinstance(original, dict) or not isinstance(corrected, dict):
            continue
        for entity_id, before in original.items():
            after = corrected.get(entity_id)
            if not isinstance(before, dict) or not isinstance(after, dict):
                continue
            old_position, new_position = before.get("position"), after.get("position")
            old_dimensions, new_dimensions = before.get("dimensions"), after.get("dimensions")
            old_rotation, new_rotation = before.get("rotation_matrix"), after.get("rotation_matrix")
            changed = (old_position != new_position or old_dimensions != new_dimensions
                       or old_rotation != new_rotation)
            if not changed:
                continue
            horizontal = vertical = None
            if isinstance(old_position, list) and isinstance(new_position, list) and len(old_position) == len(new_position) == 3:
                horizontal = math.hypot(new_position[0] - old_position[0], new_position[1] - old_position[1])
                vertical = abs(new_position[2] - old_position[2])
            size_changes = []
            if isinstance(old_dimensions, list) and isinstance(new_dimensions, list) and len(old_dimensions) == len(new_dimensions):
                size_changes = [
                    {"axis": axis, "original_m": old, "accepted_m": new,
                     "relative_change": (new - old) / old if old else None}
                    for axis, old, new in zip(("local_x", "local_y", "local_z"), old_dimensions, new_dimensions)
                ]
            records.append({
                "collection": collection,
                "source_identity": before.get("source_uuid") or before.get("id") or entity_id,
                "instance_id": entity_id,
                "method": method,
                "original_position": old_position,
                "accepted_position": new_position,
                "horizontal_displacement_m": horizontal,
                "vertical_displacement_m": vertical,
                "original_dimensions": old_dimensions,
                "accepted_dimensions": new_dimensions,
                "dimension_changes": size_changes,
                "original_orientation": old_rotation,
                "accepted_orientation": new_rotation,
                "rotation_difference_deg": _angle(old_rotation, new_rotation),
                "layout_report_sha256": report_fingerprint,
            })
    return records


def _atomic_immutable_json(path: Path, body: dict) -> dict:
    """Publish a create-once JSON artifact atomically and reject conflicting writers."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(body)
    payload["baseline_fingerprint"] = _canonical_hash(body)
    encoded = (json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp",
                                                   dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(encoded)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            # A same-volume hard link publishes the complete bytes without replacing an
            # existing immutable reference. If the filesystem cannot provide this, fail closed.
            os.link(temporary, path)
        except FileExistsError:
            existing = load_baseline(path)
            if existing.get("baseline_fingerprint") != payload["baseline_fingerprint"]:
                raise RuntimeError("A different reconciled-layout reference already exists")
            return existing
        except OSError as exc:
            if path.exists():
                existing = load_baseline(path)
                if existing.get("baseline_fingerprint") == payload["baseline_fingerprint"]:
                    return existing
            raise RuntimeError(f"Could not atomically create the reconciled-layout reference: {exc}") from exc
        return load_baseline(path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def _stable_layout_artifact_fingerprints(fingerprints: Any) -> dict[str, str] | None:
    """Return geometry-bearing inputs; the diagnostic report may be reserialized."""
    if not isinstance(fingerprints, dict):
        return None
    return {name: value for name, value in fingerprints.items()
            if name != "layout_report.json"}


def _establish_reconciled_reference(state_dir: Path, source: dict, candidate: dict,
                                    source_result: dict, layout_validation: dict,
                                    layout_artifacts: dict[str, str], layout_report: dict) -> dict:
    """Persist State B only after the actual upstream checkpoint and validations pass."""
    if source_result.get("passed") is not True or layout_validation.get("passed") is not True:
        raise RuntimeError("Cannot establish reconciled layout without both fidelity and layout validation")
    source_fp = source.get("baseline_fingerprint")
    if not isinstance(source_fp, str) or not source_fp:
        raise RuntimeError("Original source baseline has no verified fingerprint")
    report_path_hash = layout_artifacts.get("layout_report.json")
    report_fingerprint = report_path_hash.removeprefix("sha256:") if report_path_hash else None
    body = {
        "schema": "room-twin-spatial-baseline/v1",
        "reference_type": "validated-reconciled-layout",
        "source_id": source.get("source_id"),
        "source_fingerprints": source.get("source_fingerprints", {}),
        "geometry": candidate,
        "provenance": {
            "source_baseline_fingerprint": source_fp,
            "accepted_geometry_fingerprint": _canonical_hash(candidate),
            "layout_policy_version": LAYOUT_POLICY_VERSION,
            "layout_policy": {
                "horizontal_m": 0.60, "vertical_m": 0.08,
                "dimension_relative": {"tables_desks_chairs_sofas_beds": 0.15,
                                        "other_categories": 0.35},
                "rotation_limit": None,
            },
            "layout_artifact_fingerprints": layout_artifacts,
            "source_to_layout_validation": source_result,
            "geometric_layout_validation": layout_validation,
            "corrections": _correction_records(source, {"geometry": candidate}, layout_report,
                                               report_fingerprint or "unknown"),
            "layout_report_sha256": report_path_hash,
        },
    }
    path = state_dir / RECONCILED_NAME
    if path.is_file():
        existing = _load_reconciled_reference(state_dir, source, layout_artifacts)
        if (existing.get("source_id") != source.get("source_id")
                or existing.get("source_fingerprints") != source.get("source_fingerprints")
                or existing.get("geometry") != candidate):
            raise RuntimeError("A different reconciled-layout reference already exists")
        # Preserve the first immutable provenance record when the pipeline rewrites
        # only its diagnostic layout report after publishing the same accepted layout.
        return existing
    return _atomic_immutable_json(path, body)


def _load_reconciled_reference(state_dir: Path, source: dict,
                               layout_artifacts: dict[str, str]) -> dict:
    path = state_dir / RECONCILED_NAME
    reference = load_baseline(path)
    provenance = reference.get("provenance")
    source_validation = provenance.get("source_to_layout_validation") if isinstance(provenance, dict) else None
    layout_validation = provenance.get("geometric_layout_validation") if isinstance(provenance, dict) else None
    if (reference.get("reference_type") != "validated-reconciled-layout"
            or not isinstance(provenance, dict)
            or provenance.get("layout_policy_version") != LAYOUT_POLICY_VERSION
            or provenance.get("source_baseline_fingerprint") != source.get("baseline_fingerprint")
            or provenance.get("accepted_geometry_fingerprint") != _canonical_hash(reference.get("geometry"))
            or _stable_layout_artifact_fingerprints(provenance.get("layout_artifact_fingerprints", {}))
                != _stable_layout_artifact_fingerprints(layout_artifacts)
            or not isinstance(source_validation, dict) or source_validation.get("passed") is not True
            or not isinstance(layout_validation, dict) or layout_validation.get("passed") is not True):
        raise RuntimeError("Reconciled-layout provenance is stale, incomplete, or bound to another source")
    return reference


def _assemble_layout_candidate(context: Any, overlay: Path, shell: dict) -> tuple[dict, list[Path]]:
    """Measure the same architecture and object overlay that the seed exporter consumes."""
    if "walls" in shell and "openings" in shell:
        return shell, []
    from litereality_agent.room_ops.export import export_room

    scan = context.scan
    source = export_room.config.resolve_usdz(scan)
    copied = export_room.config.object_init_dir(scan) / "input" / "usdz_files" / f"{scan}.usdz"
    if copied.is_file() and copied != source:
        if sha256(copied) != sha256(source):
            raise RuntimeError("The pipeline's RoomPlan USDZ copy differs from the seed export source")
        source = copied
    shell = export_room.extract_shell_json(source)
    refs = export_room.config.object_init_dir(scan) / "object_refs" / scan
    markers = sorted(refs.glob("*/members.json"))
    export_room._apply_shell_merges(shell, scan)
    export_room._apply_layout(shell, scan)
    # Per-member measurements belong to the overlay even when the seed carries a union.
    for object_id, record in json.loads(overlay.read_text(encoding="utf-8"))["objects"].items():
        if object_id in shell["objects"] and record.get("merged_members"):
            shell["objects"][object_id]["merged_members"] = record["merged_members"]
    return shell, [source, *markers]


def _compiled_evidence(path: Path, blend_path: Path, layout_path: Path, manifest_path: Path) -> dict:
    """Load evidence only when it is cryptographically bound to the exact compiled inputs."""
    if not path.is_file():
        raise RuntimeError(f"compiled Blender spatial evidence is missing: {path}")
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or payload.get("schema") != "room-twin-compiled-spatial-evidence/v1":
        raise RuntimeError("compiled Blender spatial evidence schema is missing or unsupported")
    artifact = payload.get("artifact") or {}
    if not blend_path.is_file() or artifact.get("path") != blend_path.name or artifact.get("sha256") != "sha256:" + sha256(blend_path):
        raise RuntimeError("compiled Blender spatial evidence does not match the current Room.blend artifact")
    if payload.get("layout_sha256") != "sha256:" + sha256(layout_path):
        raise RuntimeError("compiled Blender spatial evidence does not match the current room_layout.json")
    if not manifest_path.is_file() or payload.get("manifest_sha256") != "sha256:" + sha256(manifest_path):
        raise RuntimeError("compiled Blender spatial evidence does not match the current manifest.json")
    snapshot = payload.get("snapshot")
    if not isinstance(snapshot, dict) or snapshot.get("schema") != "room-twin-spatial-snapshot/v1":
        raise RuntimeError("compiled Blender spatial evidence has no canonical geometry snapshot")
    if snapshot.get("evidence") != "evaluated_blender_meshes":
        raise RuntimeError("compiled evidence was not extracted from evaluated Blender meshes")
    return snapshot


def validate_checkpoint(context: Any, stage: str, *, write_report: bool = True) -> dict:
    """Validate the relevant geometry for a stage; any missing evidence fails closed."""
    state_dir = Path(context.state_path).parent
    source_dir = Path(os.environ.get("LR_SPATIAL_SOURCE_DIR", context.capture_dir))
    evidence_dir = Path(os.environ["LR_SPATIAL_EVIDENCE_DIR"]) if os.environ.get("LR_SPATIAL_EVIDENCE_DIR") else None
    baseline, baseline_fp = ensure_baseline(source_dir, state_dir, evidence_dir)
    reference = None
    layout_artifacts = {}
    layout_validation = None
    layout_error = None
    with patch.dict(os.environ, context.environment, clear=True):
        scene_dir = Path(context.scene_dir)
        candidate_path = _candidate_path(scene_dir, stage)
        if not candidate_path.is_file():
            raise RuntimeError(f"Spatial fidelity evidence for {stage} is missing: {candidate_path}")
        shell = _literal_shell(candidate_path) if candidate_path.suffix == ".py" else json.loads(candidate_path.read_text(encoding="utf-8"))
        extra_evidence = []
        if stage in {"ingest", "reconstruct"}:
            shell, extra_evidence = _assemble_layout_candidate(context, candidate_path, shell)
    candidate = from_shell(shell)
    candidate["source_fingerprints"] = {path.relative_to(scene_dir).as_posix() if path.is_relative_to(scene_dir)
                                         else str(path): "sha256:" + sha256(path)
                                         for path in [candidate_path, *extra_evidence]}
    source_result = compare(baseline, candidate, Policy.upstream(), checkpoint=stage + "-source-cumulative")
    if stage in {"ingest", "reconstruct", "seed", "author", "publish"}:
        layout_scene_data = _layout_scene_data(scene_dir)
        try:
            if not _upstream_layout_checkpoint_current(layout_scene_data):
                raise RuntimeError("The upstream accepted-layout checkpoint is missing or stale")
            layout_validation = _inspect_upstream_layout(layout_scene_data)
            layout_artifacts = _layout_artifact_fingerprints(layout_scene_data)
            report_path = layout_scene_data / "layout_report.json"
            layout_report = json.loads(report_path.read_text(encoding="utf-8"))
            if stage == "ingest":
                if source_result.get("passed") is True:
                    reference = _establish_reconciled_reference(
                        state_dir, baseline, candidate, source_result, layout_validation,
                        layout_artifacts, layout_report,
                    )
            else:
                reference = _load_reconciled_reference(state_dir, baseline, layout_artifacts)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
            layout_error = str(exc)

    if stage == "ingest":
        result = source_result
        policy_name = "upstream-layout-acceptance"
        if layout_error:
            result["blocking_violations"].append({
                "code": "layout_acceptance_invalid", "entity_id": None, "detail": layout_error,
            })
            result["passed"] = False
        if result.get("passed") and reference is None:
            result["blocking_violations"].append({
                "code": "reconciled_reference_missing", "entity_id": None,
                "detail": "validated upstream layout did not establish its immutable reconstruction reference",
            })
            result["passed"] = False
    else:
        policy_name = "strict-against-reconciled-layout"
        if reference is None:
            result = {
                "passed": False, "checkpoint": stage + "-recipe",
                "blocking_violations": [{
                    "code": "reconciled_reference_invalid", "entity_id": None,
                    "detail": layout_error or "validated reconciled-layout reference is missing",
                }],
                "warnings": [], "measurements": [], "unresolved_mappings": [],
                "insufficient_evidence": [],
            }
        else:
            result = compare(reference, candidate, Policy.strict(), checkpoint=stage + "-recipe")
            result["source_deviation"] = source_result
            if not source_result.get("passed"):
                result["blocking_violations"].extend(
                    {**item, "code": "source_" + item.get("code", "deviation")}
                    for item in source_result.get("blocking_violations", [])
                )
                result["passed"] = False
    if layout_error and stage == "ingest":
        result["layout_acceptance_error"] = layout_error
    if reference is not None:
        result["reconciled_layout_fingerprint"] = reference.get("baseline_fingerprint")
        result["geometry_states"] = {
            "original_source_fingerprint": baseline_fp,
            "accepted_reconciled_fingerprint": reference.get("baseline_fingerprint"),
            "actual_candidate_fingerprint": _canonical_hash(candidate),
            "source_cumulative_comparison": {
                "passed": source_result.get("passed"),
                "policy": source_result.get("policy"),
                "baseline_fingerprint": source_result.get("baseline_fingerprint"),
                "candidate_fingerprint": source_result.get("candidate_fingerprint"),
                "measurements": source_result.get("measurements", []),
                "blocking_violations": source_result.get("blocking_violations", []),
            },
        }
    result["effective_policies"] = {
        "layout_reconciliation": LAYOUT_POLICY_VERSION,
        "source_cumulative_reporting": "upstream-layout",
        "reconstruction_fidelity": policy_name,
        "layout_validation": "pinned-upstream-geometric-validation",
    }
    output_paths = [candidate_path]
    if reference is not None:
        output_paths.extend((state_dir / RECONCILED_NAME,
                             _layout_scene_data(scene_dir) / "layout_shell.json"))
    if stage in {"seed", "author", "publish"}:
        layout_path, manifest_path = _compiled_paths(scene_dir, stage)
        blend_path = layout_path.parent / "Room.blend"
        evidence_path = layout_path.parent / "spatial_evidence.json"
        if not layout_path.is_file():
            result["blocking_violations"].append({
                "code": "compiled_geometry_missing", "entity_id": None,
                "detail": f"compiled scene evidence is missing: {layout_path}",
            })
            result["passed"] = False
        else:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else None
            output_paths.append(layout_path)
            if not blend_path.is_file():
                result["blocking_violations"].append({
                    "code": "compiled_blend_missing", "entity_id": None,
                    "detail": f"compiled Blender scene is missing: {blend_path}",
                })
                result["passed"] = False
            else:
                output_paths.append(blend_path)
            try:
                compiled = _compiled_evidence(evidence_path, blend_path, layout_path, manifest_path)
                # Identity aliases come from State B. Geometry remains entirely Blender-derived.
                identity_map = {}
                for collection in ("objects", "walls", "openings", "floors"):
                    observed = compiled.get(collection, {})
                    original = reference.get("geometry", {}).get(collection, {}) if reference else {}
                    if not isinstance(observed, dict) or not isinstance(original, dict):
                        continue
                    for instance_id, measured in observed.items():
                        source = original.get(instance_id)
                        if not isinstance(source, dict):
                            continue
                        source_uuid = source.get("source_uuid")
                        if source_uuid:
                            if measured.get("source_uuid") not in (None, source_uuid):
                                compiled.setdefault("diagnostics", []).append({
                                    "severity": "blocking", "code": "compiled_identity_mapping_mismatch",
                                    "entity": instance_id, "detail": "compiled source UUID does not match the immutable RoomPlan mapping"})
                            measured["source_uuid"] = source_uuid
                            identity_map[source_uuid] = instance_id
                compiled["roomplan_identity_map"] = identity_map
                result["compiled_identity_map"] = identity_map
                compiled["source_fingerprints"] = {layout_path.name: "sha256:" + sha256(layout_path),
                                                   blend_path.name: "sha256:" + sha256(blend_path)}
                if reference is None:
                    raise RuntimeError("Cannot validate compiled geometry without the accepted reconciled-layout reference")
                compiled_result = compare(reference, compiled, Policy.strict(), checkpoint=stage + "-compiled")
                compiled_source = compare(baseline, compiled, Policy.upstream(), checkpoint=stage + "-compiled-source-cumulative")
                compiled_result["source_deviation"] = compiled_source
                if not compiled_source.get("passed"):
                    compiled_result["blocking_violations"].extend(
                        {**item, "code": "source_" + item.get("code", "deviation")}
                        for item in compiled_source.get("blocking_violations", [])
                    )
                    compiled_result["passed"] = False
                result["compiled_scene"] = compiled_result
                result["passed"] = bool(result["passed"] and compiled_result["passed"])
            except (OSError, ValueError, TypeError, RuntimeError) as exc:
                result["blocking_violations"].append({"code": "compiled_evidence_invalid", "entity_id": None,
                                                       "detail": str(exc)})
                result["passed"] = False
            if evidence_path.is_file():
                output_paths.append(evidence_path)
            if stage == "publish":
                glb_path = layout_path.parent / "Room.glb"
                if not glb_path.is_file():
                    result["blocking_violations"].append({
                        "code": "published_scene_missing", "entity_id": None,
                        "detail": f"published scene is missing: {glb_path}",
                    })
                    result["passed"] = False
                else:
                    output_paths.append(glb_path)
            if manifest_path.is_file():
                output_paths.append(manifest_path)
    output_fingerprints = {path.name: "sha256:" + sha256(path) for path in output_paths}
    for path in extra_evidence:
        key = path.relative_to(scene_dir).as_posix() if path.is_relative_to(scene_dir) else str(path)
        output_fingerprints[key] = "sha256:" + sha256(path)
    record = {
        "schema": "room-twin-spatial-attestation/2",
        "stage": stage,
        "passed": bool(result.get("passed")),
        "baseline_fingerprint": baseline_fp,
        "reconciled_layout_fingerprint": reference.get("baseline_fingerprint") if reference else None,
        "layout_artifact_fingerprints": layout_artifacts,
        "input_fingerprints": baseline.get("source_fingerprints", {}),
        "output_fingerprints": output_fingerprints,
        "validator": VALIDATOR,
        "policy": policy_name,
        "upstream_revision": PIN,
        "report": result,
    }
    if write_report:
        report_path = state_dir / "spatial_fidelity" / f"{stage}.json"
        report_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = report_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
        os.replace(tmp, report_path)
    return record


def gate_stage(context: Any, stage: str) -> dict:
    record = validate_checkpoint(context, stage)
    if not record["passed"]:
        blockers = record["report"].get("blocking_violations", [])
        gaps = record["report"].get("unresolved_mappings", [])
        detail = "; ".join(x.get("detail", x.get("limitation", "validation failed")) for x in (blockers + gaps)[:8])
        raise RuntimeError(f"Spatial fidelity gate rejected {stage}: {detail or 'validation failed'}")
    return record


def checkpoint_current(context: Any, stage: str) -> bool:
    """A stage is reusable only while its current inputs, outputs, policy and verdict match."""
    try:
        current = validate_checkpoint(context, stage, write_report=False)
        # state_path.parent is already the .litereality directory.
        report_path = context.state_path.parent / "spatial_fidelity" / f"{stage}.json"
        saved = json.loads(report_path.read_text(encoding="utf-8"))
        return all(saved.get(key) == current.get(key) for key in (
            "schema", "stage", "passed", "baseline_fingerprint", "input_fingerprints",
            "reconciled_layout_fingerprint", "layout_artifact_fingerprints",
            "output_fingerprints", "validator", "policy", "upstream_revision",
        )) and saved.get("passed") is True
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return False
