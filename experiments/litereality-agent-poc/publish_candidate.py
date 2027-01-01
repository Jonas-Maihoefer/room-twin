"""Publish one accepted candidate through the pinned upstream publish stage only."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

from reliability import RecoveryError, _atomic_json, _scene_artifact_fingerprint, capture_candidate, recovery_plan, verify_candidate


def _check_room_inventory(scene: Path, manifest: dict) -> None:
    room = scene / "realism_authoring/room"
    expected = {item["path"] for item in manifest["artifacts"]
                if item["path"].startswith("realism_authoring/room/")}
    if room.resolve() != room or not room.is_dir():
        raise RecoveryError("Missing or redirected publication room")
    actual = set()
    for folder, dirs, names in room.walk(on_error=_raise_walk_error):
        for name in dirs + names:
            path = folder / name
            if path.is_symlink() or path.is_junction():
                raise RecoveryError(f"Linked publication input: {path}")
        actual.update((folder / name).relative_to(scene).as_posix() for name in names)
    if actual != expected:
        raise RecoveryError(f"Working artifact inventory changed: {sorted(actual ^ expected)}")


def _raise_walk_error(error):
    raise error


def _assert_working_candidate(scene: Path, candidate_id: str, manifest: dict) -> None:
    marker = scene / ".reliability" / "working_candidate.json"
    try:
        value = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryError(f"Candidate restore marker is unavailable: {exc}") from exc
    if value.get("candidate_id") != candidate_id:
        raise RecoveryError(f"Working candidate is {value.get('candidate_id')!r}, requested {candidate_id!r}")
    _check_room_inventory(scene, manifest)
    for artifact in manifest["artifacts"]:
        if artifact["path"].endswith("/author_acceptance.json"):
            continue
        path = scene.joinpath(*Path(artifact["path"]).parts)
        if not path.is_file():
            raise RecoveryError(f"Accepted candidate artifact is missing before publication: {artifact['path']}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != artifact["sha256"]:
            raise RecoveryError(f"Working artifact changed after acceptance: {artifact['path']}")


def current_publication(scene: Path, candidate_id: str) -> dict | None:
    """Return a prior publication only while its descendant and exported bytes still match."""
    publication_path = scene / ".reliability" / "publication.json"
    try:
        previous = json.loads(publication_path.read_text(encoding="utf-8"))
        if (not isinstance(previous, dict) or previous.get("status") != "published"
                or previous.get("candidate_id") != candidate_id):
            return None
        descendant = verify_candidate(scene, previous["published_candidate_id"])
        _check_room_inventory(scene, descendant)
        glb_path = scene / "realism_authoring" / "room_preview" / "Room.glb"
        acceptance_path = scene / "realism_authoring" / "room_preview" / "acceptance.json"
        glb_hash = hashlib.sha256(glb_path.read_bytes()).hexdigest()
        acceptance_hash = hashlib.sha256(acceptance_path.read_bytes()).hexdigest()
        source = _scene_artifact_fingerprint(verify_candidate(scene, candidate_id))
        inventory = {item["path"]: item["sha256"] for item in descendant["artifacts"]}
        if (descendant.get("parent_candidate") == candidate_id
                and descendant["stage"] == "published-candidate"
                and descendant["stage_status"] == "completed"
                and previous.get("stage") == "publish"
                and previous.get("final_acceptance") == "passed"
                and previous.get("input_scene_fingerprint") == source
                and descendant["render_provenance"].get("input_scene_fingerprint") == source
                and inventory.get("realism_authoring/room_preview/Room.glb") == glb_hash
                and inventory.get("realism_authoring/room_preview/acceptance.json") == acceptance_hash
                and all((scene / name).is_file() and hashlib.sha256((scene / name).read_bytes()).hexdigest() == digest
                        for name, digest in inventory.items() if name.startswith("realism_authoring/room/"))
                and previous.get("output_glb_sha256") == glb_hash
                and previous.get("final_acceptance_sha256") == acceptance_hash
                and previous.get("output_scene_fingerprint") == _scene_artifact_fingerprint(descendant)):
            return previous
    except (KeyError, OSError, RecoveryError, TypeError, ValueError):
        return None
    return None


def run(scene: Path, candidate_id: str) -> dict:
    scene = scene.resolve(strict=True)
    plan = recovery_plan(scene, "publication", candidate_id)
    if plan.get("safe_to_run") is not True:
        raise RecoveryError("Candidate is not publishable: " + "; ".join(plan.get("missing_evidence", [])))
    manifest = verify_candidate(scene, candidate_id)
    publication_path = scene / ".reliability" / "publication.json"
    already_published = current_publication(scene, candidate_id)
    if already_published:
        return already_published
    _assert_working_candidate(scene, candidate_id, manifest)
    source_fingerprint = _scene_artifact_fingerprint(manifest)
    command = [sys.executable, "-m", "litereality_agent.cli", "run", str(scene),
               "--from", "publish", "--through", "publish", "--strict",
               "--output-root", str(scene.parent)]
    completed = subprocess.run(command, cwd=Path.cwd(), check=False)
    if completed.returncode:
        return {"published": False, "candidate_id": candidate_id,
                "exit_code": completed.returncode, "stage": "publish"}
    final_acceptance_path = scene / "realism_authoring" / "room_preview" / "acceptance.json"
    try:
        final_acceptance_bytes = final_acceptance_path.read_bytes()
        final_acceptance = json.loads(final_acceptance_bytes)
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryError(f"Pinned publish stage returned success without readable final acceptance: {exc}") from exc
    if not isinstance(final_acceptance, dict) or final_acceptance.get("accepted") is not True:
        raise RecoveryError("Pinned publish stage did not accept the final exported scene")
    glb = scene / "realism_authoring" / "room_preview" / "Room.glb"
    if not glb.is_file() or not glb.stat().st_size:
        raise RecoveryError("Pinned publish stage did not produce a nonempty Room.glb")
    artifacts = [Path("realism_authoring/room")]
    preview = Path("realism_authoring/room_preview")
    if (scene / preview).is_dir():
        artifacts.append(preview)
    output = capture_candidate(scene, artifacts, stage="published-candidate", parent=candidate_id,
                               stage_status="completed", source_fingerprint=manifest.get("source_fingerprint"),
                               configuration_fingerprint=manifest.get("configuration_fingerprint"),
                               render_provenance={"publication_input_candidate": candidate_id,
                                                  "input_scene_fingerprint": source_fingerprint,
                                                  "transformation": "pinned upstream publish stage"})
    record = {"status": "published", "candidate_id": candidate_id,
              "published_candidate_id": output["candidate_id"],
              "input_scene_fingerprint": source_fingerprint,
              "output_scene_fingerprint": _scene_artifact_fingerprint(output),
              "output_glb_sha256": hashlib.sha256(glb.read_bytes()).hexdigest(),
              "final_acceptance_sha256": hashlib.sha256(final_acceptance_bytes).hexdigest(),
              "final_acceptance": "passed", "stage": "publish",
              "transformation": "pinned upstream publish stage and final export review"}
    _atomic_json(publication_path, record)
    return record


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("--candidate", required=True)
    args = parser.parse_args(argv)
    try:
        result = run(args.scene, args.candidate)
    except Exception as exc:
        print(json.dumps({"published": False, "error": f"{type(exc).__name__}: {exc}"}, indent=2))
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result.get("published") or result.get("status") == "published" else int(result.get("exit_code", 1))


if __name__ == "__main__":
    raise SystemExit(main())
