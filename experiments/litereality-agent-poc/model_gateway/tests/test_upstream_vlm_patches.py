"""Patched upstream VLM paths against a fake gateway (issue #29). No network, no cost.

Needs a LiteReality-Agent checkout pinned at 28ffe1fd and the light upstream deps
(requirements-upstream-test.txt):
    set LR_UPSTREAM_CHECKOUT=C:\\path\\to\\LiteReality-Agent
    .venv-upstream\\Scripts\\python.exe -m pytest tests -q
Without LR_UPSTREAM_CHECKOUT these tests are skipped with that reason (they never pass silently).
The checkout is cloned to a temp dir and patched there; the original stays untouched.
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

GATEWAY_DIR = Path(__file__).resolve().parents[1]
CHECKOUT = os.environ.get("LR_UPSTREAM_CHECKOUT")
pytestmark = pytest.mark.skipif(not CHECKOUT, reason="LR_UPSTREAM_CHECKOUT not set (pinned upstream checkout)")


class FakeGateway:
    """OpenAI-compatible /v1/chat/completions on localhost; replies from a queue."""

    def __init__(self):
        self.requests: list[dict] = []
        self.queue: list[tuple[int, dict]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                outer.requests.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
                status, payload = outer.queue.pop(0) if outer.queue else (500, {"error": {"message": "queue empty"}})
                raw = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def log_message(self, *a):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def reply(self, text: str, cost=0):
        self.queue.append((200, {"model": "x", "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
                                 "usage": {"prompt_tokens": 100, "completion_tokens": 10, "cost": cost}}))

    def fail(self, status=429, msg="rate-limited upstream"):
        self.queue.append((status, {"error": {"message": msg}}))


@pytest.fixture(scope="module")
def patched(tmp_path_factory):
    dst = tmp_path_factory.mktemp("upstream") / "checkout"
    git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")}
    subprocess.run(["git", "clone", "-q", CHECKOUT, str(dst)], check=True, env=git_env)
    subprocess.run(["git", "-C", str(dst), "checkout", "-q", "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"], check=True, env=git_env)
    # Other integration fixtures may have imported a different checkout into this pytest process.
    # Ensure this module exercises the isolated clone it just patched.
    for name in tuple(sys.modules):
        if name == "litereality_agent" or name.startswith("litereality_agent."):
            del sys.modules[name]
    sys.path.insert(0, str(GATEWAY_DIR))
    import install_vlm_patches
    install_vlm_patches.install(dst, GATEWAY_DIR)
    vision_source = (dst / "src" / "litereality_agent" / "agent" / "tools" / "_vlm.py").read_text(
        encoding="utf-8"
    )
    compile(vision_source, "_vlm.py", "exec")
    assert r"\n\nReply with only JSON." in vision_source
    sys.path.insert(0, str(dst / "src"))
    return dst


@pytest.fixture()
def gw(monkeypatch, tmp_path):
    g = FakeGateway()
    monkeypatch.setenv("LITELLM_BASE_URL", g.url)
    monkeypatch.setenv("LITELLM_VIRTUAL_KEY", "sk-virtual-test-0123456789abcdef")
    monkeypatch.setenv("LR_REQUEST_RECORDS", str(tmp_path / "records.jsonl"))
    monkeypatch.setenv("LR_RUN_ID", "run_patch_test")
    yield g
    g.server.shutdown()


def _png(path: Path) -> Path:
    from PIL import Image
    Image.new("RGB", (32, 24), (120, 80, 40)).save(path)
    return path


def _records(tmp_path) -> list[dict]:
    p = tmp_path / "records.jsonl"
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


# ---------------------------------------------------------------- classify
def test_classify_defaults_to_gateway_and_keeps_upstream_parsing(patched, gw, tmp_path, monkeypatch):
    # The test loads the upstream settings module, which otherwise reads the developer's PoC .env.
    for role in ("AGENT", "AUTHOR", "MATERIALS", "QUALITY", "REFINE", "PROCEDURAL"):
        monkeypatch.setenv(f"LR_{role}_PROVIDER", "claude")
    cls = importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct.classify.classification")
    cc = importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct.classify.classify_complexity")
    assert cls.provider() == "gateway"
    ref = _png(tmp_path / "Table0.png")
    gw.reply('Sure: {"route": "procedural", "complexity": "low", "reason": "box"}')  # prose around JSON
    data = cls.classify_image(ref, cc.PROMPT_TEMPLATE.format(category="table", dims="1.40 x 0.75 x 0.70"), cc.ROUTE_SCHEMA)
    # upstream behaviour: JSON extracted from prose, missing required keys filled with None
    assert data["route"] == "procedural" and data["is_organic"] is None and data["primitive_buildable"] is None
    req = gw.requests[0]
    assert req["path"] == "/v1/chat/completions" and req["body"]["model"] == "vision"
    content = req["body"]["messages"][-1]["content"]
    assert content[0]["text"].startswith("First Read (view) this image, then answer.")
    assert "Reply with ONLY a JSON object containing exactly these keys: route, complexity" in content[0]["text"]
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    (r,) = _records(tmp_path)
    assert r["role"] == "classify" and r["status"] == "ok" and r["run_id"] == "run_patch_test"


def test_classify_does_not_multiply_client_retries(patched, gw, tmp_path, monkeypatch):
    cls = importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct.classify.classification")
    ref = _png(tmp_path / "Chair0.png")
    gw.fail(429); gw.reply('{"route": "procedural"}')
    data = cls.classify_image(ref, "prompt", {"properties": {"route": {}}, "required": ["route"]})
    assert data["route"] == "procedural"
    assert len(gw.requests) == 2  # one bounded client retry; classifier does not add another layer
    assert [r["status"] for r in _records(tmp_path)] == ["error", "ok"]
    assert [r["attempt"] for r in _records(tmp_path)] == [1, 2]


def test_classify_retry_exhaustion_is_bounded_to_client_policy(patched, gw, tmp_path):
    cls = importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct.classify.classification")
    ref = _png(tmp_path / "Chair0.png")
    for _ in range(3):
        gw.fail(429)
    with pytest.raises(Exception):
        cls.classify_image(ref, "prompt", {"properties": {"route": {}}, "required": ["route"]})
    assert len(gw.requests) == 3
    assert [r["attempt"] for r in _records(tmp_path)] == [1, 2, 3]


def test_classify_old_providers_still_selectable(patched, monkeypatch):
    cls = importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct.classify.classification")
    monkeypatch.setenv("LR_CLASSIFY_PROVIDER", "claude")
    assert cls.provider() == "claude"
    monkeypatch.setenv("LR_CLASSIFY_PROVIDER", "bogus")
    with pytest.raises(ValueError):
        cls.provider()


# ------------------------------------------------------------- chair judge
def test_chair_judge_sends_prompt_and_montages_and_parses_groups(patched, gw, tmp_path):
    cj = importlib.import_module("litereality_agent.pipeline.scene_init.ingest.references.chair_type_judge")
    assert cj.available() is True
    chairs = [("Chair0", [_png(tmp_path / "c0_ranking_0.png")]), ("Chair1", [_png(tmp_path / "c1_ranking_0.png")])]
    gw.reply('```json\n{"types": [{"type_id": "T0", "signature": {"frame_material": "wood"}, '
             '"members": ["Chair0"], "confidence": "high", "notes": "x"}]}\n```')
    groups = cj.judge_types(chairs, tmp_path / "montages")
    # upstream behaviour: a chair the judge forgot becomes its own low-confidence group
    assert [g["members"] for g in groups] == [["Chair0"], ["Chair1"]]
    assert groups[1]["confidence"] == "low"
    content = gw.requests[0]["body"]["messages"][-1]["content"]
    assert gw.requests[0]["body"]["model"] == "vision-multi"
    assert content[0]["text"].startswith("You are grading a 3D-reconstruction pipeline.")
    text_parts = [c["text"] for c in content if c["type"] == "text"]
    assert text_parts[1:3] == ["Montage Chair0.jpg:", "Montage Chair1.jpg:"]
    assert sum(c["type"] == "image_url" for c in content) == 2


def test_chair_judge_failure_raises_so_caller_falls_back(patched, gw, tmp_path):
    cj = importlib.import_module("litereality_agent.pipeline.scene_init.ingest.references.chair_type_judge")
    gw.fail(500, "provider down")
    with pytest.raises(Exception):
        cj.judge_types([("Chair0", [_png(tmp_path / "c0_ranking_0.png")])], tmp_path / "m")


def test_chair_judge_unavailable_without_key(patched, monkeypatch, tmp_path):
    cj = importlib.import_module("litereality_agent.pipeline.scene_init.ingest.references.chair_type_judge")
    import vlm_client
    monkeypatch.delenv("LITELLM_VIRTUAL_KEY", raising=False)
    monkeypatch.setattr(vlm_client, "HERE", tmp_path)
    assert cj.available() is False


# ------------------------------------------------------------ completeness
def _completeness(patched: Path, ref: Path, renders: list[Path], env: dict) -> subprocess.CompletedProcess:
    script = (patched / "src" / "litereality_agent" / "models" / "object_generation" / "articulated-glb-agent"
              / ".claude" / "skills" / "image-to-articulated-glb" / "scripts" / "completeness_check.py")
    cmd = [sys.executable, str(script), "--ref", str(ref), "--json"]
    for r in renders:
        cmd += ["--render", str(r)]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120, env={**os.environ, **env})


def test_completeness_script_uses_gateway_and_keeps_report_shape(patched, gw, tmp_path):
    ref, r1, r2 = (_png(tmp_path / n) for n in ("ref.png", "preview_front.png", "preview_open.png"))
    gw.reply('{"pass": false, "missing": ["coat hooks"], "notes": "hooks absent"}')
    proc = _completeness(patched, ref, [r1, r2], {})
    assert proc.returncode == 1, proc.stderr  # upstream: exit 1 = missing features
    report = json.loads(proc.stdout)
    assert report == {"pass": False, "missing": ["coat hooks"], "notes": "hooks absent"}
    content = gw.requests[0]["body"]["messages"][-1]["content"]
    assert gw.requests[0]["body"]["model"] == "vision-multi"
    text_parts = [c["text"] for c in content if c["type"] == "text"]
    assert text_parts[:3] == ["IMAGE 1 (REFERENCE):", "IMAGE 2 (preview_front.png):",
                              "IMAGE 3 (preview_open.png):"]
    assert text_parts[-1].startswith("IMAGE 1 is the REFERENCE of a single object.")
    assert sum(c["type"] == "image_url" for c in content) == 3


def test_completeness_fails_clearly_on_gateway_error(patched, gw, tmp_path):
    ref, r1 = _png(tmp_path / "ref.png"), _png(tmp_path / "preview_front.png")
    gw.fail(503, "unavailable")
    proc = _completeness(patched, ref, [r1], {})
    assert proc.returncode != 0
    assert "completeness visual analysis failed: VLMError" in proc.stderr
