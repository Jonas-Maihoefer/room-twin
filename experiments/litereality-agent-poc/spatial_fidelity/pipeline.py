"""Fail-closed spatial fidelity gate used by the pinned pipeline installer.

The original RoomPlan capture is the only baseline source.  Stage attestations are
recomputed from their current inputs and outputs, so a stale report cannot make a
checkpoint reusable.
"""
from __future__ import annotations

import ast
import hashlib
import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import patch

from .core import Policy, compare, from_room_layout, from_roomplan, from_shell, load_baseline, save_baseline

PIN = "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"
VALIDATOR = "room-twin-spatial-fidelity/2"
BASELINE_NAME = "spatial_baseline.json"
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
    policy = Policy.upstream() if stage in {"ingest", "reconstruct"} else Policy.strict()
    result = compare(baseline, candidate, policy, checkpoint=stage + "-recipe")
    output_paths = [candidate_path]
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
                # Identity and UUID aliases come from the immutable baseline; no geometry is
                # copied from it. The measured candidate geometry remains entirely Blender-derived.
                identity_map = {}
                for collection in ("objects", "walls", "openings", "floors"):
                    observed = compiled.get(collection, {})
                    original = baseline.get("geometry", baseline).get(collection, {})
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
                compiled_result = compare(baseline, compiled, Policy.strict(), checkpoint=stage + "-compiled")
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
        "schema": "room-twin-spatial-attestation/1",
        "stage": stage,
        "passed": bool(result.get("passed")),
        "baseline_fingerprint": baseline_fp,
        "input_fingerprints": baseline.get("source_fingerprints", {}),
        "output_fingerprints": output_fingerprints,
        "validator": VALIDATOR,
        "policy": policy.name,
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
            "output_fingerprints", "validator", "policy", "upstream_revision",
        )) and saved.get("passed") is True
    except (OSError, ValueError, TypeError, KeyError, RuntimeError):
        return False
