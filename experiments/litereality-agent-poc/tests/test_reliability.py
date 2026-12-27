from __future__ import annotations

import json
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from reliability import (
    RecoveryError,
    _candidate_integrity,
    capture_candidate,
    promote,
    record_review,
    record_validation,
    recovery_plan,
    restore_candidate,
    verify_candidate,
)


class ReliabilityCheckpointTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="room-twin-reliability-")
        self.root = Path(self.temporary.name)
        self.room = self.root / "realism_authoring" / "room"
        self.room.mkdir(parents=True)
        (self.root / "scene.json").write_text('{"fixture":true}', encoding="utf-8")
        (self.room / "Room.py").write_text("scene = 'first'\n", encoding="utf-8")
        textures = self.room / "textures"
        textures.mkdir()
        (textures / "albedo.png").write_bytes(b"sanitized texture fixture")

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def capture(self, stage: str = "materials", **kwargs):
        return capture_candidate(self.root, [self.room], stage=stage, **kwargs)

    def test_candidate_is_content_addressed_and_immutable(self):
        candidate = self.capture(candidate_id="materials-1")
        self.assertTrue(verify_candidate(self.root, candidate["candidate_id"])["complete"])
        with self.assertRaises(RecoveryError):
            self.capture(candidate_id="materials-1")
        self.assertTrue((self.root / ".reliability/objects").is_dir())

    def test_provider_502_is_recorded_separately_from_failed_review(self):
        candidate = self.capture(candidate_id="materials-502")
        record_review(self.root, candidate["candidate_id"], status="provider_error",
                      result={"classification": "http_502"})
        plan = recovery_plan(self.root, "author-review", candidate["candidate_id"])
        self.assertEqual("provider_error", plan["review_status"])
        self.assertNotEqual("failed", plan["review_status"])

    def test_completed_pipeline_checkpoint_records_review_and_strict_validation(self):
        preview = self.root / "realism_authoring/room_preview"
        preview.mkdir(parents=True)
        review = self.root / "realism_authoring/acceptance/visual_review.json"
        review.parent.mkdir(parents=True)
        review.write_text(json.dumps({"pass": True, "score": 9,
                                      "all_objects_reviewed": True, "issues": []}), encoding="utf-8")
        (preview / "author_acceptance.json").write_text(json.dumps({
            "accepted": True, "visual_pass": True, "review": str(review),
        }), encoding="utf-8")
        attestation = self.root / ".litereality/spatial_fidelity/author.json"
        attestation.parent.mkdir(parents=True)
        attestation.write_text(json.dumps({"stage": "author", "passed": True,
                                           "validator": "room-twin-spatial-fidelity/4"}), encoding="utf-8")
        candidate = capture_candidate(self.root, [self.room, preview, attestation],
                                      stage="author-publish", candidate_id="accepted-run")
        verified = verify_candidate(self.root, candidate["candidate_id"])
        self.assertEqual("pending", verified["review"]["status"])
        self.assertEqual("pending", verified["validation"]["status"])
        self.assertFalse((self.root / ".reliability/accepted.json").exists())

    def test_missing_texture_blob_blocks_recovery_with_diagnostic(self):
        candidate = self.capture(candidate_id="materials-texture")
        texture = next(item for item in candidate["artifacts"] if item["path"].endswith("albedo.png"))
        (self.root / ".reliability/objects" / texture["sha256"][:2] / texture["sha256"]).unlink()
        with self.assertRaisesRegex(RecoveryError, "Missing or corrupt checkpoint dependency"):
            recovery_plan(self.root, "author-review", candidate["candidate_id"])

    def test_scene_change_after_render_does_not_change_checkpoint(self):
        candidate = self.capture(candidate_id="rendered")
        original = next(item for item in candidate["artifacts"] if item["path"].endswith("Room.py"))
        (self.room / "Room.py").write_text("scene = 'changed after render'\n", encoding="utf-8")
        verified = verify_candidate(self.root, "rendered")
        self.assertEqual(original["sha256"], next(item for item in verified["artifacts"] if item["path"].endswith("Room.py"))["sha256"])

    def test_preview_from_another_candidate_is_not_part_of_inventory(self):
        preview = self.root / "realism_authoring" / "room_preview"
        preview.mkdir()
        (preview / "preview.png").write_bytes(b"candidate one preview")
        first = self.capture(candidate_id="candidate-one")
        (preview / "preview.png").write_bytes(b"candidate two preview")
        second = self.capture(candidate_id="candidate-two")
        first_paths = {item["path"] for item in first["artifacts"]}
        self.assertNotIn("realism_authoring/room_preview/preview.png", first_paths)
        self.assertNotEqual(first["candidate_id"], second["candidate_id"])

    def test_worse_later_candidate_cannot_be_promoted_as_best(self):
        first = self.capture(candidate_id="best-so-far")
        record_review(self.root, first["candidate_id"], status="passed", result={"score": 8, "pass": True})
        promote(self.root, first["candidate_id"], kind="best_reviewed")
        second = self.capture(candidate_id="later-worse", parent=first["candidate_id"], iteration=2)
        record_review(self.root, second["candidate_id"], status="failed", result={"score": 4})
        with self.assertRaisesRegex(RecoveryError, "Cannot promote unreviewed or rejected"):
            promote(self.root, second["candidate_id"], kind="best_reviewed")
        pointer = json.loads((self.root / ".reliability/best_reviewed.json").read_text())
        self.assertEqual(first["candidate_id"], pointer["candidate_id"])

    def test_lower_scoring_passed_review_cannot_replace_best(self):
        first = self.capture(candidate_id="best-score")
        record_review(self.root, first["candidate_id"], status="passed", result={"score": 8, "pass": True})
        promote(self.root, first["candidate_id"], kind="best_reviewed")
        later = self.capture(candidate_id="lower-score", parent=first["candidate_id"], iteration=2)
        record_review(self.root, later["candidate_id"], status="passed", result={"score": 7, "pass": True})
        with self.assertRaisesRegex(RecoveryError, "does not measurably improve"):
            promote(self.root, later["candidate_id"], kind="best_reviewed")

    def test_candidate_metadata_is_not_published_for_an_unsafe_path(self):
        outside = self.root.parent / f"outside-{self.root.name}.txt"
        outside.write_text("do not checkpoint outside the run", encoding="utf-8")
        try:
            with self.assertRaisesRegex(RecoveryError, "outside run root"):
                capture_candidate(self.root, [outside], stage="materials", candidate_id="unsafe")
            self.assertFalse((self.root / ".reliability/candidates/unsafe/manifest.json").exists())
        finally:
            outside.unlink(missing_ok=True)

    def test_restore_keeps_candidate_evidence_and_recovers_files(self):
        candidate = self.capture(candidate_id="rollback-target")
        (self.room / "Room.py").write_text("partial interrupted write", encoding="utf-8")
        paths = restore_candidate(self.root, candidate["candidate_id"], dry_run=True)
        self.assertIn("realism_authoring/room/Room.py", paths)
        self.assertEqual("partial interrupted write", (self.room / "Room.py").read_text(encoding="utf-8"))
        restore_candidate(self.root, candidate["candidate_id"], dry_run=False)
        self.assertEqual("scene = 'first'\n", (self.room / "Room.py").read_text(encoding="utf-8"))
        self.assertTrue(verify_candidate(self.root, candidate["candidate_id"]))
        self.assertTrue(list((self.root / ".reliability/candidates").glob("pre-restore-*/manifest.json")))

    def test_restore_archives_and_removes_untracked_later_files(self):
        candidate = self.capture(candidate_id="exact-tree")
        extra = self.room / "textures" / "untracked-later.png"
        extra.write_bytes(b"later output")
        paths = restore_candidate(self.root, candidate["candidate_id"], dry_run=True)
        self.assertTrue(any("remove extra:" in item for item in paths))
        restore_candidate(self.root, candidate["candidate_id"], dry_run=False)
        self.assertFalse(extra.exists())
        archived = [path for path in (self.root / ".reliability/objects").glob("*/*")
                    if path.is_file()]
        self.assertTrue(any(path.read_bytes() == b"later output" for path in archived))

    def test_accepted_requires_review_and_spatial_validation(self):
        candidate = self.capture(candidate_id="accept-gates")
        with self.assertRaisesRegex(RecoveryError, "unreviewed or rejected"):
            promote(self.root, candidate["candidate_id"], kind="accepted")
        record_review(self.root, candidate["candidate_id"], status="passed", result={"pass": True})
        with self.assertRaisesRegex(RecoveryError, "before spatial validation"):
            promote(self.root, candidate["candidate_id"], kind="accepted")
        record_review(self.root, candidate["candidate_id"], status="passed",
                      result={"pass": True, "accepted": True, "reviewed_scene_fingerprint": "reviewed-scene"})
        record_validation(self.root, candidate["candidate_id"], status="passed", result={"passed": True})
        promote(self.root, candidate["candidate_id"], kind="accepted")

    def test_failed_retry_cannot_overwrite_prior_passed_review_or_validation(self):
        candidate = self.capture(stage="quality-control", candidate_id="keep-accepted")
        record_review(self.root, candidate["candidate_id"], status="passed",
                      result={"pass": True, "accepted": True, "reviewed_scene_fingerprint": "reviewed-scene"})
        record_validation(self.root, candidate["candidate_id"], status="passed", result={"passed": True})
        promote(self.root, candidate["candidate_id"], kind="accepted")
        with self.assertRaisesRegex(RecoveryError, "cannot replace.*passing review"):
            record_review(self.root, candidate["candidate_id"], status="provider_error",
                          result={"classification": "gateway_502"})
        with self.assertRaisesRegex(RecoveryError, "cannot replace prior passing validation"):
            record_validation(self.root, candidate["candidate_id"], status="failed", result={"passed": False})
        verified = verify_candidate(self.root, candidate["candidate_id"])
        self.assertEqual("passed", verified["review"]["status"])
        self.assertEqual("passed", verified["validation"]["status"])
        self.assertEqual("keep-accepted", json.loads((self.root / ".reliability/accepted.json").read_text())["candidate_id"])

    def test_publication_requires_exact_candidate_acceptance_review_validation_and_fingerprint(self):
        candidate = self.capture(stage="quality-control", candidate_id="publishable")
        fingerprint = __import__("reliability")._scene_artifact_fingerprint(candidate)
        acceptance_path = self.root / "realism_authoring/room_preview/author_acceptance.json"
        acceptance_path.parent.mkdir(parents=True, exist_ok=True)
        acceptance = {"candidate_id": "publishable", "scene_fingerprint": fingerprint,
                      "reviewed_scene_fingerprint": "reviewed-scene",
                      "accepted": True, "review_pass": True, "validation_pass": True}
        payload = json.dumps(acceptance).encode()
        acceptance_path.write_bytes(payload)
        record_review(self.root, "publishable", status="passed",
                      result={"pass": True, "accepted": True, "reviewed_scene_fingerprint": "reviewed-scene",
                              "acceptance_sha256": hashlib.sha256(payload).hexdigest()})
        record_validation(self.root, "publishable", status="passed", result={"passed": True})
        promote(self.root, "publishable", kind="accepted")
        self.assertTrue(recovery_plan(self.root, "publication", "publishable")["safe_to_run"])

        acceptance["candidate_id"] = "different-candidate"
        acceptance_path.write_text(json.dumps(acceptance), encoding="utf-8")
        plan = recovery_plan(self.root, "publication", "publishable")
        self.assertFalse(plan["safe_to_run"])
        self.assertTrue(any("not a successful acceptance" in item for item in plan["missing_evidence"]))

    def test_publication_rejects_missing_or_malformed_acceptance_and_unreviewed_candidate(self):
        candidate = self.capture(stage="quality-control", candidate_id="no-acceptance")
        plan = recovery_plan(self.root, "publication", "no-acceptance")
        self.assertFalse(plan["safe_to_run"])
        self.assertTrue(any("review evidence" in item for item in plan["missing_evidence"]))
        acceptance = self.root / "realism_authoring/room_preview/author_acceptance.json"
        acceptance.parent.mkdir(parents=True, exist_ok=True)
        acceptance.write_text("{", encoding="utf-8")
        plan = recovery_plan(self.root, "publication", "no-acceptance")
        self.assertTrue(any("missing or malformed" in item for item in plan["missing_evidence"]))

    def test_recovery_rejects_incomplete_stage_and_changed_source_or_configuration(self):
        with patch.dict(os.environ, {"LR_QUALITY_MODEL": "baseline-model"}):
            candidate = self.capture(candidate_id="materials-boundary")
            self.assertTrue(recovery_plan(self.root, "author-review", "materials-boundary")["safe_to_run"])
            (self.root / "scene.json").write_text('{"fixture":false}', encoding="utf-8")
            plan = recovery_plan(self.root, "author-review", "materials-boundary")
        self.assertFalse(plan["safe_to_run"])
        self.assertTrue(any("source scene fingerprint changed" in item for item in plan["missing_evidence"]))
        (self.root / "scene.json").write_text('{"fixture":true}', encoding="utf-8")
        with patch.dict(os.environ, {"LR_QUALITY_MODEL": "different-model"}):
            plan = recovery_plan(self.root, "author-review", "materials-boundary")
        self.assertFalse(plan["safe_to_run"])
        self.assertTrue(any("configuration changed" in item for item in plan["missing_evidence"]))
        manifest_path = self.root / ".reliability/candidates/materials-boundary/manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["stage_status"] = "interrupted"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(RecoveryError, "manifest integrity"):
            recovery_plan(self.root, "author-review", "materials-boundary")

        manifest["stage_status"] = "completed"
        manifest["stage"] = "seed"
        manifest["candidate_integrity_sha256"] = _candidate_integrity(manifest)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        plan = recovery_plan(self.root, "author-review", "materials-boundary")
        self.assertFalse(plan["safe_to_run"])
        self.assertTrue(any("incompatible" in item for item in plan["missing_evidence"]))

    def test_candidate_immutable_manifest_fields_are_integrity_checked(self):
        candidate = self.capture(candidate_id="manifest-integrity")
        path = self.root / ".reliability/candidates/manifest-integrity/manifest.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["source_fingerprint"] = "0" * 64
        path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(RecoveryError, "manifest integrity"):
            verify_candidate(self.root, candidate["candidate_id"])

    def test_interrupted_candidate_without_manifest_is_not_listed(self):
        incomplete = self.root / ".reliability/candidates/interrupted"
        incomplete.mkdir(parents=True)
        (incomplete / "partial.tmp").write_text("partial", encoding="utf-8")
        candidate = self.capture(candidate_id="completed")
        self.assertTrue(verify_candidate(self.root, candidate["candidate_id"]))
        with self.assertRaises(RecoveryError):
            verify_candidate(self.root, "interrupted")

    def test_failed_attempt_cannot_replace_latest_completed_candidate(self):
        completed = self.capture(candidate_id="completed-stage")
        failed = capture_candidate(self.root, [self.room], stage="author", stage_status="failed",
                                   candidate_id="failed-stage")
        self.assertEqual("failed", failed["stage_status"])
        pointer = json.loads((self.root / ".reliability/latest_completed.json").read_text())
        self.assertEqual(completed["candidate_id"], pointer["candidate_id"])

    def test_legacy_run_is_reported_without_mutation(self):
        (self.root / "realism_authoring/legacy-note.txt").write_text("legacy", encoding="utf-8")
        isolated = Path(self.temporary.name) / "legacy-run"
        (isolated / "realism_authoring").mkdir(parents=True)
        (isolated / "realism_authoring/Room.py").write_text("legacy", encoding="utf-8")
        before = (isolated / "realism_authoring/Room.py").read_bytes()
        plan = recovery_plan(isolated, "author-review")
        self.assertFalse(plan["safe_to_run"])
        self.assertEqual(before, (isolated / "realism_authoring/Room.py").read_bytes())


if __name__ == "__main__":
    unittest.main()
