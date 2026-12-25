from __future__ import annotations

import hashlib
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

import pipeline_inspector.artifacts as artifacts_module
import pipeline_inspector.runs as runs_module
from pipeline_inspector.artifacts import Inspector
from pipeline_inspector.runs import RunCatalog


def make_run(root: Path) -> list[str]:
    ids = [*(f"Chair{i}" for i in range(5)), "Table0", "Table1", "Sofa0",
           "Refrigerator0", "Wall0_Door_0", "Wall0_Window_0"]
    base = root / "scene_init/obj_stage/object_init/input/parsed_images/Scan"
    for oid in ids:
        path = base / oid / "crop.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(oid.encode())

    refs = root / "scene_init/obj_stage/object_init/object_refs/Scan/Table0"
    refs.mkdir(parents=True)
    (refs / "prompt.txt").write_text("Table prompt", encoding="utf-8")
    (refs / "reference_1024.png").write_bytes(b"reference")
    (base / "Table0" / "crop.json").write_text(json.dumps({
        "dino_refined": True, "dino_iou": 0.9, "dino_prompt": "table",
    }), encoding="utf-8")
    source = root / "scene_init/obj_stage/images/Scan/Table0.png"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"source")

    generated = root / "realism_authoring/objects/Table0/generated"
    generated.mkdir(parents=True)
    (generated / "object.py").write_text("# fixture", encoding="utf-8")
    table_glb = root / "scene_init/obj_stage/reconstructed_objs/Table1.glb"
    table_glb.parent.mkdir(parents=True)
    table_glb.write_bytes(b"trellis")

    cluster = root / "scene_init/obj_stage/object_init/chair_clusters/input"
    cluster.mkdir(parents=True)
    (cluster / "chair_clusters.json").write_text(json.dumps({
        "clusters": [{"cluster_id": "ChairCluster0", "members": ["Chair0", "Chair1"]}],
    }), encoding="utf-8")
    (cluster / "ChairCluster0.png").write_bytes(b"shared")
    (cluster / "ChairCluster0.txt").write_text("shared prompt", encoding="utf-8")

    manifest = root / "scene_init/obj_stage/manifest.json"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(json.dumps({
        "objects": [{"object": "Table0", "category": "table", "route": "procedural"}],
        "openings": [{"opening": "Wall0_Door_0", "category": "door"}],
    }), encoding="utf-8")
    state = root / ".litereality/pipeline.json"
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"stages": {
        "reconstruct": {"status": "completed", "input_options": {"trellis_backend": "fixture"}},
        "author": {"status": "completed"},
    }}), encoding="utf-8")
    return ids


def without_refresh_time(snapshot: dict) -> dict:
    result = dict(snapshot)
    result.pop("refreshedAt", None)
    return result


class SnapshotConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ids = make_run(self.root)
        self.inspector = Inspector(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def test_old_shared_object_dir_interleaving_is_reproducible(self):
        # This small reproduction follows the old _walk/snapshot contract:
        # _walk mutates one shared set and snapshot reads it after traversal.
        shared = {"object_dirs": set()}
        full_walk_done, resume_first = threading.Event(), threading.Event()
        full_ids, partial_ids = set(self.ids), set(self.ids[:6])
        results = {}

        def legacy_walk_and_snapshot(name: str, discovered: set[str]):
            shared["object_dirs"] = set()
            shared["object_dirs"].update(discovered)
            if name == "first":
                full_walk_done.set()
                self.assertTrue(resume_first.wait(5))
            else:
                self.assertTrue(full_walk_done.wait(5))
            results[name] = set(shared["object_dirs"])
            if name == "second":
                resume_first.set()

        first = threading.Thread(target=legacy_walk_and_snapshot, args=("first", full_ids))
        second = threading.Thread(target=legacy_walk_and_snapshot, args=("second", partial_ids))
        first.start()
        second.start()
        first.join(5)
        second.join(5)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(len(results["first"]), 6)
        self.assertEqual(results["first"], partial_ids)

    def test_simultaneous_snapshots_keep_local_inventory_and_artifact_associations(self):
        expected = without_refresh_time(self.inspector.snapshot())
        original_walk = self.inspector._walk
        first_walk_done, resume_first = threading.Event(), threading.Event()

        def synchronized_walk():
            result = original_walk()
            if threading.current_thread().name == "snapshot-first":
                first_walk_done.set()
                if not resume_first.wait(5):
                    raise TimeoutError("second snapshot did not reach discovery")
            elif threading.current_thread().name == "snapshot-second":
                if not first_walk_done.wait(5):
                    raise TimeoutError("first snapshot did not reach discovery")
                resume_first.set()
            return result

        self.inspector._walk = synchronized_walk
        results = {}
        first = threading.Thread(target=lambda: results.setdefault("first", without_refresh_time(self.inspector.snapshot())), name="snapshot-first")
        second = threading.Thread(target=lambda: results.setdefault("second", without_refresh_time(self.inspector.snapshot())), name="snapshot-second")
        first.start()
        second.start()
        first.join(10)
        second.join(10)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(results["first"], expected)
        self.assertEqual(results["second"], expected)
        rows = {row["id"]: row for row in results["first"]["objects"]}
        self.assertEqual(len(rows), 11)
        self.assertTrue(rows["Table0"]["availability"]["prompt"])
        self.assertTrue(rows["Table0"]["availability"]["reference"])
        self.assertEqual(rows["Table0"]["route"], "procedural")
        self.assertEqual(rows["Table1"]["route"], "TRELLIS")
        self.assertEqual(rows["Chair0"]["shared"], ["ChairCluster0"])

    def test_reversed_filesystem_walk_order_produces_equivalent_snapshot(self):
        normal = without_refresh_time(self.inspector.snapshot())
        original_walk = artifacts_module.os.walk

        def reverse_walk(*args, **kwargs):
            for base, dirs, names in original_walk(*args, **kwargs):
                dirs.reverse()
                names.reverse()
                yield base, dirs, names

        with patch.object(artifacts_module.os, "walk", reverse_walk):
            reversed_order = without_refresh_time(self.inspector.snapshot())
        self.assertEqual(normal, reversed_order)

    def test_concurrent_artifact_requests_keep_published_indexes_available_and_newer_wins(self):
        first = self.inspector.snapshot()
        original_token = first["objects"][0]["artifacts"][0]["id"]
        original_walk = self.inspector._walk
        discovery_ready, continue_discovery = threading.Event(), threading.Event()

        def delayed_walk():
            result = original_walk()
            if threading.current_thread().name == "older-snapshot":
                discovery_ready.set()
                if not continue_discovery.wait(5):
                    raise TimeoutError("test did not release delayed snapshot")
            return result

        self.inspector._walk = delayed_walk
        older_result = {}
        older = threading.Thread(target=lambda: older_result.setdefault("snapshot", self.inspector.snapshot()), name="older-snapshot")
        older.start()
        self.assertTrue(discovery_ready.wait(5))
        self.assertIsNotNone(self.inspector.artifact(original_token))

        new_file = self.root / "objects/Chair0/new.txt"
        new_file.parent.mkdir(parents=True, exist_ok=True)
        new_file.write_text("new revision", encoding="utf-8")
        newer = self.inspector.snapshot()
        new_token = hashlib.sha256("objects/Chair0/new.txt".encode()).hexdigest()[:20]
        self.assertIn(new_token, {item["id"] for row in newer["objects"] for item in row["artifacts"]})
        self.assertIsNotNone(self.inspector.artifact(new_token))
        continue_discovery.set()
        older.join(10)
        self.assertFalse(older.is_alive())
        self.assertIsNotNone(self.inspector.artifact(new_token))


class CatalogConcurrencyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def make_catalog_run(self, name: str) -> Path:
        run = self.root / name / "output" / "Scan"
        state = run / ".litereality/pipeline.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"scan": name, "stages": {"ingest": {"status": "running"}}}), encoding="utf-8")
        return run

    def test_overlapping_refreshes_publish_matching_entries_and_inspectors(self):
        self.make_catalog_run("first")
        catalog = RunCatalog(self.root)
        slow_at_root, resume_slow = threading.Event(), threading.Event()
        original_walk = runs_module.os.walk

        def delayed_root_walk(*args, **kwargs):
            for base, dirs, names in original_walk(*args, **kwargs):
                yield base, dirs, names
                if (Path(base) == self.root and threading.current_thread().name == "slow-refresh"
                        and not slow_at_root.is_set()):
                    slow_at_root.set()
                    if not resume_slow.wait(5):
                        raise TimeoutError("test did not release delayed catalog refresh")

        catalog_module_os = runs_module.os
        result = {}
        with patch.object(catalog_module_os, "walk", delayed_root_walk):
            slow = threading.Thread(target=lambda: result.setdefault("slow", catalog.refresh()), name="slow-refresh")
            slow.start()
            self.assertTrue(slow_at_root.wait(5))
            self.make_catalog_run("second")
            fast = catalog.refresh()
            second = next(item for item in fast if item["scan"] == "second")
            self.assertIsNotNone(catalog.inspector(second["id"]))
            resume_slow.set()
            slow.join(10)
        self.assertFalse(slow.is_alive())
        self.assertIn("second", {item["scan"] for item in result["slow"]})
        entries, inspectors = catalog._published
        self.assertEqual(set(entries), set(inspectors))
        self.assertIsNotNone(catalog.inspector(second["id"]))


if __name__ == "__main__":
    unittest.main()
