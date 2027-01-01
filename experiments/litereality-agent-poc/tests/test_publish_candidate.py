from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import publish_candidate  # noqa: E402
from reliability import (_scene_artifact_fingerprint, capture_candidate, promote,
                         record_review, record_validation, restore_candidate)


class AcceptedCandidatePublicationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="room-twin-publish-")
        self.scene = Path(self.temp.name) / "scan"
        self.scene.mkdir()
        (self.scene / "scene.json").write_text('{"fixture":true}', encoding="utf-8")
        room = self.scene / "realism_authoring/room"
        (room / "textures").mkdir(parents=True)
        (room / "Room.py").write_text("SCENE = {}\n", encoding="utf-8")
        (room / "textures/albedo.png").write_bytes(b"mock texture")
        self.candidate = capture_candidate(self.scene, [room], stage="quality-control",
                                           candidate_id="accepted-input")
        fingerprint = _scene_artifact_fingerprint(self.candidate)
        acceptance_path = self.scene / "realism_authoring/room_preview/author_acceptance.json"
        acceptance_path.parent.mkdir(parents=True)
        acceptance = {"accepted": True, "review_pass": True, "validation_pass": True,
                      "candidate_id": "accepted-input", "scene_fingerprint": fingerprint,
                      "reviewed_scene_fingerprint": "reviewed-scene"}
        payload = json.dumps(acceptance).encode()
        acceptance_path.write_bytes(payload)
        record_review(self.scene, "accepted-input", status="passed", result={
            "pass": True, "accepted": True, "reviewed_scene_fingerprint": "reviewed-scene",
            "acceptance_sha256": hashlib.sha256(payload).hexdigest()})
        record_validation(self.scene, "accepted-input", status="passed", result={"passed": True})
        promote(self.scene, "accepted-input", kind="accepted")
        restore_candidate(self.scene, "accepted-input", dry_run=False)

    def tearDown(self):
        self.temp.cleanup()

    def test_publication_invokes_only_pinned_publish_stage_and_records_lineage(self):
        calls = []
        completed = types.SimpleNamespace(returncode=0)
        def fake_publish(command, **kwargs):
            calls.append((command, kwargs))
            preview = self.scene / "realism_authoring/room_preview"
            preview.mkdir(parents=True, exist_ok=True)
            (preview / "Room.glb").write_bytes(b"mock exported glb")
            (preview / "acceptance.json").write_text('{"accepted":true}', encoding="utf-8")
            return completed
        with patch.object(publish_candidate.subprocess, "run", side_effect=fake_publish):
            result = publish_candidate.run(self.scene, "accepted-input")
            repeated = publish_candidate.run(self.scene, "accepted-input")
        self.assertEqual("accepted-input", result["candidate_id"])
        self.assertEqual(result, repeated)
        self.assertEqual(1, len(calls), "repeated publication must reuse verified lineage")
        self.assertEqual("publish", result["stage"])
        command = calls[0][0]
        self.assertEqual(command[command.index("--from") + 1], "publish")
        self.assertEqual(command[command.index("--through") + 1], "publish")
        self.assertNotIn("author", command)
        self.assertEqual("published-candidate", __import__("json").loads(
            (self.scene / ".reliability/candidates" / result["published_candidate_id"] / "manifest.json").read_text())["stage"])

        extra = self.scene / "realism_authoring/room/Objects/Procedural/Desk/textures/override.png"
        extra.parent.mkdir(parents=True)
        extra.write_bytes(b"unreviewed")
        self.assertIsNone(publish_candidate.current_publication(self.scene, "accepted-input"))
        with patch.object(publish_candidate.subprocess, "run") as worker:
            with self.assertRaisesRegex(publish_candidate.RecoveryError, "inventory changed"):
                publish_candidate.run(self.scene, "accepted-input")
            worker.assert_not_called()
        extra.unlink()
        path = self.scene / ".reliability/publication.json"
        incomplete = result.copy()
        del incomplete["final_acceptance"]
        path.write_text(json.dumps(incomplete))
        self.assertIsNone(publish_candidate.current_publication(self.scene, "accepted-input"))
        glb = self.scene / "realism_authoring/room_preview/Room.glb"
        glb.write_bytes(b"partial")
        path.write_text(json.dumps(dict(result, output_glb_sha256=hashlib.sha256(glb.read_bytes()).hexdigest())))
        self.assertIsNone(publish_candidate.current_publication(self.scene, "accepted-input"))

    def test_changed_scene_after_review_is_refused_by_publication_script(self):
        room = self.scene / "realism_authoring/room/Room.py"
        room.write_text("unreviewed mutation\n", encoding="utf-8")
        calls = []
        with patch.object(publish_candidate.subprocess, "run", side_effect=lambda command, **kwargs: calls.append(command) or types.SimpleNamespace(returncode=0)):
            with self.assertRaisesRegex(Exception, "Working artifact changed"):
                publish_candidate.run(self.scene, "accepted-input")
        self.assertEqual("unreviewed mutation\n", room.read_text(encoding="utf-8"))
        self.assertEqual([], calls)

    def test_interrupted_metadata_write_cannot_authorize_publication_and_retry_succeeds(self):
        calls = []
        def fake_publish(command, **kwargs):
            calls.append(command)
            preview = self.scene / "realism_authoring/room_preview"
            preview.mkdir(parents=True, exist_ok=True)
            (preview / "Room.glb").write_bytes(b"mock exported glb")
            (preview / "acceptance.json").write_text('{"accepted":true}', encoding="utf-8")
            return types.SimpleNamespace(returncode=0)
        accepted = (self.scene / ".reliability/accepted.json").read_bytes()
        with patch.object(publish_candidate.subprocess, "run", side_effect=fake_publish):
            with patch.object(publish_candidate, "_atomic_json", side_effect=OSError("interrupted metadata write")):
                with self.assertRaisesRegex(OSError, "interrupted metadata"):
                    publish_candidate.run(self.scene, "accepted-input")
            self.assertIsNone(publish_candidate.current_publication(self.scene, "accepted-input"))
            self.assertEqual(accepted, (self.scene / ".reliability/accepted.json").read_bytes())
            result = publish_candidate.run(self.scene, "accepted-input")
            self.assertEqual(result, publish_candidate.run(self.scene, "accepted-input"))
        self.assertEqual(2, len(calls))
        self.assertEqual("published", result["status"])

    def test_partial_export_and_metadata_are_not_current_publication(self):
        publication = self.scene / ".reliability/publication.json"
        publication.write_text('{"status":"published",', encoding="utf-8")
        preview = self.scene / "realism_authoring/room_preview"
        (preview / "Room.glb").write_bytes(b"partial export")
        self.assertIsNone(publish_candidate.current_publication(self.scene, "accepted-input"))
        accepted = (self.scene / ".reliability/accepted.json").read_bytes()
        with patch.object(publish_candidate.subprocess, "run", return_value=types.SimpleNamespace(returncode=1)):
            result = publish_candidate.run(self.scene, "accepted-input")
        self.assertFalse(result["published"])
        self.assertIsNone(publish_candidate.current_publication(self.scene, "accepted-input"))
        self.assertEqual(accepted, (self.scene / ".reliability/accepted.json").read_bytes())

    def test_fresh_process_interrupted_during_metadata_is_recoverable(self):
        script = r'''
import os, sys, types
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
import publish_candidate
scene = Path(sys.argv[2])
def export(*args, **kwargs):
    preview = scene / "realism_authoring/room_preview"
    (preview / "Room.glb").write_bytes(b"mock exported glb")
    (preview / "acceptance.json").write_text('{"accepted":true}', encoding="utf-8")
    return types.SimpleNamespace(returncode=0)
def interrupt(path, record):
    path.with_suffix('.json.tmp').write_text('{"status":', encoding="utf-8")
    os._exit(86)
with patch.object(publish_candidate.subprocess, "run", side_effect=export), \
     patch.object(publish_candidate, "_atomic_json", side_effect=interrupt):
    publish_candidate.run(scene, "accepted-input")
'''
        accepted = (self.scene / ".reliability/accepted.json").read_bytes()
        result = subprocess.run([sys.executable, "-c", script, str(Path(publish_candidate.__file__).parent),
                                 str(self.scene)], check=False)
        self.assertEqual(86, result.returncode)
        self.assertIsNone(publish_candidate.current_publication(self.scene, "accepted-input"))
        self.assertEqual(accepted, (self.scene / ".reliability/accepted.json").read_bytes())
        def export(*args, **kwargs):
            preview = self.scene / "realism_authoring/room_preview"
            (preview / "Room.glb").write_bytes(b"mock exported glb")
            (preview / "acceptance.json").write_text('{"accepted":true}', encoding="utf-8")
            return types.SimpleNamespace(returncode=0)
        with patch.object(publish_candidate.subprocess, "run", side_effect=export):
            retried = publish_candidate.run(self.scene, "accepted-input")
        self.assertEqual("published", retried["status"])


if __name__ == "__main__":
    unittest.main()
