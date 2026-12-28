from __future__ import annotations

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import review_candidate  # noqa: E402
from reliability import capture_candidate, restore_candidate  # noqa: E402


class ReviewOnlyRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="room-twin-review-")
        self.scene = Path(self.temp.name) / "scan"
        self.scene.mkdir()
        (self.scene / "scene.json").write_text("{}", encoding="utf-8")
        room = self.scene / "realism_authoring/room"
        room.mkdir(parents=True)
        (room / "Room.py").write_text("SHELL = {}\n", encoding="utf-8")
        self.context = types.SimpleNamespace(
            scene_dir=self.scene,
            authored_room=room,
            preview_dir=self.scene / "realism_authoring/room_preview",
            authoring_root=self.scene / "realism_authoring",
            state_path=self.scene / ".litereality/pipeline.json",
            scan="scan",
            environment={},
        )

    def tearDown(self):
        self.temp.cleanup()

    def restored_candidate(self, candidate_id="materials-parent"):
        candidate = capture_candidate(self.scene, [self.scene / "realism_authoring/room"],
                                      stage="materials", candidate_id=candidate_id)
        restore_candidate(self.scene, candidate_id, dry_run=False)
        return candidate

    def modules(self, finish=None, validation=None, gate=None, run_module=None):
        packages = {}
        for name in (
            "litereality_agent", "litereality_agent.pipeline",
            "litereality_agent.pipeline.realism_authoring",
            "litereality_agent.pipeline.room_qc", "litereality_agent.pipeline.support",
            "spatial_fidelity", "spatial_fidelity.pipeline",
        ):
            packages[name] = types.ModuleType(name)
            packages[name].__path__ = []
        context_module = types.ModuleType("litereality_agent.pipeline.context")
        context_module.RunContext = types.SimpleNamespace(resolve=lambda _scene: self.context)
        acceptance = types.ModuleType("litereality_agent.pipeline.realism_authoring.acceptance")
        acceptance.finish = finish or (lambda *_args: {})
        validate_module = types.ModuleType("litereality_agent.pipeline.room_qc.validate")
        validate_module.validate = validation or (lambda *_args: {"pass": True})
        support = types.ModuleType("litereality_agent.pipeline.support")
        support.run_module = run_module or (lambda *_args, **_kwargs: (0, "build.log"))
        packages["spatial_fidelity.pipeline"].gate_stage = gate or (lambda *_args: {"passed": True})
        packages.update({
            "litereality_agent.pipeline.context": context_module,
            "litereality_agent.pipeline.realism_authoring.acceptance": acceptance,
            "litereality_agent.pipeline.room_qc.validate": validate_module,
            "litereality_agent.pipeline.support": support,
        })
        return packages

    def test_quality_recovery_calls_review_and_never_author_materials(self):
        calls = []
        def finish(context, options):
            calls.append((context, options))
            return {"accepted": False, "status": "needs_repair"}
        with patch.dict(sys.modules, self.modules(finish=finish)):
            result = review_candidate.run(self.scene, "quality-control")
        self.assertFalse(result["accepted"])
        self.assertEqual(1, len(calls))
        self.assertEqual(0, calls[0][1]["repair_rounds"])
        self.assertFalse(calls[0][1].get("materials", False))
        self.assertFalse(calls[0][1].get("refine_objects", False))

    def test_validation_recovery_uses_strict_spatial_gate_without_model_review(self):
        calls = []
        def validate(room, preview):
            calls.append("validate")
            return {"pass": True}
        with patch.dict(sys.modules, self.modules(validation=validate)):
            result = review_candidate.run(self.scene, "validation")
        self.assertTrue(result["passed"])
        self.assertEqual(["validate"], calls)
        self.assertTrue((self.scene / "realism_authoring/acceptance/recovery_validation.json").is_file())

    def test_completed_review_marks_author_reusable_only_after_strict_spatial_gate(self):
        self.restored_candidate()
        review_path = self.scene / "realism_authoring/acceptance/mock-review.json"
        review_path.parent.mkdir(parents=True, exist_ok=True)
        review_path.write_text('{"pass": true, "score": 9, "issues": [], "all_objects_reviewed": true}', encoding="utf-8")
        def finish(_context, options):
            self.assertEqual(0, options["repair_rounds"])
            self.context.preview_dir.mkdir(exist_ok=True)
            return {"accepted": True, "status": "accepted", "support_pass": True,
                    "visual_pass": True, "review": str(review_path),
                    # The pinned acceptance.finish() returns its fingerprint as a structured object.
                    "fingerprint": {"source": {"Room.py": "abc"}, "build": {"Room.glb": "def"}}}
        with patch.dict(sys.modules, self.modules(finish=finish)):
            result = review_candidate.run(self.scene, "quality-control", "materials-parent")
        self.assertTrue(result["accepted"])
        state = __import__("json").loads(self.context.state_path.read_text(encoding="utf-8"))
        self.assertEqual("completed", state["stages"]["author"]["status"])
        candidate_id = __import__("json").loads(
            (self.scene / ".reliability/latest_completed.json").read_text(encoding="utf-8"))["candidate_id"]
        manifest = __import__("json").loads(
            (self.scene / ".reliability/candidates" / candidate_id / "manifest.json").read_text(encoding="utf-8"))
        before = __import__("json").loads(
            (self.scene / ".reliability/candidates" / manifest["parent_candidate"] / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual("materials-parent", before["parent_candidate"])

    def test_gateway_502_is_checkpointed_as_provider_error_not_negative_review(self):
        self.restored_candidate()
        def finish(_context, _options):
            return {"accepted": False, "status": "needs_repair", "support_pass": True,
                    "error": "HTTP 502 Bad Gateway"}
        with patch.dict(sys.modules, self.modules(finish=finish)):
            result = review_candidate.run(self.scene, "quality-control", "materials-parent")
        self.assertFalse(result["accepted"])
        candidate_id = result["checkpoint_candidate"]
        manifest = __import__("json").loads(
            (self.scene / ".reliability/candidates" / candidate_id / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual("provider_error", manifest["review"]["status"])
        self.assertEqual("gateway_502", manifest["review"]["result"]["classification"])

    def test_checkpoint_records_only_pairs_from_the_current_review_attempt(self):
        import hashlib
        acceptance = self.scene / "realism_authoring/acceptance"
        stale = acceptance / "attempt-old/round_00/compare/pairs"
        current = acceptance / "attempt-current/round_00/compare-new/pairs"
        stale.mkdir(parents=True)
        current.mkdir(parents=True)
        stale_cache = current.parent.parent / "compare/pairs"
        stale_cache.mkdir(parents=True)
        (stale / "pair_00001.png").write_bytes(b"old")
        (stale_cache / "pair_00001.png").write_bytes(b"stale cache")
        (current / "pair_00001.png").write_bytes(b"current")
        validation = current.parent.parent / "validation.json"
        validation.write_text('{}', encoding="utf-8")
        manifest = review_candidate._checkpoint(self.scene, self.context, stage="quality-control",
                                                parent=None, review_result={"validation": str(validation)})
        provenance = manifest["render_provenance"]
        self.assertEqual({"pair_00001.png": hashlib.sha256(b"current").hexdigest()},
                         provenance["review_render_sha256"])
        self.assertEqual("blender-proxy", provenance["renderer"])
        self.assertFalse(provenance["backend_attested"])

    def test_checkpoint_does_not_claim_prior_pairs_without_review_evidence(self):
        pairs = self.scene / "realism_authoring/acceptance/attempt-old/round_00/compare/pairs"
        pairs.mkdir(parents=True)
        (pairs / "pair_00001.png").write_bytes(b"old")
        manifest = review_candidate._checkpoint(self.scene, self.context, stage="before-quality-control",
                                                parent=None)
        self.assertEqual({}, manifest["render_provenance"]["review_render_sha256"])

    def test_selected_candidate_mismatch_blocks_downstream_review(self):
        self.restored_candidate("selected")
        other = capture_candidate(self.scene, [self.scene / "realism_authoring/room"],
                                  stage="materials", candidate_id="other")
        with self.assertRaisesRegex(RuntimeError, "Working candidate is 'selected'"):
            review_candidate._assert_selected_candidate_is_working(self.scene, other["candidate_id"])

    def test_stale_preview_bytes_block_review_for_restored_candidate(self):
        preview = self.scene / "realism_authoring/room_preview"
        preview.mkdir(parents=True)
        render = preview / "front.png"
        render.write_bytes(b"selected scene render")
        candidate = capture_candidate(self.scene, [self.scene / "realism_authoring/room", preview],
                                      stage="materials", candidate_id="preview-owner")
        restore_candidate(self.scene, candidate["candidate_id"], dry_run=False)
        render.write_bytes(b"stale preview from another scene")
        with self.assertRaisesRegex(RuntimeError, "room_preview/front.png"):
            review_candidate._assert_selected_candidate_is_working(self.scene, candidate["candidate_id"])


if __name__ == "__main__":
    unittest.main()
