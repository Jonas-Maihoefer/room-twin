"""Durable, content-addressed authoring checkpoints and recovery planning.

This module intentionally uses only the standard library so inspection and
checkpoint verification remain available when a model provider is down.
Candidate payloads are immutable blobs; candidate manifests only contain
relative paths and hashes, never credentials or absolute machine paths.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

SCHEMA_VERSION = 1
REGISTRY = ".reliability/candidates"
OBJECTS = ".reliability/objects"


class RecoveryError(RuntimeError):
    """A recovery operation could not safely reuse the requested candidate."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _configuration_fingerprint() -> str:
    relevant = {name: os.environ[name] for name in (
        "LR_RENDER_BACKEND", "LR_UPSTREAM_REVISION", "LR_AUTHOR_PROVIDER", "LR_QUALITY_PROVIDER",
        "LR_QUALITY_MODEL", "LR_AUTHOR_RENDER_RES_DIV", "LR_BLENDER_RENDER_ENGINE",
        "BLENDER_PATH", "LITEREALITY_BLENDER", "LR_DEEPSEEK_REASONING_EFFORT",
        "LR_LAYOUT_DEEPSEEK_REASONING_EFFORT", "LR_GATEWAY_MAX_TOKENS",
    ) if os.environ.get(name)}
    return hashlib.sha256(json.dumps(relevant, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _candidate_integrity(manifest: dict[str, Any]) -> str:
    """Hash the immutable candidate identity and artifact inventory, excluding evidence."""
    immutable = {key: manifest.get(key) for key in (
        "schema_version", "candidate_id", "parent_candidate", "stage", "stage_status",
        "iteration", "created_at", "source_fingerprint", "configuration_fingerprint",
        "artifact_roots", "artifacts", "render_provenance", "model_ids", "complete",
    )}
    for key in ("source_evidence", "parent_integrity"):
        if key in manifest:
            immutable[key] = manifest[key]
    return hashlib.sha256(json.dumps(immutable, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, indent=2, sort_keys=True) + "\n"
    fd, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _safe_relative(value: str) -> str:
    path = PurePosixPath(value.replace("\\", "/"))
    if (path.is_absolute() or not path.parts or ":" in value
            or path.parts[0].casefold() == ".reliability"
            or any(part in {"", ".", ".."} or part.rstrip(" .") != part for part in path.parts)):
        raise RecoveryError(f"Unsafe artifact path: {value!r}")
    return path.as_posix()


def _source_evidence(root):
    names = (".litereality/reconciled_layout.json", ".litereality/spatial_baseline.json",
             ".litereality/spatial_baseline.usdz-v2.json", "scene_init/scene_stage/room_init/room/Room.py",
             "scene_init/scene_stage/room_init/room/manifest.json")
    return {name: _sha256(root / name) for name in names if (root / name).is_file()}


def _local(root, path):
    if path.resolve() != path.absolute() or not path.resolve().is_relative_to(root.resolve()):
        raise RecoveryError(f"Linked or escaping reliability path: {path}")
    return path


def _manifest_path(run_root: Path, candidate_id: str) -> Path:
    if not candidate_id or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for ch in candidate_id):
        raise RecoveryError(f"Invalid candidate identifier: {candidate_id!r}")
    return _local(run_root, run_root / REGISTRY / candidate_id / "manifest.json")


def _store_blob(run_root: Path, source: Path, digest: str) -> Path:
    target = _local(run_root, run_root / OBJECTS / digest[:2] / digest)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if _sha256(target) != digest:
            raise RecoveryError(f"Content store corruption at {target}")
        return target
    fd, name = tempfile.mkstemp(prefix=f".{digest}.", suffix=".tmp", dir=target.parent)
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as output, source.open("rb") as input_stream:
            shutil.copyfileobj(input_stream, output, 1024 * 1024)
            output.flush()
            os.fsync(output.fileno())
        if _sha256(temporary) != digest:
            raise RecoveryError(f"Artifact changed while checkpointing: {source}")
        try:
            os.link(temporary, target)
        except FileExistsError:
            pass
        except OSError:
            # Atomic replace only targets the content-addressed path. Existing blobs are
            # verified above; this fallback is for filesystems without hard-link support.
            if not target.exists():
                os.replace(temporary, target)
        if target.exists() and _sha256(target) != digest:
            raise RecoveryError(f"Content store write failed for {target}")
    finally:
        temporary.unlink(missing_ok=True)
    return target


def capture_candidate(
    run_root: Path,
    artifacts: Iterable[Path],
    *,
    stage: str,
    iteration: int = 0,
    parent: str | None = None,
    source_fingerprint: str | None = None,
    configuration_fingerprint: str | None = None,
    render_provenance: dict[str, Any] | None = None,
    model_ids: dict[str, str] | None = None,
    candidate_id: str | None = None,
    stage_status: str = "completed",
) -> dict[str, Any]:
    """Create an immutable candidate. Input paths must be inside run_root."""
    root = run_root.resolve(strict=True)
    files: list[dict[str, Any]] = []
    artifact_roots: list[str] = []
    for given in artifacts:
        path = given if given.is_absolute() else root / given
        if path.is_symlink() or path.is_junction():
            raise RecoveryError(f"Symlink artifacts are not checkpointed: {path}")
        path = path.resolve(strict=True)
        try:
            relative = path.relative_to(root).as_posix()
        except ValueError as exc:
            raise RecoveryError(f"Artifact is outside run root: {path}") from exc
        if path.is_dir():
            artifact_roots.append(relative)
            members = sorted(path.rglob("*"))
            for member in members:
                if member.is_symlink() or member.is_junction():
                    raise RecoveryError(f"Symlink dependency is not checkpointed: {member}")
                if member.is_file():
                    if member.name == "author_acceptance.json":
                        # Acceptance is mutable evidence with its own candidate binding,
                        # never scene content to restore from an old checkpoint.
                        continue
                    member_rel = member.relative_to(root).as_posix()
                    digest = _sha256(member)
                    _store_blob(root, member, digest)
                    files.append({"path": member_rel, "sha256": digest, "size": member.stat().st_size})
        elif path.is_file():
            artifact_roots.append(relative)
            digest = _sha256(path)
            _store_blob(root, path, digest)
            files.append({"path": relative, "sha256": digest, "size": path.stat().st_size})
        else:
            raise RecoveryError(f"Artifact is not a regular file or directory: {path}")
    if not files:
        raise RecoveryError("Candidate has no durable artifacts")
    if stage_status not in {"checkpoint", "completed", "failed", "interrupted"}:
        raise RecoveryError(f"Invalid candidate stage status: {stage_status}")
    files = sorted({item["path"]: item for item in files}.values(), key=lambda item: item["path"])
    candidate_id = candidate_id or f"{stage}-{uuid.uuid4().hex[:12]}"
    if source_fingerprint is None and (root / "scene.json").is_file():
        source_fingerprint = _sha256(root / "scene.json")
    if configuration_fingerprint is None:
        configuration_fingerprint = _configuration_fingerprint()
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "candidate_id": candidate_id,
        "parent_candidate": parent,
        "stage": stage,
        "stage_status": stage_status,
        "iteration": int(iteration),
        "created_at": _utc_now(),
        "source_fingerprint": source_fingerprint,
        "configuration_fingerprint": configuration_fingerprint,
        "artifact_roots": sorted(set(artifact_roots)),
        "artifacts": files,
        "render_provenance": render_provenance or {},
        "model_ids": model_ids or {},
        "review": {"status": "pending", "result": None},
        "validation": {"status": "pending"},
        "complete": True,
    }
    manifest["source_evidence"] = _source_evidence(root)
    if parent:
        manifest["parent_integrity"] = verify_candidate(root, parent)["candidate_integrity_sha256"]
    manifest["candidate_integrity_sha256"] = _candidate_integrity(manifest)
    destination = _manifest_path(root, candidate_id)
    if destination.exists():
        raise RecoveryError(f"Candidate is immutable and already exists: {candidate_id}")
    try:
        destination.parent.mkdir(parents=True, exist_ok=False)
    except FileExistsError as exc:
        raise RecoveryError(f"Candidate directory already reserved: {candidate_id}") from exc
    # Publish the manifest last; an interrupted blob copy cannot look like a candidate.
    _atomic_json(destination, manifest)
    if stage_status == "completed":
        _atomic_json(root / ".reliability" / "latest_completed.json",
                     {"candidate_id": candidate_id, "updated_at": _utc_now()})
    # Acceptance and validation files in the worktree are never imported implicitly.
    # A standalone file may belong to a different candidate; only review_candidate.py
    # may attach fresh, candidate-bound evidence after checking the restored scene.
    _observe_candidate(root, manifest, "captured")
    return manifest


def _observe_candidate(root, manifest, boundary):
    if os.getenv("LR_OBSERVE_SCENE") and Path(os.environ["LR_OBSERVE_SCENE"]).resolve() == root:
        try:
            from stage_capture import observe
            observe(f"{manifest['stage']}.{boundary}", root / "realism_authoring/room",
                    candidate=manifest["candidate_id"], parent=manifest["parent_candidate"],
                    decision={"candidate_integrity": manifest["candidate_integrity_sha256"]})
        except Exception as exc:
            print(f"SPATIAL CAPTURE FAILED: {exc}", file=sys.stderr)


def verify_candidate(run_root: Path, candidate_id: str) -> dict[str, Any]:
    root = run_root.resolve(strict=True)
    path = _manifest_path(root, candidate_id)
    if not path.is_file():
        raise RecoveryError(f"Candidate manifest is missing: {candidate_id}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryError(f"Candidate manifest is unreadable: {candidate_id}: {exc}") from exc
    if manifest.get("schema_version") != SCHEMA_VERSION or manifest.get("complete") is not True:
        raise RecoveryError(f"Candidate is incomplete or uses an unsupported schema: {candidate_id}")
    if manifest.get("candidate_id") != candidate_id:
        raise RecoveryError(f"Candidate identity mismatch in manifest: {candidate_id}")
    if manifest.get("candidate_integrity_sha256") != _candidate_integrity(manifest):
        raise RecoveryError(f"Candidate manifest integrity check failed: {candidate_id}")
    if manifest.get("stage_status") not in {"checkpoint", "completed", "failed", "interrupted"}:
        raise RecoveryError(f"Candidate has an invalid or missing stage completion status: {candidate_id}")
    if not isinstance(manifest.get("stage"), str) or not manifest["stage"]:
        raise RecoveryError(f"Candidate has no valid stage identity: {candidate_id}")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise RecoveryError(f"Candidate has no artifact inventory: {candidate_id}")
    seen_paths: set[str] = set()
    for item in artifacts:
        if not isinstance(item, dict):
            raise RecoveryError(f"Malformed artifact inventory in {candidate_id}")
        relative = _safe_relative(str(item.get("path", "")))
        if relative.casefold() in seen_paths:
            raise RecoveryError(f"Duplicate artifact path in {candidate_id}: {relative}")
        seen_paths.add(relative.casefold())
        _local(root, root / relative)
        blob_digest = str(item.get("sha256", ""))
        if len(blob_digest) != 64 or any(ch not in "0123456789abcdef" for ch in blob_digest):
            raise RecoveryError(f"Invalid artifact digest in {candidate_id}: {relative}")
        source = _local(root, root / OBJECTS / blob_digest[:2] / blob_digest)
        if not source.is_file() or _sha256(source) != blob_digest:
            raise RecoveryError(f"Missing or corrupt checkpoint dependency: {relative} ({blob_digest})")
        if item.get("size") != source.stat().st_size:
            raise RecoveryError(f"Checkpoint dependency size mismatch: {relative}")
    for raw_root in manifest.get("artifact_roots", []):
        relative = _safe_relative(str(raw_root))
        path = root.joinpath(*PurePosixPath(relative).parts)
        try:
            path.resolve(strict=False).relative_to(root)
        except ValueError as exc:
            raise RecoveryError(f"Restore root escapes run directory: {relative}") from exc
    parent = manifest.get("parent_candidate")
    if parent is not None:
        if not isinstance(parent, str) or parent == candidate_id:
            raise RecoveryError(f"Candidate lineage is invalid: {candidate_id}")
        parent_manifest_path = _manifest_path(root, parent)
        if not parent_manifest_path.is_file():
            raise RecoveryError(f"Candidate lineage parent is missing: {parent}")
        try:
            parent_manifest = json.loads(parent_manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RecoveryError(f"Candidate lineage parent is unreadable: {parent}") from exc
        if (parent_manifest.get("candidate_id") != parent or parent_manifest.get("complete") is not True
                or manifest.get("parent_integrity") != _candidate_integrity(parent_manifest)
                or parent_manifest.get("candidate_integrity_sha256") != manifest.get("parent_integrity")):
            raise RecoveryError(f"Candidate lineage parent identity is invalid: {parent}")
    return manifest


def list_candidates(run_root: Path) -> list[dict[str, Any]]:
    root = run_root.resolve(strict=True)
    folder = root / REGISTRY
    if not folder.exists():
        return []
    values = []
    for manifest_path in sorted(folder.glob("*/manifest.json")):
        try:
            manifest = verify_candidate(root, manifest_path.parent.name)
            values.append({"candidate_id": manifest["candidate_id"], "stage": manifest["stage"],
                           "iteration": manifest["iteration"], "created_at": manifest["created_at"],
                           "stage_status": manifest.get("stage_status", "unknown"),
                           "review": manifest["review"], "validation": manifest["validation"], "valid": True})
        except RecoveryError as exc:
            values.append({"candidate_id": manifest_path.parent.name, "valid": False, "error": str(exc)})
    return values


def _scene_artifact_fingerprint(manifest: dict[str, Any]) -> str:
    """Fingerprint authored scene inputs, excluding generated review previews."""
    entries = [item for item in manifest["artifacts"]
               if item["path"].startswith("realism_authoring/room/")]
    if not entries or not any(item["path"].endswith("/Room.py") for item in entries):
        raise RecoveryError("Candidate has no complete authored room recipe")
    payload = [{"path": item["path"], "sha256": item["sha256"], "size": item["size"]}
               for item in sorted(entries, key=lambda value: value["path"])]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _validate_operation_candidate(run_root: Path, manifest: dict[str, Any], action: str) -> list[str]:
    stage = manifest["stage"]
    status = manifest["stage_status"]
    if status != "completed":
        return [f"candidate stage is {status!r}; only completed stages can continue downstream"]
    allowed = {
        "author-review": {"materials", "author", "author-publish", "quality-control"},
        "quality-control": {"materials", "author", "author-publish", "quality-control"},
        "validation": {"materials", "author", "author-publish", "quality-control", "validation"},
        "publication": {"author", "author-publish", "quality-control", "validation"},
        "rollback": {"materials", "author", "author-publish", "quality-control", "validation"},
    }
    errors = []
    if stage not in allowed.get(action, set()):
        errors.append(f"stage {stage!r} is incompatible with {action}; earliest safe boundary is materials")
    if action in {"author-review", "quality-control", "validation", "publication"}:
        try:
            _scene_artifact_fingerprint(manifest)
        except RecoveryError as exc:
            errors.append(str(exc) + "; regenerate materials/Room.py and capture all room dependencies")
    root = Path(run_root).resolve()
    if manifest.get("source_evidence", {}) != _source_evidence(root):
        errors.append("Source baseline or seed dependency changed; recapture from the verified seed")
    scene_path = root / "scene.json"
    if manifest.get("source_fingerprint") and scene_path.is_file():
        if _sha256(scene_path) != manifest["source_fingerprint"]:
            errors.append("source scene fingerprint changed; earliest safe recovery boundary is the upstream stage that produced scene.json")
    elif action != "rollback":
        errors.append("source scene fingerprint is missing; re-import/capture a candidate with scene.json identity")
    current_configuration = _configuration_fingerprint()
    if action in {"author-review", "quality-control", "validation", "publication"}:
        if not manifest.get("configuration_fingerprint"):
            errors.append("relevant configuration fingerprint is missing; recapture candidate with pinned provider/renderer configuration")
        elif manifest["configuration_fingerprint"] != current_configuration:
            errors.append("relevant configuration changed; review/validation evidence must be regenerated under the current pinned configuration")
    textures = [item for item in manifest["artifacts"] if "texture" in item["path"].casefold()]
    if action in {"author-review", "quality-control", "validation", "publication"} and not textures:
        errors.append("candidate has no captured texture dependencies; include the room texture tree and regenerate the candidate")
    if action == "publication":
        try:
            scene_fingerprint = _scene_artifact_fingerprint(manifest)
        except RecoveryError:
            scene_fingerprint = None
        if manifest.get("review", {}).get("status") != "passed":
            errors.append("completed passing review evidence is missing; run candidate-bound review")
        if manifest.get("validation", {}).get("status") != "passed":
            errors.append("completed passing spatial validation evidence is missing; run candidate-bound validation")
        accepted = root / ".reliability" / "accepted.json"
        try:
            pointer = json.loads(accepted.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pointer = {}
        if pointer.get("candidate_id") != manifest["candidate_id"]:
            errors.append("accepted pointer does not name this candidate; accept this exact candidate after review and validation")
        acceptance_path = root / "realism_authoring" / "room_preview" / "author_acceptance.json"
        try:
            acceptance_bytes = acceptance_path.read_bytes()
            acceptance = json.loads(acceptance_bytes)
        except (OSError, json.JSONDecodeError):
            acceptance = None
            acceptance_bytes = b""
        if not isinstance(acceptance, dict):
            errors.append("candidate-bound author_acceptance.json is missing or malformed; complete review and validation")
        elif (acceptance.get("candidate_id") != manifest["candidate_id"]
              or acceptance.get("scene_fingerprint") != scene_fingerprint
              or acceptance.get("reviewed_scene_fingerprint") != manifest.get("review", {}).get("result", {}).get("reviewed_scene_fingerprint")
              or acceptance.get("accepted") is not True
              or acceptance.get("review_pass") is not True
              or acceptance.get("validation_pass") is not True):
            errors.append("author_acceptance.json is not a successful acceptance for this candidate and scene")
        elif manifest.get("review", {}).get("result", {}).get("acceptance_sha256") != hashlib.sha256(acceptance_bytes).hexdigest():
            errors.append("author_acceptance.json does not match the candidate-bound acceptance evidence")
    return errors


def record_review(run_root: Path, candidate_id: str, *, status: str, result: dict[str, Any] | None = None) -> None:
    if status not in {"passed", "failed", "provider_error", "pending"}:
        raise RecoveryError(f"Invalid review status: {status}")
    if status == "passed" and (not isinstance(result, dict) or result.get("pass") is not True):
        raise RecoveryError("A passing review requires explicit positive visual review evidence")
    manifest = verify_candidate(run_root, candidate_id)
    previous = manifest.get("review", {})
    if previous.get("status") == "passed" and status != "passed":
        raise RecoveryError("A failed or ambiguous review attempt cannot replace a candidate's previous passing review")
    if previous.get("status") in {"failed", "provider_error"}:
        history = manifest.setdefault("review_history", [])
        if not isinstance(history, list):
            history = []
        history.append(previous)
        manifest["review_history"] = history
    manifest["review"] = {"status": status, "result": result,
                          "candidate_id": candidate_id,
                          "scene_fingerprint": _scene_artifact_fingerprint(manifest),
                          "recorded_at": _utc_now()}
    _atomic_json(_manifest_path(run_root.resolve(), candidate_id), manifest)


def record_validation(run_root: Path, candidate_id: str, *, status: str, result: dict[str, Any] | None = None) -> None:
    if status not in {"passed", "failed", "pending"}:
        raise RecoveryError(f"Invalid validation status: {status}")
    if status == "passed" and (not isinstance(result, dict)
                                or (result.get("passed") is not True and result.get("pass") is not True)):
        raise RecoveryError("Passing spatial validation requires explicit positive validation evidence")
    manifest = verify_candidate(run_root, candidate_id)
    previous = manifest.get("validation", {})
    if previous.get("status") == "passed" and status != "passed":
        raise RecoveryError("A failed validation attempt cannot replace prior passing validation evidence")
    if previous.get("status") == "failed":
        history = manifest.setdefault("validation_history", [])
        if not isinstance(history, list):
            history = []
        history.append(previous)
        manifest["validation_history"] = history
    manifest["validation"] = {"status": status, "result": result,
                              "candidate_id": candidate_id,
                              "scene_fingerprint": _scene_artifact_fingerprint(manifest),
                              "recorded_at": _utc_now()}
    _atomic_json(_manifest_path(run_root.resolve(), candidate_id), manifest)


def promote(run_root: Path, candidate_id: str, *, kind: str) -> None:
    if kind not in {"latest_completed", "best_reviewed", "accepted"}:
        raise RecoveryError(f"Invalid promotion kind: {kind}")
    manifest = verify_candidate(run_root, candidate_id)
    if kind in {"best_reviewed", "accepted"} and manifest["review"].get("status") != "passed":
        raise RecoveryError(f"Cannot promote unreviewed or rejected candidate as {kind}")
    scene_fingerprint = _scene_artifact_fingerprint(manifest)
    review = manifest["review"]
    if kind in {"best_reviewed", "accepted"} and (review.get("candidate_id") != candidate_id
            or review.get("scene_fingerprint") != scene_fingerprint):
        raise RecoveryError("Review evidence is not bound to this candidate's current scene")
    if kind == "accepted":
        validation = manifest["validation"]
        if validation.get("status") != "passed":
            raise RecoveryError("Cannot accept candidate before spatial validation passes")
        if validation.get("candidate_id") != candidate_id or validation.get("scene_fingerprint") != scene_fingerprint:
            raise RecoveryError("Spatial validation evidence is not bound to this candidate's current scene")
        if review.get("result", {}).get("accepted") is not True:
            raise RecoveryError("Upstream acceptance did not accept this exact candidate")
        if not isinstance(review.get("result", {}).get("reviewed_scene_fingerprint"), str):
            raise RecoveryError("Upstream acceptance did not identify the actual reviewed scene")
    root = run_root.resolve()
    pointer = root / ".reliability" / f"{kind}.json"
    if kind == "best_reviewed" and pointer.is_file():
        try:
            previous_id = json.loads(pointer.read_text(encoding="utf-8"))["candidate_id"]
            previous = verify_candidate(root, previous_id)
        except (KeyError, json.JSONDecodeError, OSError) as exc:
            raise RecoveryError(f"Existing best-reviewed pointer is unreadable: {exc}") from exc
        current_score = manifest["review"].get("result", {}).get("score")
        previous_score = previous["review"].get("result", {}).get("score")
        if not isinstance(current_score, (int, float)) or not isinstance(previous_score, (int, float)):
            raise RecoveryError("Cannot replace best-reviewed candidate without comparable numeric review scores")
        if current_score <= previous_score:
            raise RecoveryError("Candidate does not measurably improve on the best-reviewed score")
    _atomic_json(pointer, {"candidate_id": candidate_id, "updated_at": _utc_now()})


def restore_candidate(run_root: Path, candidate_id: str, *, dry_run: bool = True) -> list[str]:
    root = run_root.resolve(strict=True)
    manifest = verify_candidate(root, candidate_id)
    expected = {item["path"] for item in manifest["artifacts"]}
    roots = manifest.get("artifact_roots") or sorted({str(PurePosixPath(path).parent) for path in expected})
    extras: list[Path] = []
    changed = False
    for raw_root in roots:
        relative_root = _safe_relative(str(raw_root))
        path = root.joinpath(*PurePosixPath(relative_root).parts)
        if path.is_symlink():
            raise RecoveryError(f"Refusing to restore through symlink root: {relative_root}")
        if path.is_dir():
            for member in path.rglob("*"):
                if member.is_symlink() or member.is_junction():
                    raise RecoveryError(f"Refusing to restore a tree with symlink dependency: {member}")
                if member.is_file():
                    rel = member.relative_to(root).as_posix()
                    if member.name == "author_acceptance.json":
                        continue
                    if rel not in expected:
                        extras.append(member)
                        changed = True
        elif path.is_file() and relative_root in expected:
            if _sha256(path) != next(item["sha256"] for item in manifest["artifacts"] if item["path"] == relative_root):
                changed = True
    for item in manifest["artifacts"]:
        current = root.joinpath(*PurePosixPath(item["path"]).parts)
        if not current.is_file() or _sha256(current) != item["sha256"]:
            changed = True
    if not dry_run and changed:
        # Preserve the current working attempt before replacing or removing any scene dependency.
        existing_roots = [root.joinpath(*PurePosixPath(str(item)).parts) for item in roots
                          if root.joinpath(*PurePosixPath(str(item)).parts).exists()]
        if existing_roots:
            capture_candidate(root, existing_roots, stage="pre-restore", iteration=manifest.get("iteration", 0),
                              parent=candidate_id, stage_status="checkpoint")
    targets = []
    for item in manifest["artifacts"]:
        relative = _safe_relative(item["path"])
        target = root.joinpath(*PurePosixPath(relative).parts)
        if target.is_symlink():
            raise RecoveryError(f"Refusing to overwrite symlink target: {relative}")
        try:
            target.resolve(strict=False).relative_to(root)
        except ValueError as exc:
            raise RecoveryError(f"Restore target escapes run root: {relative}") from exc
        targets.append((relative, target, root / OBJECTS / item["sha256"][:2] / item["sha256"]))
    if dry_run:
        return [relative for relative, _, _ in targets] + [f"remove extra: {p.relative_to(root).as_posix()}" for p in extras]
    # Verify everything before the first mutation. Each file replacement is atomic.
    for _, _, blob in targets:
        if not blob.is_file():
            raise RecoveryError(f"Checkpoint blob disappeared before restore: {blob.name}")
    for _, target, blob in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.restore-tmp")
        try:
            shutil.copyfile(blob, temporary)
            if _sha256(temporary) != _sha256(blob):
                raise RecoveryError(f"Restore staging integrity check failed: {target}")
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
    for extra in extras:
        extra.unlink(missing_ok=True)
    _atomic_json(root / ".reliability" / "working_candidate.json",
                 {"candidate_id": candidate_id, "restored_at": _utc_now()})
    _observe_candidate(root, manifest, "restored")
    return [relative for relative, _, _ in targets]


def recovery_plan(run_root: Path, action: str, candidate_id: str | None = None) -> dict[str, Any]:
    if action not in {"author-review", "quality-control", "validation", "rollback", "publication"}:
        raise RecoveryError(f"Unsupported recovery operation: {action}")
    candidates = list_candidates(run_root)
    if candidate_id:
        selected = next((item for item in candidates if item["candidate_id"] == candidate_id), None)
        if not selected or not selected["valid"]:
            reason = selected.get("error", "candidate was not found") if selected else "candidate was not found"
            raise RecoveryError(f"Cannot reuse candidate {candidate_id}: {reason}. Re-run the earliest authoring stage that produced it; earlier accepted spatial state remains reusable when its own checkpoint verifies.")
    else:
        eligible = [item for item in candidates if item.get("valid")]
        selected = max(eligible, key=lambda x: (x.get("created_at", ""), x.get("iteration", -1))) if eligible else None
    if not selected:
        legacy = Path(run_root) / "realism_authoring"
        if legacy.exists():
            return {"action": action, "candidate": None, "legacy_artifacts": True,
                    "plan": "Legacy authoring files found without candidate metadata. Inspect scene and dependencies, then capture an immutable candidate before recovery.",
                    "safe_to_run": False}
        raise RecoveryError("No valid candidate or legacy authoring artifacts found; earliest reusable stage is unknown.")
    manifest = verify_candidate(run_root, selected["candidate_id"])
    errors = _validate_operation_candidate(run_root, manifest, action)
    review = manifest.get("review", {})
    validation = manifest.get("validation", {})
    scene_fingerprint = None
    try:
        scene_fingerprint = _scene_artifact_fingerprint(manifest)
    except RecoveryError:
        pass
    if review.get("status") == "passed" and review.get("scene_fingerprint") != scene_fingerprint:
        errors.append("review evidence is not bound to this scene content; rerun review")
    if validation.get("status") == "passed" and validation.get("scene_fingerprint") != scene_fingerprint:
        errors.append("spatial validation evidence is not bound to this scene content; rerun validation")
    return {"action": action, "candidate": selected["candidate_id"], "stage": manifest["stage"],
            "candidate_integrity_sha256": manifest["candidate_integrity_sha256"],
            "stage_status": manifest.get("stage_status", "unknown"),
            "review_status": manifest["review"]["status"], "validation_status": manifest["validation"]["status"],
            "source_fingerprint": manifest.get("source_fingerprint"),
            "configuration_fingerprint": manifest.get("configuration_fingerprint"),
            "missing_evidence": errors,
            "earliest_safe_boundary": "selected candidate" if not errors else "materials" if any("room recipe" in item or "texture" in item for item in errors) else "source/reconstruction" if any("source scene" in item for item in errors) else "review or validation",
            "plan": "Verify candidate and dependencies again under the run lock before execution." if not errors else "Do not execute. Resolve the listed evidence/dependency gaps first.",
            "safe_to_run": not errors}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_root", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("list")
    verify = sub.add_parser("verify")
    verify.add_argument("candidate")
    capture = sub.add_parser("capture")
    capture.add_argument("--stage", required=True)
    capture.add_argument("--artifact", action="append", required=True)
    capture.add_argument("--iteration", type=int, default=0)
    capture.add_argument("--parent")
    capture.add_argument("--candidate")
    capture.add_argument("--stage-status", choices=["checkpoint", "completed", "failed", "interrupted"], default="completed")
    plan = sub.add_parser("plan")
    plan.add_argument("action", choices=["author-review", "quality-control", "validation", "rollback", "publication"])
    plan.add_argument("--candidate")
    restore = sub.add_parser("restore")
    restore.add_argument("candidate")
    restore.add_argument("--apply", action="store_true", help="Apply the restore; default is read-only inspection")
    args = parser.parse_args(argv)
    try:
        if args.command == "list":
            result = list_candidates(args.run_root)
        elif args.command == "verify":
            result = verify_candidate(args.run_root, args.candidate)
        elif args.command == "capture":
            result = capture_candidate(args.run_root, [Path(item) for item in args.artifact],
                                       stage=args.stage, iteration=args.iteration,
                                       parent=args.parent, candidate_id=args.candidate,
                                       stage_status=args.stage_status)
        elif args.command == "plan":
            result = recovery_plan(args.run_root, args.action, args.candidate)
        else:
            paths = restore_candidate(args.run_root, args.candidate, dry_run=not args.apply)
            result = {"candidate": args.candidate, "applied": args.apply, "artifacts": paths}
        print(json.dumps(result, indent=2, sort_keys=True))
        return 0
    except RecoveryError as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
