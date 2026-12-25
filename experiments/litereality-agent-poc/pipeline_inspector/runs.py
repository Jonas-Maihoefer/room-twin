from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path
from typing import Any

from .artifacts import Inspector, SKIP_DIRS, _json, _seed_attestation


class RunCatalog:
    """Discover completed, failed, incomplete, and running scan outputs under a chosen root."""

    def __init__(self, runs_root: str | os.PathLike[str]):
        self.root = Path(runs_root).expanduser().resolve(strict=True)
        if not self.root.is_dir():
            raise ValueError("runs root must be a directory")
        self._publication_lock = threading.Lock()
        self._refresh_generation = 0
        self._published_generation = 0
        self._published: tuple[dict[str, dict[str, Any]], dict[str, Inspector]] = ({}, {})

    def refresh(self) -> list[dict[str, Any]]:
        with self._publication_lock:
            self._refresh_generation += 1
            generation = self._refresh_generation
            _previous_entries, previous_inspectors = self._published
        found: dict[str, dict[str, Any]] = {}
        inspectors: dict[str, Inspector] = {}
        for base, dirs, names in os.walk(self.root, followlinks=False):
            path = Path(base)
            depth = len(path.relative_to(self.root).parts)
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not (path / d).is_symlink()]
            # Keep discovery bounded even if a run contains a deeply nested dataset.
            if depth >= 7:
                dirs[:] = []
            has_state = ".litereality" in dirs or ".litereality" in names
            has_run_layout = (
                ("scene_init" in dirs and any(
                    (path / "scene_init" / stage).is_dir()
                    for stage in ("obj_stage", "scene_stage")
                ))
                or ("realism_authoring" in dirs and any(
                    (path / "realism_authoring" / stage).is_dir()
                    for stage in ("objects", "published")
                ))
            )
            # Pipeline source checkouts can contain scene_init and realism_authoring
            # packages too. Only accept markerless candidates in a conventional
            # output/<scan> directory or when their child layout looks like run data.
            if not has_state and path.parent.name.casefold() != "output" and not has_run_layout:
                continue
            if path.name == ".litereality":
                continue
            candidate = path
            # A run root owns everything below it. Don't recursively probe its
            # artifacts for nested run candidates; large output trees can stall
            # the catalog endpoint before the selector is populated.
            dirs[:] = []
            rel = candidate.relative_to(self.root).as_posix() or "."
            rid = hashlib.sha256(rel.encode("utf-8")).hexdigest()[:16]
            status_path = candidate / ".litereality" / "pipeline.json"
            status = _json(status_path)
            stages = status.get("stages", {}) if isinstance(status, dict) else {}
            stages = stages if isinstance(stages, dict) else {}
            values = [str(v.get("status", "")).lower() for v in stages.values() if isinstance(v, dict)]
            terminal = str(status.get("status", "")).lower() if isinstance(status, dict) else ""
            seed_status = str(stages.get("seed", {}).get("status", "")).lower() if isinstance(stages.get("seed"), dict) else ""
            seed_validation = _seed_attestation(candidate, status)
            if terminal in {"failed", "error", "rejected"} or any(v in {"failed", "error", "rejected"} for v in values):
                outcome = "failed"
            elif "running" in values or "in_progress" in values:
                outcome = "running"
            elif seed_status in {"invalidated", "stale"} or seed_validation == "stale":
                outcome = "stale"
            elif seed_status in {"completed", "complete", "succeeded", "success", "reused"} and seed_validation != "validated":
                outcome = "incomplete"
            elif seed_validation == "validated":
                downstream = [str(stages.get(name, {}).get("status", "")).lower()
                              for name in ("author", "publish") if isinstance(stages.get(name), dict)]
                if not downstream or all(value in {"", "unknown", "pending", "skipped"} for value in downstream):
                    outcome = "seed ready"
                elif all(str(stages.get(name, {}).get("status", "")).lower()
                         in {"completed", "complete", "succeeded", "success", "reused"}
                         for name in ("author", "publish")):
                    outcome = "completed"
                else:
                    outcome = "incomplete"
            elif terminal in {"completed", "complete", "succeeded", "success"} or len(values) >= 5 and all(v in {"completed", "complete", "succeeded", "success", "reused"} for v in values):
                outcome = "completed"
            elif any(v in {"invalidated", "stale"} for v in values):
                outcome = "stale"
            else:
                outcome = "incomplete"
            markers = [candidate / ".litereality" / "pipeline.json", candidate / "scene_init", candidate / "realism_authoring"]
            changed = 0
            for marker in markers:
                try: changed = max(changed, marker.stat().st_mtime_ns)
                except OSError: pass
            scan = status.get("scan") if isinstance(status, dict) else None
            label_parts = [] if rel == "." else rel.split("/")
            label = " / ".join(label_parts) if label_parts else str(scan or candidate.name)
            if isinstance(scan, str) and scan and scan != candidate.name:
                label = f"{label} · {scan}"
            try:
                inspector = previous_inspectors.get(rid)
                if inspector is None or inspector.root != candidate.resolve():
                    inspector = Inspector(candidate)
            except (OSError, ValueError):
                continue
            found[rid] = {"id": rid, "label": label, "path": rel, "scan": scan or candidate.name, "outcome": outcome, "lastModified": changed, "stageCount": len(values)}
            inspectors[rid] = inspector
        # Publish entries and their inspectors together. A delayed older refresh
        # cannot replace the catalog produced by a newer request.
        with self._publication_lock:
            if generation > self._published_generation:
                self._published = (found, inspectors)
                self._published_generation = generation
            entries, _current_inspectors = self._published
        return sorted(entries.values(), key=lambda x: (x["lastModified"], x["label"].lower()), reverse=True)

    def inspector(self, rid: str | None) -> tuple[Inspector, dict[str, Any]] | None:
        entries, inspectors = self._published
        if not entries:
            self.refresh()
            entries, inspectors = self._published
        if rid is None:
            listing = sorted(entries.values(), key=lambda x: (x["lastModified"], x["label"].lower()), reverse=True)
            rid = listing[0]["id"] if listing else None
        if rid not in entries or rid not in inspectors:
            return None
        return inspectors[rid], entries[rid]
