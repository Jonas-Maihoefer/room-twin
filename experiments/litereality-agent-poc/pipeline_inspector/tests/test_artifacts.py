from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from pipeline_inspector.artifacts import Inspector
from pipeline_inspector.runs import RunCatalog


def glb(path: Path, payload: bytes = b"{}") -> None:
    data = b"JSON" + len(payload).to_bytes(4, "little") + payload
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"glTF" + (2).to_bytes(4, "little") + (12 + len(data)).to_bytes(4, "little") + data)


def seed_attestation(root: Path) -> None:
    recipe = root / "scene_init/scene_stage/room_init/room/Room.py"
    preview = root / "scene_init/scene_stage/room_init/room_preview"
    layout, blend = preview / "room_layout.json", preview / "Room.blend"
    evidence = preview / "spatial_evidence.json"
    for path in (recipe, layout, blend, evidence):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(path.name, encoding="utf-8")
    state = root / ".litereality"
    state.mkdir(parents=True, exist_ok=True)
    (state / "pipeline.json").write_text(json.dumps({"stages": {"seed": {"status": "reused"}}}), encoding="utf-8")
    (state / "spatial_fidelity").mkdir()
    (state / "spatial_fidelity/seed.json").write_text(json.dumps({
        "schema": "room-twin-spatial-attestation/1", "stage": "seed", "passed": True,
        "policy": "strict", "report": {"passed": True, "compiled_scene": {"passed": True}},
        "output_fingerprints": {p.name: "sha256:" + hashlib.sha256(p.read_bytes()).hexdigest()
                                for p in (recipe, layout, blend, evidence)},
    }), encoding="utf-8")
    glb(preview / "Room.glb")


class InspectorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.inspector = Inspector(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def snapshot(self):
        return self.inspector.snapshot()

    def test_empty_run(self):
        d = self.snapshot()
        self.assertEqual(d["objects"], [])
        self.assertIsNone(d["room"])
        self.assertIsNone(d["pipeline"])
        self.assertIsNone(d["reliability"])

    def test_reliability_progress_is_reported_without_raw_error_text(self):
        path = self.root / ".reliability/progress.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({
            "run_id": "run-1", "status": "running", "stage": "author",
            "substage": "review", "candidate_id": "candidate-1", "worker_pid": 12,
            "provider": "gateway", "renderer": "native-blender", "heartbeat_at": "now",
            "last_meaningful_progress_at": "then", "usage": {"requests": 2},
            "last_error": {"classification": "gateway_502", "detail": "SECRET TOKEN"},
            "stop_reason": None,
        }), encoding="utf-8")
        report = self.snapshot()["reliability"]
        self.assertEqual("author", report["stage"])
        self.assertEqual("gateway_502", report["last_error"]["classification"])
        self.assertNotIn("detail", report["last_error"])
        self.assertNotIn("SECRET TOKEN", json.dumps(report))

    def test_partial_run_and_new_object_appears(self):
        crop = self.root / "scene_init/obj_stage/object_init/input/parsed_images/Scan/Chair0/crop.jpg"
        crop.parent.mkdir(parents=True)
        crop.write_bytes(b"jpeg")
        self.assertIn("Chair0", [x["id"] for x in self.snapshot()["objects"]])
        (self.root / "scene_init/obj_stage/object_init/input/parsed_images/Scan/Table0").mkdir()
        d = self.snapshot()
        self.assertIn("Table0", [x["id"] for x in d["objects"]])

    def test_correlates_crops_prompts_and_reference(self):
        base = self.root / "scene_init/obj_stage/object_init"
        crop = base / "input/parsed_images/Scan/Refrigerator0/frame_0.jpg"
        prompt = base / "object_refs/Scan/Refrigerator0/prompt.txt"
        ref = base / "object_refs/Scan/Refrigerator0/reference_1024.png"
        for p in (crop, prompt, ref):
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"data")
        o = self.snapshot()["objects"][0]
        self.assertEqual(o["id"], "Refrigerator0")
        self.assertTrue(o["availability"]["crops"])
        self.assertTrue(o["availability"]["prompt"])
        self.assertTrue(o["availability"]["reference"])

    def test_flat_trellis_glb(self):
        glb(self.root / "scene_init/obj_stage/reconstructed_objs/Chair0.glb")
        o = self.snapshot()["objects"][0]
        self.assertTrue(o["availability"]["glb"])
        self.assertEqual(o["route"], "TRELLIS")

    def test_nested_procedural_assets(self):
        base = self.root / "realism_authoring/objects/Table0/generated"
        base.mkdir(parents=True)
        (base / "object.py").write_text("raise RuntimeError('must never execute')", encoding="utf-8")
        (base / "object.md").write_text("fixture", encoding="utf-8")
        (base / "preview_render.png").write_bytes(b"image")
        glb(base / "builds/validated.glb")
        o = self.snapshot()["objects"][0]
        self.assertEqual(o["route"], "procedural")
        self.assertTrue(o["availability"]["code"])
        self.assertTrue(o["availability"]["glb"])
        self.assertEqual(o["stages"]["validation"], "unknown")

    def test_shared_chair_cluster_links_members(self):
        base = self.root / "scene_init/obj_stage/object_init"
        for name in ("Chair0", "Chair1"):
            p = base / f"input/parsed_images/Scan/{name}/crop.jpg"
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"image")
        p = base / "chair_clusters/input/generated/ChairCluster0.png"
        p.parent.mkdir(parents=True)
        p.write_bytes(b"image")
        prompt = base / "chair_clusters/input/prompts/ChairCluster0.txt"
        prompt.parent.mkdir(parents=True, exist_ok=True)
        prompt.write_text("wood stool reference", encoding="utf-8")
        c = base / "chair_clusters/input/chair_clusters.json"
        c.write_text(json.dumps({"clusters": [{"cluster_id":"ChairCluster0", "members":["Chair0","Chair1"]}]}), encoding="utf-8")
        rows = {x["id"]:x for x in self.snapshot()["objects"]}
        self.assertEqual(rows["Chair0"]["shared"], ["ChairCluster0"])
        self.assertTrue(rows["Chair0"]["availability"]["prompt"])
        self.assertNotIn("ChairCluster0", rows)

    def test_missing_and_malformed_manifests_and_partial_status(self):
        p = self.root / ".litereality/pipeline.json"
        p.parent.mkdir()
        p.write_text('{"stages":', encoding="utf-8")
        self.assertIsNone(self.snapshot()["pipeline"])
        p.write_text(json.dumps({"scan":"Kitchen","stages":{"reconstruct":{"status":"failed"}}}), encoding="utf-8")
        crop = self.root / "scene_init/obj_stage/object_init/input/parsed_images/K/Chair0/crop.jpg"
        crop.parent.mkdir(parents=True)
        crop.write_bytes(b"image")
        o = self.snapshot()["objects"][0]
        self.assertEqual(o["stages"]["reconstruction"], "failed")

    def test_newest_readable_room_glb_is_shown_without_seed_attestation(self):
        p = self.root / "scene_init/scene_stage/room_init/room_preview/Room.glb"
        glb(p)
        first = self.snapshot()["rooms"][0]
        self.assertTrue(first["readable"])
        self.assertFalse(first["current"])
        self.assertEqual(self.snapshot()["room"]["path"], p.relative_to(self.root).as_posix())
        newer = self.root / "realism_authoring/published/room_preview/Room.glb"
        glb(newer)
        selected = self.snapshot()["room"]
        self.assertEqual(selected["path"], newer.relative_to(self.root).as_posix())
        self.assertEqual(selected["validation"], "unknown")
        newer.write_bytes(b"glTF\x02\x00\x00\x00\x40\x00\x00\x00short")
        self.assertEqual(self.snapshot()["room"]["path"], p.relative_to(self.root).as_posix())

    def test_validation_requires_explicit_completion_and_glb(self):
        p = self.root / "scene_init/obj_stage/manifest.json"
        p.parent.mkdir(parents=True)
        p.write_text(json.dumps({"objects":[{"object":"Chair0","category":"chair","status":"ok"}]}), encoding="utf-8")
        glb(self.root / "scene_init/obj_stage/reconstructed_objs/Chair0.glb")
        self.assertEqual(self.snapshot()["objects"][0]["stages"]["validation"], "unknown")
        p.write_text(json.dumps({"objects":[{"object":"Chair0","category":"chair","status":"validated"}]}), encoding="utf-8")
        state = self.root / ".litereality/pipeline.json"
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text(json.dumps({"stages": {"reconstruct": {"status": "completed"}}}), encoding="utf-8")
        d = self.snapshot()
        self.assertEqual(d["objects"][0]["stages"]["validation"], "confirmed")
        self.assertEqual(d["counts"]["confirmed"], 1)

    def test_seed_attestation_status_does_not_hide_latest_room_preview(self):
        seed_attestation(self.root)
        snapshot = self.snapshot()
        self.assertEqual(snapshot["seedValidation"], "validated")
        self.assertTrue(snapshot["room"]["current"])
        (self.root / "scene_init/scene_stage/room_init/room_preview/Room.blend").write_text("changed", encoding="utf-8")
        stale = self.snapshot()
        self.assertEqual(stale["seedValidation"], "stale")
        self.assertEqual(stale["room"]["validation"], "stale")
        self.assertFalse(stale["room"]["current"])

    def test_invalidated_seed_and_quarantine_rejection_are_not_current_artifacts(self):
        active = self.root / "scene_init/scene_stage/room_init/room_preview/Room.glb"
        glb(active)
        status = self.root / ".litereality/pipeline.json"
        status.parent.mkdir(parents=True)
        status.write_text(json.dumps({"stages": {"seed": {"status": "invalidated"}}}), encoding="utf-8")
        archived = self.root / "scene_init/scene_stage/room_init/.layout-migrations/m1/Room.glb"
        glb(archived)
        rejected = self.root / ".litereality/spatial_fidelity/rejected/Room.py"
        rejected.parent.mkdir(parents=True)
        rejected.write_text("rejected", encoding="utf-8")
        snapshot = self.snapshot()
        paths = {a["path"] for o in snapshot["objects"] for a in o["artifacts"]}
        paths.update(a["path"] for a in snapshot["rooms"])
        self.assertEqual(snapshot["seedValidation"], "stale")
        self.assertIsNotNone(snapshot["room"])
        self.assertFalse(snapshot["room"]["current"])
        self.assertFalse(any(".layout-migrations" in p or "/rejected/" in p for p in paths))

    def test_selective_reconstruction_invalidation_marks_leftover_glb_noncurrent(self):
        status = self.root / ".litereality/pipeline.json"
        status.parent.mkdir(parents=True)
        status.write_text(json.dumps({"stages": {"reconstruct": {"status": "invalidated"}}}), encoding="utf-8")
        manifest = self.root / "scene_init/obj_stage/manifest.json"
        manifest.parent.mkdir(parents=True)
        manifest.write_text(json.dumps({"objects": [{"object": "Chair0", "status": "validated"}]}), encoding="utf-8")
        glb(self.root / "scene_init/obj_stage/reconstructed_objs/Chair0.glb")
        row = next(x for x in self.snapshot()["objects"] if x["id"] == "Chair0")
        self.assertTrue(row["availability"]["glb"])
        self.assertFalse(row["availability"]["glbCurrent"])
        self.assertEqual(row["stages"]["reconstruction"], "invalidated")
        self.assertEqual(row["stages"]["validation"], "invalidated")

    def test_rejected_authoring_outputs_are_not_shown_as_current(self):
        status = self.root / ".litereality/pipeline.json"
        status.parent.mkdir(parents=True)
        status.write_text(json.dumps({"stages": {"reconstruct": {"status": "completed"}, "author": {"status": "rejected"}}}), encoding="utf-8")
        generated = self.root / "realism_authoring/objects/Table0/generated"
        glb(generated / "Table0.glb")
        rejected = self.root / "realism_authoring/rejected/Table0/Room.py"
        rejected.parent.mkdir(parents=True)
        rejected.write_text("rejected recipe", encoding="utf-8")
        row = next(x for x in self.snapshot()["objects"] if x["id"] == "Table0")
        paths = {x["path"] for x in row["artifacts"]}
        self.assertEqual(row["stages"]["authoring"], "rejected")
        self.assertFalse(row["availability"]["glbCurrent"])
        self.assertEqual(row["stages"]["validation"], "rejected")
        self.assertFalse(any("/rejected/" in path for path in paths))

    def test_failed_or_rejected_seed_attestation_never_confirms_room(self):
        seed_attestation(self.root)
        report = self.root / ".litereality/spatial_fidelity/seed.json"
        record = json.loads(report.read_text(encoding="utf-8"))
        record["passed"] = False
        record["report"]["passed"] = False
        report.write_text(json.dumps(record), encoding="utf-8")
        snapshot = self.snapshot()
        self.assertEqual(snapshot["seedValidation"], "rejected")
        self.assertIsNotNone(snapshot["room"])
        self.assertFalse(snapshot["room"]["current"])

    def test_updated_artifact_revision(self):
        p = self.root / "object_refs/Chair0/prompt.txt"
        p.parent.mkdir(parents=True)
        p.write_text("one", encoding="utf-8")
        first = self.snapshot()["objects"][0]["prompts"][0]["revision"]
        p.write_text("updated prompt", encoding="utf-8")
        second = self.snapshot()["objects"][0]["prompts"][0]["revision"]
        self.assertNotEqual(first, second)

    def test_path_traversal_and_credentials_not_discovered(self):
        (self.root / ".env").write_text("TOKEN=secret", encoding="utf-8")
        (self.root / "credentials.json").write_text('{"token":"secret"}', encoding="utf-8")
        (self.root / "objects/Chair0/prompt.txt").parent.mkdir(parents=True)
        (self.root / "objects/Chair0/prompt.txt").write_text("safe", encoding="utf-8")
        d = self.snapshot()
        paths = {a["path"] for o in d["objects"] for a in o["artifacts"]}
        self.assertNotIn(".env", paths)
        self.assertNotIn("credentials.json", paths)
        self.assertIsNone(self.inspector.artifact("../../credentials"))

    def test_symlink_outside_run_rejected(self):
        outside = self.root.parent / (self.root.name + "-private")
        outside.mkdir(exist_ok=True)
        (outside / "Chair0.png").write_bytes(b"private")
        link = self.root / "objects/Chair0/private.png"
        link.parent.mkdir(parents=True)
        try:
            link.symlink_to(outside / "Chair0.png")
        except (OSError, NotImplementedError):
            self.skipTest("symlink creation unavailable")
        self.assertEqual(self.snapshot()["objects"], [])
        (outside / "Chair0.png").unlink()
        outside.rmdir()

    def test_inspection_does_not_modify_fixture(self):
        p = self.root / "objects/Chair0/prompt.txt"
        p.parent.mkdir(parents=True)
        p.write_text("unchanged", encoding="utf-8")
        before = hashlib.sha256(p.read_bytes()).hexdigest()
        for _ in range(3): self.snapshot()
        self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), before)

    def test_run_catalog_lists_incomplete_failed_completed_and_new_runs(self):
        def make_run(name, stages=None, artifacts=False):
            base = self.root / name / "output" / "Scan"
            if stages is not None:
                status = base / ".litereality/pipeline.json"
                status.parent.mkdir(parents=True, exist_ok=True)
                status.write_text(json.dumps({"scan":"Scan","stages":stages}), encoding="utf-8")
            if artifacts:
                (base / "scene_init").mkdir(parents=True, exist_ok=True)
            return base
        complete = {n:{"status":"completed"} for n in ("ingest","reconstruct","seed","author","publish")}
        finished = make_run("finished", complete)
        seed_attestation(finished)
        (finished / ".litereality/pipeline.json").write_text(json.dumps({"status":"completed","stages":complete}), encoding="utf-8")
        make_run("broken", {"ingest":{"status":"completed"},"reconstruct":{"status":"failed"}})
        make_run("partial", None, artifacts=True)
        catalog = RunCatalog(self.root)
        first = {x["label"].split("/")[0].strip():x["outcome"] for x in catalog.refresh()}
        self.assertIn("completed", first.values())
        self.assertIn("failed", first.values())
        self.assertIn("incomplete", first.values())
        make_run("later", {"ingest":{"status":"running"}})
        second = catalog.refresh()
        self.assertTrue(any(x["outcome"] == "running" for x in second))

    def test_current_validated_seed_is_reported_as_seed_ready(self):
        scan = self.root / "Kitchen"
        seed_attestation(scan)
        entry = RunCatalog(self.root).refresh()[0]
        self.assertEqual(entry["outcome"], "seed ready")

    def test_completed_terminal_marker_cannot_override_invalidated_seed(self):
        scan = self.root / "Kitchen"
        state = scan / ".litereality/pipeline.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"status": "completed", "stages": {
            "seed": {"status": "invalidated"}, "author": {"status": "completed"},
            "publish": {"status": "completed"},
        }}), encoding="utf-8")
        self.assertEqual(RunCatalog(self.root).refresh()[0]["outcome"], "stale")

    def test_catalog_selects_historical_run_after_completion(self):
        scan = self.root / "earlier" / "output" / "Kitchen"
        status = scan / ".litereality/pipeline.json"
        status.parent.mkdir(parents=True)
        status.write_text(json.dumps({"scan":"Kitchen","stages":{"ingest":{"status":"completed"},"reconstruct":{"status":"failed"}}}), encoding="utf-8")
        crop = scan / "scene_init/obj_stage/object_init/input/parsed_images/Kitchen/Chair0/crop.jpg"
        crop.parent.mkdir(parents=True)
        crop.write_bytes(b"old run")
        catalog = RunCatalog(self.root)
        entries = catalog.refresh()
        selected = next(x for x in entries if x["scan"] == "Kitchen")
        inspector = catalog.inspector(selected["id"])
        self.assertIsNotNone(inspector)
        snapshot = inspector[0].snapshot()
        self.assertEqual(snapshot["scan"], "Kitchen")
        self.assertEqual(snapshot["objects"][0]["id"], "Chair0")
        self.assertEqual(selected["outcome"], "failed")


if __name__ == "__main__":
    unittest.main()

