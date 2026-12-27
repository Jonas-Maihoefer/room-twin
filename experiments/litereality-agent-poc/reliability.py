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
    if path.is_absolute() or not path.parts or any(part in {"", ".", ".."} for part in path.parts):
        raise RecoveryError(f"Unsafe artifact path: {value!r}")
    return path.as_posix()


def _manifest_path(run_root: Path, candidate_id: str) -> Path:
    if not candidate_id or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_" for ch in candidate_id):
        raise RecoveryError(f"Invalid candidate identifier: {candidate_id!r}")
    return run_root / REGISTRY / candidate_id / "manifest.json"


def _store_blob(run_root: Path, source: Path, digest: str) -> Path:
    target = run_root / OBJECTS / digest[:2] / digest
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
        if path.is_symlink():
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
                if member.is_symlink():
                    raise RecoveryError(f"Symlink dependency is not checkpointed: {member}")
                if member.is_file():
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
        relevant = {name: os.environ[name] for name in (
            "LR_UPSTREAM_REVISION", "LR_AUTHOR_PROVIDER", "LR_QUALITY_PROVIDER",
            "LR_QUALITY_MODEL", "LR_AUTHOR_RENDER_RES_DIV", "LR_BLENDER_RENDER_ENGINE",
        ) if os.environ.get(name)}
        configuration_fingerprint = hashlib.sha256(
            json.dumps(relevant, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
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
    destination = _manifest_path(root, candidate_id)
    if destination.exists():
        raise RecoveryError(f"Candidate is immutable and already exists: {candidate_id}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Publish the manifest last; an interrupted blob copy cannot look like a candidate.
    _atomic_json(destination, manifest)
    if stage_status == "completed":
        _atomic_json(root / ".reliability" / "latest_completed.json",
                     {"candidate_id": candidate_id, "updated_at": _utc_now()})
    acceptance_path = root / "realism_authoring" / "room_preview" / "author_acceptance.json"
    if acceptance_path.is_file():
        try:
            acceptance = json.loads(acceptance_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            acceptance = {}
        review_path = acceptance.get("review") if isinstance(acceptance, dict) else None
        review = None
        if isinstance(review_path, str):
            path = Path(review_path)
            if not path.is_absolute():
                path = root / path
            try:
                path.resolve(strict=True).relative_to(root)
                review = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError, json.JSONDecodeError):
                review = None
        if isinstance(review, dict):
            score = review.get("score")
            summary = {"pass": review.get("pass") is True,
                       "score": score if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
                       "all_objects_reviewed": review.get("all_objects_reviewed") is True,
                       "issues_count": len(review.get("issues", [])) if isinstance(review.get("issues"), list) else None}
            record_review(root, candidate_id,
                          status="passed" if summary["pass"] else "failed", result=summary)
        elif isinstance(acceptance, dict) and isinstance(acceptance.get("error"), str):
            error = acceptance["error"]
            status = "provider_error" if any(code in error for code in ("429", "502", "503", "504", "Timeout", "timeout")) else "pending"
            if status == "provider_error":
                record_review(root, candidate_id, status=status,
                              result={"classification": "provider_error", "detail": "review request did not complete"})
        if stage_status == "completed" and stage in {"author", "author-publish"}:
            attestation_path = root / ".litereality" / "spatial_fidelity" / "author.json"
            try:
                attestation = json.loads(attestation_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                attestation = {}
            if isinstance(attestation, dict) and attestation.get("stage") == "author":
                record_validation(root, candidate_id,
                                  status="passed" if attestation.get("passed") is True else "failed",
                                  result={"passed": attestation.get("passed") is True,
                                          "validator": attestation.get("validator")})
            current = verify_candidate(root, candidate_id)
            if (acceptance.get("accepted") is True
                    and current["review"].get("status") == "passed"
                    and current["validation"].get("status") == "passed"):
                promote(root, candidate_id, kind="accepted")
    return manifest


def verify_candidate(run_root: Path, candidate_id: str) -> dict[str, Any]:
    root = run_root.resolve(strict=True)
    path = _manifest_path(root, candidate_id)
    if not path.is_file():
        raise RecoveryError(f"Candidate manifest is missing: {candidate_id}")
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryError(f"Candidate manifest is unreadable: {candidate_id}: {exc}") from exc
    if manifest.get("schema_version") != SCHEMA_VERSION or not manifest.get("complete"):
        raise RecoveryError(f"Candidate is incomplete or uses an unsupported schema: {candidate_id}")
    if manifest.get("candidate_id") != candidate_id:
        raise RecoveryError(f"Candidate identity mismatch in manifest: {candidate_id}")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        raise RecoveryError(f"Candidate has no artifact inventory: {candidate_id}")
    for item in artifacts:
        relative = _safe_relative(str(item.get("path", "")))
        blob_digest = str(item.get("sha256", ""))
        if len(blob_digest) != 64 or any(ch not in "0123456789abcdef" for ch in blob_digest):
            raise RecoveryError(f"Invalid artifact digest in {candidate_id}: {relative}")
        source = root / OBJECTS / blob_digest[:2] / blob_digest
        if not source.is_file() or _sha256(source) != blob_digest:
            raise RecoveryError(f"Missing or corrupt checkpoint dependency: {relative} ({blob_digest})")
    for raw_root in manifest.get("artifact_roots", []):
        relative = _safe_relative(str(raw_root))
        path = root.joinpath(*PurePosixPath(relative).parts)
        try:
            path.resolve(strict=False).relative_to(root)
        except ValueError as exc:
            raise RecoveryError(f"Restore root escapes run directory: {relative}") from exc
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


def record_review(run_root: Path, candidate_id: str, *, status: str, result: dict[str, Any] | None = None) -> None:
    if status not in {"passed", "failed", "provider_error", "pending"}:
        raise RecoveryError(f"Invalid review status: {status}")
    manifest = verify_candidate(run_root, candidate_id)
    manifest["review"] = {"status": status, "result": result}
    _atomic_json(_manifest_path(run_root.resolve(), candidate_id), manifest)


def record_validation(run_root: Path, candidate_id: str, *, status: str, result: dict[str, Any] | None = None) -> None:
    if status not in {"passed", "failed", "pending"}:
        raise RecoveryError(f"Invalid validation status: {status}")
    manifest = verify_candidate(run_root, candidate_id)
    manifest["validation"] = {"status": status, "result": result}
    _atomic_json(_manifest_path(run_root.resolve(), candidate_id), manifest)


def promote(run_root: Path, candidate_id: str, *, kind: str) -> None:
    if kind not in {"latest_completed", "best_reviewed", "accepted"}:
        raise RecoveryError(f"Invalid promotion kind: {kind}")
    manifest = verify_candidate(run_root, candidate_id)
    if kind in {"best_reviewed", "accepted"} and manifest["review"].get("status") != "passed":
        raise RecoveryError(f"Cannot promote unreviewed or rejected candidate as {kind}")
    if kind == "accepted" and manifest["validation"].get("status") != "passed":
        raise RecoveryError("Cannot accept candidate before spatial validation passes")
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
                if member.is_symlink():
                    raise RecoveryError(f"Refusing to restore a tree with symlink dependency: {member}")
                if member.is_file():
                    rel = member.relative_to(root).as_posix()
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
    return [relative for relative, _, _ in targets]


def recovery_plan(run_root: Path, action: str, candidate_id: str | None = None) -> dict[str, Any]:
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
    return {"action": action, "candidate": selected["candidate_id"], "stage": manifest["stage"],
            "stage_status": manifest.get("stage_status", "unknown"),
            "review_status": manifest["review"]["status"], "validation_status": manifest["validation"]["status"],
            "plan": "Verify candidate blobs, restore only listed artifacts if requested, then run the selected downstream operation.",
            "safe_to_run": True}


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
    plan.add_argument("action", choices=["author-review", "quality-control", "validation", "rollback"])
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
