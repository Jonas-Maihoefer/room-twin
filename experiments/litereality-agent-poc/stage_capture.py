"""Automatic observations. No pipeline decision reads this output."""
import datetime
import hashlib
import json
import os
import sys
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

from diagnostics.spatial_stages import stages
from reliability import _store_blob
from spatial_fidelity.pipeline import _compiled_evidence


def _write(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False, default=str)


def observe(stage, room=None, preview=None, *, extra=None, decision=None, shell=None, candidate=None, parent=None):
    if not os.getenv("LR_OBSERVE_SCENE"):
        return
    try:
        _capture(stage, room, preview, extra, decision, shell, candidate, parent)
    except Exception as exc:
        print(f"SPATIAL CAPTURE FAILED {stage}: {exc}", file=sys.stderr, flush=True)


def _capture(stage, room, preview, extra, decision, shell, candidate, parent):
    scene = Path(os.environ["LR_OBSERVE_SCENE"]).resolve(strict=True)
    attempt = uuid.UUID(os.environ["LR_OBSERVE_ATTEMPT"]).hex
    root = scene / ".reliability" / "spatial" / attempt
    if root.resolve() != root:
        raise ValueError("Linked diagnostics directory")
    event = root / f"{time.time_ns():020d}-{uuid.uuid4().hex}"
    event.mkdir(parents=True)
    ref = scene / ".litereality/reconciled_layout.json"
    files, errors = {}, []
    info = dict(stage=stage, run=str(scene), attempt=attempt, observation_id=event.name,
                observed_at_utc=datetime.datetime.now(datetime.UTC).isoformat(),
                revision=os.getenv("LR_OBSERVE_REVISION"), upstream=os.getenv("LR_UPSTREAM_REVISION"),
                candidate=candidate or os.getenv("LR_OBSERVE_CANDIDATE") or None,
                parent=parent, artifacts=files, errors=errors)
    _write(event / "started.json", info)

    def preserve(path):
        path = Path(path).absolute()
        if path.resolve() != path or not path.is_relative_to(scene):
            raise ValueError(f"Outside observation root: {path}")
        digest = stages.sha(path)
        # Reuse the immutable blob store, without registering a recovery candidate.
        blob = _store_blob(scene, path, digest)
        files[path.relative_to(scene).as_posix()] = dict(sha256=digest, blob=blob.relative_to(scene).as_posix())
        return blob

    def snapshot(kind, path, manifest=None):
        output = event / (kind + ".json")
        try:
            prior = None
            for record in sorted(root.glob("*/" + output.name), reverse=True):
                if record.parent.name >= event.name:
                    continue
                if stage == "layout.proposed":
                    # solve() branches from current, never from a rejected sibling.
                    metadata = json.loads(record.with_name("started.json").read_text(encoding="utf-8"))
                    if metadata["stage"] not in {"layout.deterministic", "layout.fallback", "layout.accepted"}:
                        continue
                prior = record
                break
            stages.record(SimpleNamespace(
                reference=ref, input=path, manifest=manifest, entity_map=None, format=kind,
                stage=stage, candidate_id=info["candidate"] or info["artifact_identity"],
                previous=prior, output=output))
            info[kind] = output.name
        except Exception as exc:
            errors.append(f"{kind}: {exc}")

    try:
        if decision is not None:
            _write(event / "decision.json", decision)
        if extra is not None:
            preserve(extra)
        if shell is not None:
            _write(event / "proposal.json", shell)
            preserve(event / "proposal.json")
        if room is not None:
            room = Path(room)
            if not room.is_dir() or not room.resolve().is_relative_to(scene):
                raise ValueError(f"Missing or external room: {room}")
            for path in sorted(room.rglob("*")):
                if path.is_file() and path.suffix.lower() in {".py", ".json", ".glb", ".blend", ".jpg", ".jpeg", ".png", ".exr", ".webp"}:
                    preserve(path)
        if preview is not None:
            preview = Path(preview)
            for name in ("Room.blend", "Room.glb", "room_layout.json", "manifest.json", "spatial_evidence.json"):
                try:
                    preserve(preview / name)
                except OSError as exc:
                    errors.append(str(exc))
        info["artifact_identity"] = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()
        preserve(ref)
        if shell is not None:
            snapshot("shell", event / "proposal.json")
        if room and (room / "Room.py").is_file():
            snapshot("recipe", room / "Room.py")
        elif not shell:
            info["limitation"] = "Object-only evidence. No room placement until assembly."
        if preview:
            layout, manifest = preview / "room_layout.json", preview / "manifest.json"
            snapshot("layout", layout, manifest)
            evidence = preview / "spatial_evidence.json"
            _compiled_evidence(evidence, preview / "Room.blend", layout, manifest)
            snapshot("compiled", evidence)
    except Exception as exc:
        errors.append(str(exc))
    finally:
        _write(event / "event.json", info)
        if errors:
            print(f"SPATIAL CAPTURE GAP {stage}: {errors}", file=sys.stderr, flush=True)
