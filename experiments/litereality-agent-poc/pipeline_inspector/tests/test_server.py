from __future__ import annotations

import json
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from pipeline_inspector.runs import RunCatalog
from pipeline_inspector.server import handler_for


class InspectorServerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.run = self.root / "one/output/Scan"
        state = self.run / ".litereality/pipeline.json"
        state.parent.mkdir(parents=True)
        state.write_text(json.dumps({"scan": "Scan", "stages": {"ingest": {"status": "running"}}}), encoding="utf-8")
        artifact = self.run / "objects/Chair0/prompt.txt"
        artifact.parent.mkdir(parents=True)
        artifact.write_text("private prompt contents", encoding="utf-8")
        self.catalog = RunCatalog(self.root)
        entries = self.catalog.refresh()
        self.run_id = entries[0]["id"]
        self.inspector = self.catalog.inspector(self.run_id)[0]
        self.snapshot = self.inspector.snapshot()
        self.artifact = self.snapshot["objects"][0]["prompts"][0]
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler_for(self.catalog))
        self.server_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.server_thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join(5)
        self.temp.cleanup()

    def test_actual_success_and_failure_http_statuses_are_logged_without_paths(self):
        state = self.run / ".litereality/pipeline.json"
        with self.assertLogs("pipeline_inspector", level="INFO") as captured:
            with urlopen(self.base + "/api/runs") as response:
                self.assertEqual(response.status, 200)
            try:
                urlopen(f"{self.base}/artifact/unknown?run={self.run_id}")
            except HTTPError as response:
                self.assertEqual(response.code, 404)
                response.close()
            else:
                self.fail("unknown artifact should return 404")
        output = " ".join(captured.output)
        self.assertIn("HTTP response 200", output)
        self.assertIn("HTTP response 404", output)
        self.assertNotIn("HTTP response unknown", output)
        self.assertNotIn(str(self.root), output)
        self.assertNotIn(str(state), output)

    def test_http_artifact_download_succeeds_while_snapshot_is_rebuilding(self):
        started, resume = threading.Event(), threading.Event()
        original_walk = self.inspector._walk

        def delayed_walk():
            result = original_walk()
            started.set()
            if not resume.wait(5):
                raise TimeoutError("test did not release snapshot")
            return result

        self.inspector._walk = delayed_walk
        failures = []

        def request_snapshot():
            try:
                with urlopen(f"{self.base}/api/state?run={self.run_id}") as response:
                    self.assertEqual(response.status, 200)
            except Exception as exc:  # surfaced in the main test thread
                failures.append(exc)

        worker = threading.Thread(target=request_snapshot)
        worker.start()
        self.assertTrue(started.wait(5))
        with urlopen(f"{self.base}/artifact/{self.artifact['id']}?run={self.run_id}") as response:
            self.assertEqual(response.status, 200)
            self.assertEqual(response.read(), b"private prompt contents")
        resume.set()
        worker.join(10)
        self.assertFalse(worker.is_alive())
        self.assertEqual(failures, [])


if __name__ == "__main__":
    unittest.main()
