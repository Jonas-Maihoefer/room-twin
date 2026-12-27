from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Deliberately skip datasets and operational logs: the inspector is for visual artifacts,
# not a general filesystem browser or a telemetry/log viewer.
SKIP_DIRS = {"rgbd", "usdz_files", "_responses", "logs", ".git", "__pycache__", ".live",
             ".layout-migrations", "test-upstream", "quarantine", "quarantined", "rejected", "invalidated", "stale"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
ALLOWED_EXTS = IMAGE_EXTS | {".glb", ".txt", ".md", ".py", ".json"}
DENY_NAMES = {".env", ".env.local", ".env.production", "credentials.json", "secrets.json"}
MAX_TEXT_BYTES = 2_000_000
OBJECT_ID = re.compile(r"^(?:[A-Za-z][A-Za-z0-9]*?\d+|Wall\d+_(?:Door|Window)_\d+)$")


def _json(path: Path) -> Any:
    try:
        if path.stat().st_size > MAX_TEXT_BYTES:
            return None
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return None


def _safe_relative(path: Path, root: Path) -> str | None:
    """Return a root-relative path only when every existing component is non-symlink."""
    try:
        rel = path.relative_to(root)
        cur = root
        for part in rel.parts:
            cur = cur / part
            if cur.is_symlink():
                return None
        resolved = path.resolve(strict=True)
        resolved.relative_to(root)
        return rel.as_posix()
    except (OSError, ValueError, RuntimeError):
        return None


def _mtime(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def _valid_glb(path: Path) -> bool:
    try:
        if path.stat().st_size < 20:
            return False
        with path.open("rb") as f:
            header = f.read(12)
        magic, version, declared = header[:4], int.from_bytes(header[4:8], "little"), int.from_bytes(header[8:12], "little")
        return magic == b"glTF" and version == 2 and declared == path.stat().st_size
    except OSError:
        return False


def _archived_component(name: str) -> bool:
    value = name.casefold().replace("_", "-")
    return value in SKIP_DIRS or value.startswith(("quarantine-", "quarantined-", "rejected-", "invalidated-", "stale-"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _seed_attestation(root: Path, pipeline: Any) -> str:
    """Trust a seed only when its strict report still matches active geometry outputs."""
    stages = pipeline.get("stages", {}) if isinstance(pipeline, dict) else {}
    seed = stages.get("seed", {}) if isinstance(stages, dict) else {}
    status = str(seed.get("status", "unknown")).casefold() if isinstance(seed, dict) else "unknown"
    if status in {"invalidated", "stale"}:
        return "stale"
    if status in {"rejected", "failed", "error"}:
        return "rejected"
    if status not in {"completed", "complete", "succeeded", "success", "reused"}:
        return "unknown"
    report_path = root / ".litereality" / "spatial_fidelity" / "seed.json"
    if _safe_relative(report_path, root) is None:
        return "unverified"
    record = _json(report_path)
    report = record.get("report") if isinstance(record, dict) else None
    compiled = report.get("compiled_scene") if isinstance(report, dict) else None
    if (not isinstance(record, dict) or record.get("schema") != "room-twin-spatial-attestation/1"
            or record.get("stage") != "seed" or record.get("passed") is not True
            or record.get("policy") != "strict" or not isinstance(report, dict)
            or report.get("passed") is not True or not isinstance(compiled, dict)
            or compiled.get("passed") is not True):
        return "rejected" if isinstance(record, dict) and record.get("passed") is False else "unverified"
    expected = record.get("output_fingerprints")
    if not isinstance(expected, dict):
        return "unverified"
    active = {
        "Room.py": root / "scene_init/scene_stage/room_init/room/Room.py",
        "room_layout.json": root / "scene_init/scene_stage/room_init/room_preview/room_layout.json",
        "Room.blend": root / "scene_init/scene_stage/room_init/room_preview/Room.blend",
        "spatial_evidence.json": root / "scene_init/scene_stage/room_init/room_preview/spatial_evidence.json",
    }
    for name, path in active.items():
        try:
            if not path.is_file() or expected.get(name) != "sha256:" + _sha256(path):
                return "stale"
        except OSError:
            return "stale"
    return "validated"


def _stage_status(stage_map: dict[str, Any], name: str) -> str:
    record = stage_map.get(name)
    if not isinstance(record, dict):
        return "unknown"
    value = str(record.get("status", "unknown")).casefold()
    return value or "unknown"


def _invalid_stage_status(value: str) -> bool:
    return value in {"invalidated", "stale", "rejected", "failed", "error"}


def _successful_stage(value: str) -> bool:
    return value in {"completed", "complete", "succeeded", "success", "reused"}


class Inspector:
    """Build small snapshots from a run directory. No writes or generated-code execution."""

    def __init__(self, run_dir: str | os.PathLike[str]):
        self.root = Path(run_dir).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("run directory must be a directory")
        self._publication_lock = threading.Lock()
        self._snapshot_generation = 0
        self._published_generation = 0
        self._published_index: tuple[int, dict[str, dict[str, Any]]] = (0, {})

    def _walk(self):
        files = []
        object_dirs = set()
        for base, dirs, names in os.walk(self.root, followlinks=False):
            base_path = Path(base)
            tail = base_path.parts
            if any(_archived_component(x) for x in tail[len(self.root.parts):]):
                dirs[:] = []
                continue
            dirs[:] = [d for d in dirs if not _archived_component(d) and not (base_path / d).is_symlink()]
            in_object_container = any(x in {"parsed_images", "object_refs", "opening_refs", "references", "objects", "procedural_objs", "generated_objects"} for x in tail[-3:])
            if in_object_container:
                object_dirs.update(d for d in dirs if OBJECT_ID.fullmatch(d) and not d.startswith("ChairCluster"))
            for name in names:
                path = base_path / name
                if path.suffix.lower() not in ALLOWED_EXTS:
                    continue
                if name.lower() in DENY_NAMES or name.startswith(".") or re.search(r"(credential|secret|api.?key|token|request.?record)", name, re.I):
                    continue
                rel = _safe_relative(path, self.root)
                if rel is None or path.is_dir():
                    continue
                try:
                    s = path.stat()
                except OSError:
                    continue
                if not stat.S_ISREG(s.st_mode):
                    continue
                files.append((path, rel, s.st_size, s.st_mtime_ns))
        # Sorting makes indexes and association input independent of os.walk order.
        files.sort(key=lambda item: item[1])
        return files, object_dirs

    def snapshot(self) -> dict[str, Any]:
        with self._publication_lock:
            self._snapshot_generation += 1
            generation = self._snapshot_generation
        files, object_dirs = self._walk()
        json_cache: dict[Path, Any] = {}

        def read_json(path: Path) -> Any:
            if path not in json_cache:
                json_cache[path] = _json(path)
            return json_cache[path]

        known: dict[str, dict[str, Any]] = {}
        by_rel: dict[str, dict[str, Any]] = {}
        for path, rel, size, mtime in files:
            token = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:20]
            item = {"id": token, "path": rel, "name": path.name, "ext": path.suffix.lower(), "size": size, "mtime": mtime, "revision": f"{mtime:x}-{size:x}"}
            known[token] = item
            by_rel[rel] = item

        pipeline_path = self.root / ".litereality" / "pipeline.json"
        pipeline = read_json(pipeline_path) if _safe_relative(pipeline_path, self.root) else None
        reliability_path = self.root / ".reliability" / "progress.json"
        reliability = read_json(reliability_path) if _safe_relative(reliability_path, self.root) else None
        if isinstance(reliability, dict):
            # Keep the inspector payload operational and credential-safe. It never includes
            # provider messages, environment values, request bodies, or headers.
            reliability = {key: reliability.get(key) for key in (
                "run_id", "status", "stage", "substage", "candidate_id", "worker_pid",
                "provider", "renderer", "operation_started_at", "heartbeat_at",
                "last_meaningful_progress_at", "last_successful_operation", "usage", "last_error",
                "stop_reason")}
            error = reliability.get("last_error")
            reliability["last_error"] = ({key: error.get(key) for key in ("classification", "exit_code")
                                          if key in error} if isinstance(error, dict) else None)
        manifest_path = self.root / "scene_init" / "obj_stage" / "manifest.json"
        manifest = read_json(manifest_path) if _safe_relative(manifest_path, self.root) else None
        if not isinstance(manifest, dict):
            manifest = {}
        stage_map = pipeline.get("stages", {}) if isinstance(pipeline, dict) else {}
        stage_map = stage_map if isinstance(stage_map, dict) else {}
        seed_validation = _seed_attestation(self.root, pipeline)
        objects: dict[str, dict[str, Any]] = {}
        reconstruct_stage = stage_map.get("reconstruct", {})
        reconstruct_stage = reconstruct_stage if isinstance(reconstruct_stage, dict) else {}
        reconstruct_status = _stage_status(stage_map, "reconstruct")
        author_status = _stage_status(stage_map, "author")
        reconstruct_options = reconstruct_stage.get("input_options", {})
        reconstruct_options = reconstruct_options if isinstance(reconstruct_options, dict) else {}
        # First discover every object identifier from directories, GLBs and manifests.
        # Artifact association happens only after this complete inventory exists.
        for oid in sorted(object_dirs, key=str.lower):
            objects.setdefault(oid, {"id": oid, "category": self._category(oid), "artifacts": [], "shared": [], "stages": {}})
        for path, rel, _, _ in files:
            path = Path(rel)
            if path.suffix.lower() == ".glb" and path.parent.name in {"reconstructed_objs", "objects", "procedural_objs", "generated_objects"} and OBJECT_ID.fullmatch(path.stem):
                oid = path.stem
                objects.setdefault(oid, {"id": oid, "category": self._category(oid), "artifacts": [], "shared": [], "stages": {}})
        # Merge reliable per-object metadata before associating any files.
        for group in (manifest.get("objects", []), manifest.get("openings", [])):
            if not isinstance(group, list):
                continue
            for entry in group:
                if not isinstance(entry, dict):
                    continue
                oid = entry.get("object") or entry.get("opening")
                if isinstance(oid, str) and OBJECT_ID.fullmatch(oid):
                    o = objects.setdefault(oid, {"id": oid, "category": entry.get("category") or self._category(oid), "artifacts": [], "shared": [], "stages": {}})
                    o["metadata"] = entry
                    o["category"] = entry.get("category") or entry.get("type") or o["category"]

        # Associate files in a separate pass, now that object discovery is complete.
        for _, rel, _, _ in files:
            path = Path(rel)
            if path.suffix.lower() == ".glb" and path.parent.name in {"reconstructed_objs", "objects", "procedural_objs", "generated_objects"} and OBJECT_ID.fullmatch(path.stem):
                objects[path.stem]["artifacts"].append(rel)
            for part in path.parts:
                if part in objects:
                    objects[part]["artifacts"].append(rel)

        chair_path = self.root / "scene_init/obj_stage/object_init/chair_clusters/input/chair_clusters.json"
        chairs = read_json(chair_path) if _safe_relative(chair_path, self.root) else None
        if isinstance(chairs, dict):
            for cluster in chairs.get("clusters", []):
                if not isinstance(cluster, dict):
                    continue
                cid = cluster.get("cluster_id")
                for member in cluster.get("members", []):
                    if member in objects:
                        objects[member]["shared"].append(cid or "chair-cluster")
                        objects[member]["artifacts"].extend(x[1] for x in files if cid and (cid in Path(x[1]).parts or Path(x[1]).stem == cid))

        object_rows = []
        for oid, o in sorted(objects.items(), key=lambda pair: pair[0].lower()):
            paths = sorted(set(o["artifacts"]))
            rels = [Path(p) for p in paths]
            refs = [p for p in rels if "object_refs" in p.parts or "opening_refs" in p.parts or "chair_clusters" in p.parts]
            source_images = [p for p in rels if "object_stage" in p.parts and "images" in p.parts and p.suffix.lower() in IMAGE_EXTS]
            crops = [p for p in rels if ("parsed_images" in p.parts or "crops" in p.parts) and p.suffix.lower() in IMAGE_EXTS]
            if not crops and not source_images:
                crops = [p for p in rels if "images" in p.parts and p.suffix.lower() in IMAGE_EXTS]
            dino_meta = []
            for meta_path in rels:
                if meta_path.suffix.lower() != ".json": continue
                meta_value = read_json(self.root.joinpath(*meta_path.parts))
                if isinstance(meta_value, dict) and any(k in meta_value for k in ("dino_refined", "dino_iou", "dino_prompt")):
                    dino_meta.append({"file": meta_path.name, "refined": meta_value.get("dino_refined"), "iou": meta_value.get("dino_iou"), "prompt": meta_value.get("dino_prompt"), "bbox": meta_value.get("bbox")})
            glbs = [p for p in rels if p.suffix.lower() == ".glb"]
            code = [p for p in rels if p.name.lower() in {"object.py", "build.py"}]
            preview = [p for p in rels if p.suffix.lower() in IMAGE_EXTS and any(k in p.name.lower() for k in ("preview", "render", "turntable", "validation"))]
            prompt = [p for p in rels if p.name.lower() == "prompt.txt" or p.suffix.lower() == ".txt" and ("prompt" in p.name.lower() or "prompts" in p.parts)]
            thumbnails = [p for p in refs + crops if p.suffix.lower() in IMAGE_EXTS]
            thumbnails.sort(key=lambda p: ("reference_1024" not in p.name and "clean_obj_reference" not in p.name, "stitched" not in p.name, str(p)))
            meta_status = (o.get("metadata") or {}).get("status")
            model_metadata = []
            visible_keys = {"provider", "model", "backend", "mode", "status", "reconstruction_mode", "validation", "validated", "attempt", "seed", "dino_iou"}
            for meta_path in rels:
                if meta_path.suffix.lower() != ".json": continue
                meta_value = read_json(self.root.joinpath(*meta_path.parts))
                if isinstance(meta_value, dict):
                    visible = {k: v for k, v in meta_value.items() if k.lower() in visible_keys and isinstance(v, (str, int, float, bool))}
                    if visible: model_metadata.append({"file": meta_path.name, "fields": visible})
            has_reconstruction_glb = any("scene_init" in p.parts for p in glbs)
            reconstruction_state = "available" if has_reconstruction_glb and _successful_stage(reconstruct_status) else "unknown"
            if _invalid_stage_status(reconstruct_status):
                reconstruction_state = reconstruct_status
            has_authored_glb = any("realism_authoring" in p.parts for p in glbs)
            artifact_stage_status = author_status if has_authored_glb else reconstruct_status
            validation_state = "confirmed" if meta_status in {"complete", "completed", "validated"} and glbs and _successful_stage(artifact_stage_status) else ("failed" if meta_status == "failed" else "unknown")
            if has_reconstruction_glb and _invalid_stage_status(reconstruct_status):
                validation_state = reconstruct_status
            if has_authored_glb and _invalid_stage_status(author_status):
                validation_state = author_status
            authoring_state = "available" if any("realism_authoring" in p.parts for p in rels) else "unknown"
            if authoring_state != "unknown":
                authoring_state = "available" if _successful_stage(author_status) else author_status
            stages = {
                "crops": "available" if crops else "unknown",
                "dino": "available" if dino_meta else "unknown",
                "prompt": "available" if prompt else "unknown",
                "reference": "available" if refs else "unknown",
                "reconstruction": reconstruction_state,
                "authoring": authoring_state,
                "validation": validation_state,
            }
            route_hint = (o.get("metadata") or {}).get("route") or (o.get("metadata") or {}).get("reconstruction_route")
            route = route_hint or ("opening" if "Door" in oid or "Window" in oid else "shared asset" if o["shared"] else "procedural" if code else "TRELLIS" if glbs or reconstruct_options.get("trellis_backend") else "unknown")
            def ids(items):
                return [by_rel[p.as_posix()] for p in items if p.as_posix() in by_rel]
            glb_current = bool(glbs) and _successful_stage(artifact_stage_status)
            object_rows.append({"id": oid, "category": o.get("category") or self._category(oid), "route": route, "shared": sorted(set(o["shared"])), "stages": stages, "availability": {"crops": bool(crops or source_images), "prompt": bool(prompt), "reference": bool(refs), "glb": bool(glbs), "glbCurrent": glb_current, "code": bool(code)}, "thumbnail": ids(thumbnails[:1])[0] if thumbnails else None, "sourceImages": ids(source_images), "crops": ids(crops), "dinoMeta": dino_meta, "modelMetadata": model_metadata, "references": ids(refs), "prompts": ids(prompt), "glbs": ids(glbs), "code": ids(code), "previews": ids(preview), "artifacts": [by_rel[p] for p in paths if p in by_rel], "metadata": o.get("metadata", {})})

        rooms = []
        for path, rel, size, mtime in files:
            if Path(rel).name.lower() == "room.glb" and any(s in Path(rel).parts for s in ("room_preview", "room", "published", "scene_stage")):
                item = by_rel[rel].copy()
                item["readable"] = _valid_glb(path)
                rooms.append(item)
        for item in rooms:
            item["validation"] = seed_validation if "scene_init" in Path(item["path"]).parts else "unknown"
            item["current"] = item["readable"] and item["validation"] == "validated"
        rooms.sort(key=lambda x: (x["mtime"], x["path"]), reverse=True)
        # Show the newest readable preview immediately. Seed attestation remains
        # available as status metadata, but it does not gate the preview viewer.
        room = next((r for r in rooms if r["readable"]), None)
        scan = self.root.name
        if isinstance(pipeline, dict) and isinstance(pipeline.get("scan"), str):
            scan = pipeline["scan"]
        completed_refs = sum(x["availability"]["reference"] for x in object_rows)
        available_glb = sum(x["availability"]["glb"] for x in object_rows)
        confirmed = sum(x["stages"]["validation"] == "confirmed" for x in object_rows)
        last_mtime = max((x[3] for x in files), default=0)
        # Publish one complete index at a time; artifact requests can run in
        # parallel with polling and must not observe a partially rebuilt map. A
        # slower older snapshot may not replace an index from a newer request.
        with self._publication_lock:
            if generation > self._published_generation:
                self._published_index = (generation, known)
                self._published_generation = generation
        return {"scan": scan, "runDir": self.root.name, "pipeline": pipeline if isinstance(pipeline, dict) else None, "stages": stage_map, "seedValidation": seed_validation, "reliability": reliability, "objects": object_rows, "counts": {"objects": len(object_rows), "references": completed_refs, "assets3d": available_glb, "confirmed": confirmed}, "room": room, "rooms": rooms, "lastModified": last_mtime, "refreshedAt": datetime.now(timezone.utc).isoformat(), "fileCount": len(files)}

    @staticmethod
    def _category(oid: str) -> str:
        if "Door" in oid: return "door"
        if "Window" in oid: return "window"
        if oid.startswith("Chair"): return "chair"
        match = re.match(r"([A-Za-z]+)", oid)
        return match.group(1).lower() if match else "object"

    def artifact(self, token: str) -> tuple[Path, dict[str, Any]] | None:
        _generation, known = self._published_index
        item = known.get(token)
        if not item:
            return None
        path = self.root.joinpath(*Path(item["path"]).parts)
        if _safe_relative(path, self.root) != item["path"]:
            return None
        try:
            if path.stat().st_size != item["size"] or path.stat().st_mtime_ns != item["mtime"]:
                return None
        except OSError:
            return None
        return path, item


