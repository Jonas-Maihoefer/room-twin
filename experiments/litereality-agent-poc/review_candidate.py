"""Run only independent author quality review or deterministic spatial validation."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from unittest.mock import patch

from reliability import (_configuration_fingerprint, _scene_artifact_fingerprint, capture_candidate, promote, record_review, record_validation,
                         verify_candidate)
from runtime import classify_provider_error


def _fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _reviewed_scene_fingerprint(value: object) -> str | None:
    """Normalize the pinned upstream build-bound fingerprint to a stable digest."""
    if isinstance(value, str) and value:
        return value
    if isinstance(value, dict) and value:
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return None


def _checkpoint(scene: Path, context, *, stage: str, parent: str | None,
                review_result: dict | None = None) -> dict:
    artifacts = [Path("realism_authoring/room")]
    preview = Path("realism_authoring/room_preview")
    acceptance = Path("realism_authoring/acceptance")
    if (scene / preview).is_dir():
        artifacts.append(preview)
    if (scene / acceptance).is_dir():
        artifacts.append(acceptance)
    attestation = Path(".litereality/spatial_fidelity/author.json")
    if (scene / attestation).is_file():
        artifacts.append(attestation)
    configuration = {key: os.environ.get(key) for key in (
        "LR_QUALITY_PROVIDER", "LR_QUALITY_MODEL", "LR_AUTHOR_PROVIDER",
        "LR_AUTHOR_RENDER_RES_DIV", "LR_BLENDER_RENDER_ENGINE") if os.environ.get(key)}
    blend = context.preview_dir / "Room.blend"
    pair_files = []
    validation = (review_result or {}).get("validation")
    if isinstance(validation, str):
        evidence = Path(validation).resolve().parent
        acceptance_root = (scene / acceptance).resolve()
        if evidence.is_relative_to(acceptance_root):
            generated = sorted(path for path in evidence.glob("compare-*") if path.is_dir())
            comparison = generated[-1] if generated else evidence / "compare"
            pair_files = sorted((comparison / "pairs").glob("pair_*.png"))
    render = {"renderer": "blender-proxy", "backend_attested": False, "candidate_id": parent,
              "scene_fingerprint": hashlib.sha256(json.dumps(
                  [{"path": item["path"], "sha256": item["sha256"]} for item in
                   sorted(capture_files(scene / "realism_authoring/room"), key=lambda x: x["path"])],
                  sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
              "camera_set": "six pinned acceptance capture/render pairs" if len(pair_files) == 6 else None,
              "frames": [path.name for path in pair_files],
              "review_render_sha256": {path.name: _fingerprint(path) for path in pair_files},
              "settings": {"resolution_divisor": 8 if pair_files else None,
                           "engine": os.environ.get("LR_BLENDER_RENDER_ENGINE", "upstream default")}}
    if blend.is_file():
        render["blend_sha256"] = _fingerprint(blend)
    return capture_candidate(
        scene, artifacts, stage=stage, parent=parent,
        source_fingerprint=_fingerprint(scene / "scene.json"),
        configuration_fingerprint=_configuration_fingerprint(),
        render_provenance=render,
        model_ids={"quality_provider": configuration.get("LR_QUALITY_PROVIDER", "configured"),
                   "quality_model": configuration.get("LR_QUALITY_MODEL", "provider-configured")},
    )


def capture_files(directory: Path) -> list[dict]:
    values = []
    if not directory.is_dir():
        return values
    for path in directory.rglob("*"):
        if path.is_file():
            values.append({"path": path.relative_to(directory.parent.parent).as_posix(),
                           "sha256": _fingerprint(path)})
    return values


def _provider_failure(error: object) -> str | None:
    text = str(error or "")
    match = re.search(r"\bHTTP(?: status)?\s*(\d{3})\b", text, re.IGNORECASE)
    status = int(match.group(1)) if match else None
    failure = classify_provider_error(
        status=status, message=text,
        timed_out=any(term in text.casefold() for term in ("timeout", "timed out")),
        connection_error=any(term in text.casefold() for term in ("connection refused", "connection reset", "network")),
        empty_response="empty response" in text.casefold(),
        malformed_response=any(term in text.casefold() for term in ("jsondecode", "malformed response", "invalid json")),
    )
    return failure.classification if failure.classification != "unknown_provider_error" else None


def _mark_author_recovered(context, result: dict, candidate_id: str) -> None:
    """Publish the author stage only after independent acceptance and strict spatial pass."""
    state_path = context.state_path
    try:
        state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {
            "version": 1, "scan": context.scan, "stages": {}}
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Pipeline stage state is unreadable; author recovery was not published: {exc}") from exc
    stages = state.setdefault("stages", {})
    if not isinstance(stages, dict):
        raise RuntimeError("Pipeline stage state is malformed; author recovery was not published")
    stages["author"] = {
        "stage": "author", "status": "completed", "duration_seconds": 0.0,
        "artifacts": {"room": str(context.authored_room),
                      "acceptance": str(context.preview_dir / "author_acceptance.json")},
        "warnings": [], "error": None,
        "details": {"recovered_review_only": True, "candidate_id": candidate_id,
                    "acceptance": result},
        "input_options": {"profile": "resume", "provider": "deepagents",
                          "materials": True, "quality_pass": True},
    }
    _atomic_json(state_path, state)


def _assert_selected_candidate_is_working(scene: Path, candidate_id: str | None) -> str:
    """Bind downstream work to the exact candidate restored by the supervisor."""
    if not candidate_id:
        raise RuntimeError("Recovery requires an explicit candidate identity")
    pointer = scene / ".reliability" / "working_candidate.json"
    try:
        selected = json.loads(pointer.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"Candidate {candidate_id} was not restored under supervision: {exc}") from exc
    if selected.get("candidate_id") != candidate_id:
        raise RuntimeError(
            f"Working candidate is {selected.get('candidate_id')!r}, requested {candidate_id!r}; refusing review"
        )
    manifest = verify_candidate(scene, candidate_id)
    for artifact in manifest["artifacts"]:
        path = scene.joinpath(*Path(artifact["path"]).parts)
        if not path.is_file() or _fingerprint(path) != artifact["sha256"]:
            raise RuntimeError(
                f"Restored candidate {candidate_id} does not match artifact {artifact['path']}; refusing review"
            )
    return candidate_id


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def run(scene: Path, action: str, parent_candidate: str | None = None) -> dict:
    try:
        from litereality_agent.pipeline.context import RunContext
        from litereality_agent.pipeline.realism_authoring.acceptance import finish
        from litereality_agent.pipeline.room_qc.validate import validate
        from litereality_agent.pipeline.support import run_module
    except ImportError as exc:
        raise RuntimeError(f"Pinned LiteReality-Agent environment is unavailable: {exc}") from exc

    scene = scene.resolve(strict=True)
    if parent_candidate is not None:
        parent_candidate = _assert_selected_candidate_is_working(scene, parent_candidate)
    if not (scene / "scene.json").is_file():
        raise RuntimeError(f"Scene package metadata is missing: {scene / 'scene.json'}")
    context = RunContext.resolve(str(scene))
    recipe = context.authored_room / "Room.py"
    if not recipe.is_file():
        raise RuntimeError(
            f"Authored Room.py is missing at {recipe}; review recovery cannot reuse this candidate. "
            "Repeat the author stage. Accepted seed/reconstruction outputs remain available for reuse."
        )
    preview = context.preview_dir

    before = _checkpoint(scene, context, stage=f"before-{action}", parent=parent_candidate)

    with patch.dict(os.environ, context.environment, clear=True):
        if action == "validation":
            rc, log = run_module(
                context, "litereality_agent.room_ops.compile.build_from_room",
                ["--room", context.authored_room, "--out", preview, "--regenerate"],
                log_name="recovery_validation_build",
            )
            if rc:
                result = {"status": "failed", "passed": False, "error": f"scene build failed; see {log}"}
            else:
                result = validate(context.authored_room, preview)
                result = {"status": "passed" if result.get("pass") is True else "failed",
                          "passed": result.get("pass") is True, "validation": result}
            report_path = context.authoring_root / "acceptance" / "recovery_validation.json"
            _atomic_json(report_path, result)
            if result.get("passed"):
                try:
                    from spatial_fidelity.pipeline import gate_stage
                    result["spatial_fidelity"] = gate_stage(context, "author")
                except Exception as exc:
                    result["passed"] = False
                    result["status"] = "failed"
                    result["spatial_fidelity_error"] = f"{type(exc).__name__}: {exc}"
                    _atomic_json(report_path, result)
            evidence_candidate = parent_candidate or before["candidate_id"]
            after = _checkpoint(scene, context, stage="validation", parent=evidence_candidate)
            record_validation(scene, evidence_candidate,
                              status="passed" if result.get("passed") else "failed", result=result)
            if result.get("passed"):
                try:
                    reviewed = verify_candidate(scene, evidence_candidate)
                    if (reviewed.get("review", {}).get("status") == "passed"
                            and reviewed.get("review", {}).get("result", {}).get("accepted") is True):
                        promote(scene, evidence_candidate, kind="accepted")
                except Exception as exc:
                    result["accepted_candidate_error"] = f"{type(exc).__name__}: {exc}"
            return result

        acceptance_path = preview / "author_acceptance.json"
        try:
            prior_acceptance = acceptance_path.read_bytes()
        except OSError:
            prior_acceptance = None
        result = finish(context, {"repair_rounds": 0, "repair_steps": 1,
                                  "repair_seconds": 1, "provider": None})
        reviewed_scene_fingerprint = _reviewed_scene_fingerprint(result.get("fingerprint"))
        if result.get("accepted") is True and reviewed_scene_fingerprint is None:
            result["accepted"] = False
            result["status"] = "needs_repair"
            result["error"] = "upstream acceptance omitted the reviewed scene fingerprint"
        try:
            if result.get("accepted") is True:
                from spatial_fidelity.pipeline import gate_stage
                result["spatial_fidelity"] = gate_stage(context, "author")
        except Exception as exc:
            result["accepted"] = False
            result["status"] = "needs_repair"
            result["error"] = f"spatial validation failed: {type(exc).__name__}: {exc}"
        if result.get("accepted") is not True:
            result["accepted"] = False
        after = _checkpoint(scene, context, stage="quality-control", parent=before["candidate_id"],
                            review_result=result)
        review_result = {}
        review_path = result.get("review")
        if review_path:
            try:
                review_result = json.loads(Path(review_path).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                review_result = {}
        provider_error = _provider_failure(result.get("error"))
        if provider_error:
            review_status = "provider_error"
            review_result = {"classification": provider_error}
        elif isinstance(review_result, dict) and review_result:
            review_status = "passed" if review_result.get("pass") is True else "failed"
        else:
            review_status = "pending"
        review_result = {**review_result,
                         "accepted": result.get("accepted") is True,
                         "acceptance_status": result.get("status"),
                         "support_pass": result.get("support_pass") is True,
                         "candidate_id": after["candidate_id"],
                         "review_input_candidate_id": parent_candidate,
                         "reviewed_scene_fingerprint": reviewed_scene_fingerprint}
        record_review(scene, after["candidate_id"], status=review_status, result=review_result)
        spatial = result.get("spatial_fidelity")
        validation_status = "passed" if isinstance(spatial, dict) and spatial.get("passed") is True else "failed" if result.get("support_pass") is False else "pending"
        record_validation(scene, after["candidate_id"], status=validation_status,
                          result=spatial if isinstance(spatial, dict) else None)
        if result.get("accepted") is True and (review_status != "passed" or validation_status != "passed"):
            result["accepted"] = False
            result["status"] = "needs_repair"
            result["error"] = "acceptance evidence is incomplete; candidate was not promoted"
        if review_status == "passed":
            try:
                promote(scene, after["candidate_id"], kind="best_reviewed")
            except Exception as exc:
                result["best_reviewed_promotion"] = f"not promoted: {exc}"
        if result.get("accepted") is True and review_status == "passed" and validation_status == "passed":
            accepted_manifest = verify_candidate(scene, after["candidate_id"])
            acceptance = {**result, "candidate_id": after["candidate_id"],
                          "scene_fingerprint": _scene_artifact_fingerprint(accepted_manifest),
                          "reviewed_scene_fingerprint": reviewed_scene_fingerprint,
                          "review_pass": True, "validation_pass": True}
            _atomic_json(acceptance_path, acceptance)
            review_result["acceptance_sha256"] = _fingerprint(acceptance_path)
            record_review(scene, after["candidate_id"], status="passed", result=review_result)
            promote(scene, after["candidate_id"], kind="accepted")
            _mark_author_recovered(context, result, after["candidate_id"])
        else:
            # Upstream acceptance.finish writes this path even on provider errors and
            # negative reviews. Preserve any earlier valid acceptance byte for byte.
            if prior_acceptance is None:
                acceptance_path.unlink(missing_ok=True)
            else:
                temporary = acceptance_path.with_name(acceptance_path.name + ".restore-tmp")
                temporary.write_bytes(prior_acceptance)
                os.replace(temporary, acceptance_path)
        result["checkpoint_candidate"] = after["candidate_id"]
        return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("--action", choices=["quality-control", "validation"], required=True)
    parser.add_argument("--parent-candidate")
    args = parser.parse_args(argv)
    try:
        result = run(args.scene, args.action, args.parent_candidate)
    except Exception as exc:
        print(json.dumps({"status": "failed", "error": f"{type(exc).__name__}: {exc}"}, indent=2))
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if (result.get("accepted") is True if args.action == "quality-control" else result.get("passed") is True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
