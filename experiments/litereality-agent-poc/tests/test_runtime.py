from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "model_gateway"))
from runtime import (  # noqa: E402
    LoopDetector,
    ProgressState,
    RunLock,
    RuntimeStop,
    UsageBudget,
    classify_provider_error,
    retry_delay,
    supervise_process,
    validate_model_configuration,
    main as runtime_main,
)
from reliability import capture_candidate  # noqa: E402
import vlm_client  # noqa: E402


class RuntimeReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="room-twin-runtime-")
        self.root = Path(self.temporary.name)
        self.root.mkdir(exist_ok=True)

    def tearDown(self):
        self.temporary.cleanup()

    def test_provider_categories_keep_provider_error_separate_from_review(self):
        self.assertEqual("gateway_502", classify_provider_error(status=502).classification)
        self.assertTrue(classify_provider_error(status=502).ambiguous)
        self.assertEqual("quota_exhausted", classify_provider_error(status=429, message="hourly quota exhausted").classification)
        self.assertFalse(classify_provider_error(status=429, message="hourly quota exhausted").retryable)
        self.assertEqual("policy_rejection", classify_provider_error(message="content policy refusal").classification)
        self.assertFalse(classify_provider_error(message="content policy refusal").retryable)
        self.assertEqual("network_timeout", classify_provider_error(timed_out=True).classification)
        self.assertEqual("empty_response", classify_provider_error(empty_response=True).classification)

    def test_empty_model_fails_before_request_and_explicit_model_is_preserved(self):
        with self.assertRaisesRegex(RuntimeStop, "request was not sent"):
            validate_model_configuration(" ", "provider")
        self.assertEqual("model/explicit", validate_model_configuration(" model/explicit ", "provider"))

    def test_gateway_empty_model_role_fails_before_transport(self):
        calls = []
        with self.assertRaisesRegex(vlm_client.VLMError, "request was not sent"):
            vlm_client.ask("", ["prompt"], transport=lambda *args: calls.append(args))
        self.assertEqual([], calls)
        self.assertEqual("gwdg/deepseek-v4-flash-0731", vlm_client.MODEL_BY_ROLE["author"])

    def test_retry_backoff_is_bounded(self):
        self.assertEqual(1, retry_delay(1))
        self.assertEqual(30, retry_delay(99))

    def test_budget_persists_and_blocks_before_overspend(self):
        ledger = UsageBudget(self.root / "usage.json", {"requests": 2, "input_tokens": 30})
        ledger.record(requests=1, retry_requests=0, input_tokens=12, output_tokens=8, cost_usd=None)
        restarted = UsageBudget(self.root / "usage.json", {"requests": 2, "input_tokens": 30})
        self.assertEqual(1, restarted.snapshot()["usage"]["requests"])
        with self.assertRaisesRegex(RuntimeStop, "Budget reached for requests"):
            restarted.record(requests=2)
        self.assertEqual(1, restarted.snapshot()["usage"]["requests"])
        self.assertIsNone(restarted.snapshot()["usage"]["cost_usd"])

    def test_supervisor_runtime_budget_survives_process_restart(self):
        with patch.dict(os.environ, {"LR_BUDGET_RUNTIME_SECONDS": "1"}):
            first = supervise_process(self.root, [sys.executable, "-c", "import time; time.sleep(.15)"],
                                      stage="one", heartbeat_seconds=0.1)
            self.assertEqual("succeeded", first["status"])
            second = supervise_process(self.root, [sys.executable, "-c", "import time; time.sleep(2)"],
                                       stage="two", heartbeat_seconds=0.1)
            self.assertEqual("timed_out", second["status"])
            self.assertGreaterEqual(UsageBudget(self.root / ".reliability/usage.json").snapshot()["usage"]["runtime_seconds"], 1)
            with self.assertRaisesRegex(RuntimeStop, "Overall runtime budget exhausted"):
                supervise_process(self.root, [sys.executable, "-c", "pass"], stage="three")

    def test_recover_cli_verifies_restores_and_runs_review_under_one_lock(self):
        room = self.root / "realism_authoring/room"
        room.mkdir(parents=True)
        (self.root / "scene.json").write_text('{"fixture":true}', encoding="utf-8")
        textures = room / "textures"
        textures.mkdir()
        (textures / "albedo.png").write_bytes(b"fixture texture")
        recipe = room / "Room.py"
        recipe.write_text("original", encoding="utf-8")
        candidate = capture_candidate(self.root, [room], stage="materials", candidate_id="recovery-target")
        recipe.write_text("later change", encoding="utf-8")
        code = runtime_main([
            str(self.root), "recover", "--action", "author-review", "--candidate",
            candidate["candidate_id"], "--stage", "review", "--heartbeat-seconds", "0.1",
            "--", sys.executable, "-c", "pass",
        ])
        self.assertEqual(0, code)
        self.assertEqual("original", recipe.read_text(encoding="utf-8"))
        self.assertTrue((self.root / ".reliability/last_process.json").is_file())

    def test_recovery_progress_keeps_selected_candidate_not_latest_completed(self):
        room = self.root / "realism_authoring/room"
        room.mkdir(parents=True)
        (self.root / "scene.json").write_text('{"fixture":true}', encoding="utf-8")
        textures = room / "textures"
        textures.mkdir()
        (textures / "albedo.png").write_bytes(b"fixture texture")
        recipe = room / "Room.py"
        recipe.write_text("selected", encoding="utf-8")
        selected = capture_candidate(self.root, [room], stage="materials", candidate_id="selected")
        recipe.write_text("unrelated", encoding="utf-8")
        capture_candidate(self.root, [room], stage="preview", candidate_id="unrelated-latest")
        code = runtime_main([
            str(self.root), "recover", "--action", "author-review", "--candidate",
            selected["candidate_id"], "--stage", "recovery-quality-control", "--heartbeat-seconds", "0.1",
            "--", sys.executable, "-c", "pass",
        ])
        self.assertEqual(0, code)
        progress = json.loads((self.root / ".reliability/progress.json").read_text(encoding="utf-8"))
        self.assertEqual("selected", progress["candidate_id"])

    def test_candidate_replacement_after_planning_blocks_worker_launch(self):
        room = self.root / "realism_authoring/room"
        room.mkdir(parents=True)
        (self.root / "scene.json").write_text('{"fixture":true}', encoding="utf-8")
        textures = room / "textures"
        textures.mkdir()
        (textures / "albedo.png").write_bytes(b"fixture texture")
        (room / "Room.py").write_text("SCENE = {}\n", encoding="utf-8")
        candidate = capture_candidate(self.root, [room], stage="materials", candidate_id="replace-race")
        safe = {"safe_to_run": True, "candidate": candidate["candidate_id"], "missing_evidence": []}
        replaced = {"safe_to_run": False, "candidate": candidate["candidate_id"],
                    "missing_evidence": ["candidate manifest changed during planning"]}
        with patch("runtime.recovery_plan", side_effect=[safe, replaced]), \
             patch("runtime.supervise_process") as worker:
            code = runtime_main([
                str(self.root), "recover", "--action", "author-review", "--candidate", "replace-race",
                "--stage", "review", "--", sys.executable, "-c", "raise SystemExit(99)",
            ])
        self.assertEqual(2, code)
        worker.assert_not_called()

    def test_same_id_replacement_blocks_worker_even_when_both_plans_are_safe(self):
        plan = {"safe_to_run": True, "candidate": "selected", "candidate_integrity_sha256": "a" * 64}
        changed = dict(plan, candidate_integrity_sha256="b" * 64)
        with patch("runtime.recovery_plan", side_effect=[plan, changed]), patch("runtime.restore_candidate"), patch("runtime.supervise_process") as worker:
            code = runtime_main([str(self.root), "recover", "--action", "author-review",
                                 "--candidate", "selected", "--stage", "review", "--", sys.executable, "-V"])
        self.assertEqual(2, code)
        worker.assert_not_called()

    def test_capture_cli_uses_same_exclusive_run_lock(self):
        room = self.root / "realism_authoring/room"
        room.mkdir(parents=True)
        (room / "Room.py").write_text("scene", encoding="utf-8")
        args = [str(self.root), "capture", "--stage", "materials", "--artifact",
                "realism_authoring/room", "--candidate", "locked-capture"]
        with RunLock(self.root, run_id="active-writer"):
            self.assertEqual(2, runtime_main(args))
            self.assertFalse((self.root / ".reliability/candidates/locked-capture/manifest.json").exists())
        self.assertEqual(0, runtime_main(args))
        self.assertTrue((self.root / ".reliability/candidates/locked-capture/manifest.json").is_file())

    def test_equivalent_operations_ignore_volatile_identifiers(self):
        detector = LoopDetector(self.root / "loops.json", repeated_limit=2)
        detector.observe({"selector": "sofa", "request_id": "a", "timestamp": "1"}, improvement=1)
        with self.assertRaisesRegex(RuntimeStop, "Repeated equivalent"):
            detector.observe({"selector": "sofa", "request_id": "b", "timestamp": "2"}, improvement=0)

    def test_meaningful_scene_improvement_resets_stall_counter(self):
        detector = LoopDetector(self.root / "loops.json", repeated_limit=5, stalled_limit=2)
        detector.observe({"recipe": "A"}, improvement=0)
        state = detector.observe({"recipe": "B"}, improvement=0.25)
        self.assertEqual(0, state["stalled"])
        detector.observe({"recipe": "C"}, improvement=0)
        with self.assertRaisesRegex(RuntimeStop, "No measurable improvement"):
            detector.observe({"recipe": "D"}, improvement=0)

    def test_repeated_selector_with_measurable_improvements_is_not_a_loop(self):
        detector = LoopDetector(self.root / "productive.json", repeated_limit=2, stalled_limit=2)
        detector.observe({"selector": "material-wood"}, improvement=0.1)
        state = detector.observe({"selector": "material-wood"}, improvement=0.2)
        self.assertEqual(1, state["counts"][detector.fingerprint({"selector": "material-wood"})])

    def test_stale_lock_file_is_recovered_but_second_writer_is_blocked(self):
        lock_path = self.root / ".reliability/run.lock"
        lock_path.parent.mkdir()
        lock_path.write_text(json.dumps({"pid": 999999, "run_id": "crashed"}), encoding="utf-8")
        first = RunLock(self.root, run_id="owner-one")
        first.acquire()
        try:
            with self.assertRaisesRegex(RuntimeStop, "active writer"):
                RunLock(self.root, run_id="owner-two").acquire()
        finally:
            first.release()
        with RunLock(self.root, run_id="after-release"):
            pass

    def test_progress_heartbeat_does_not_fake_meaningful_progress(self):
        progress = ProgressState(self.root, run_id="run-1")
        initial = progress.update(status="running", stage="materials", meaningful=True)
        heartbeat = progress.update(status="running", stage="materials", meaningful=False)
        self.assertEqual(initial["last_meaningful_progress_at"], heartbeat["last_meaningful_progress_at"])
        self.assertEqual("materials", heartbeat["last_successful_operation"]["stage"])

    def test_supervisor_records_success_crash_timeout_and_cancellation(self):
        success = supervise_process(self.root, [sys.executable, "-c", "pass"], stage="unit", heartbeat_seconds=0.1)
        self.assertEqual("succeeded", success["status"])
        crash = supervise_process(self.root, [sys.executable, "-c", "raise SystemExit(7)"], stage="unit", heartbeat_seconds=0.1)
        self.assertEqual("failed", crash["status"])
        timeout = supervise_process(self.root, [sys.executable, "-c", "import time; time.sleep(2)"],
                                    stage="unit", timeout_seconds=0.2, heartbeat_seconds=0.1)
        self.assertEqual("timed_out", timeout["status"])
        cancel = self.root / "cancel.flag"
        cancel.touch()
        cancelled = supervise_process(self.root, [sys.executable, "-c", "import time; time.sleep(2)"],
                                      stage="unit", cancel_file=cancel, heartbeat_seconds=0.1)
        self.assertEqual("cancelled", cancelled["status"])
        self.assertTrue((self.root / ".reliability/last_process.json").is_file())

    def test_supervisor_redacts_sensitive_command_arguments(self):
        result = supervise_process(
            self.root,
            [sys.executable, "-c", "pass", "--api-key", "sensitive-value", "--token=other-secret"],
            stage="unit", heartbeat_seconds=0.1,
        )
        saved = json.loads((self.root / ".reliability/last_process.json").read_text(encoding="utf-8"))
        self.assertEqual("succeeded", result["status"])
        self.assertNotIn("sensitive-value", json.dumps(saved))
        self.assertNotIn("other-secret", json.dumps(saved))


if __name__ == "__main__":
    unittest.main()
