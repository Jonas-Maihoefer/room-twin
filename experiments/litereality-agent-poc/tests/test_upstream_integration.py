"""Behavioral checks against the pinned checkout after applying the real installer.

Set LITEREALITY_UPSTREAM_CHECKOUT to a fresh checkout at install_upstream.PIN to run
these focused integration checks. They use mocked HTTP and small settings shims so
the tests stay offline and do not load unrelated GPU, Modal, or image model stacks.
"""

from __future__ import annotations

import importlib
import json
import os
import struct
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from install_upstream import PIN, install


class _Settings:
    def __init__(self, **values):
        self.__dict__.update(values)
        self.repo_root = Path.cwd()
        self.final_root = None

    def modal_configured(self):
        return bool(getattr(self, "modal_token_id", None) and getattr(self, "modal_token_secret", None))

    def modal_credentials(self):
        return {"token_id": getattr(self, "modal_token_id", None), "token_secret": getattr(self, "modal_token_secret", None)}

    def as_environment(self):
        return {}

    def resolved_output_root(self):
        return Path.cwd() / "upstream-test-output"

    def resolved_scans_dir(self):
        return Path.cwd() / "upstream-test-scans"


@pytest.fixture(scope="module")
def upstream():
    checkout_value = os.environ.get("LITEREALITY_UPSTREAM_CHECKOUT")
    if not checkout_value:
        pytest.skip("Set LITEREALITY_UPSTREAM_CHECKOUT to a fresh checkout of the pinned upstream commit.")
    checkout = Path(checkout_value).resolve()
    head = __import__("subprocess").run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()
    if head != PIN:
        pytest.fail(f"Expected pinned upstream {PIN}, found {head}.")
    install(checkout)

    for name in list(sys.modules):
        if name == "litereality_agent" or name.startswith("litereality_agent."):
            del sys.modules[name]
    sys.path.insert(0, str(checkout / "src"))

    settings_module = types.ModuleType("litereality_agent.settings")
    settings_module.LiteRealitySettings = _Settings
    settings_module.load_settings = lambda **_kwargs: _Settings()
    sys.modules["litereality_agent.settings"] = settings_module
    stages_module = types.ModuleType("litereality_agent.pipeline.stages")
    stages_module.STAGES = ()
    sys.modules["litereality_agent.pipeline.stages"] = stages_module

    from litereality_agent.models import registry
    from litereality_agent.models.trellis import remote_service
    from litereality_agent.pipeline.scene_init.reconstruct import flow, service

    remote_service.ENV_CONFIG = {}
    return SimpleNamespace(
        checkout=checkout,
        registry=registry,
        remote=remote_service,
        flow=flow,
        service=service,
        stage=importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct"),
    )


def _valid_glb() -> bytes:
    chunk = b"{}  "
    return struct.pack("<4sII", b"glTF", 2, 20 + len(chunk)) + struct.pack("<II", len(chunk), 0x4E4F534A) + chunk


def _mock_api(monkeypatch, remote_module, *, failed=False):
    calls = []

    class Response:
        def __init__(self, status, content, content_type="application/json"):
            self.status_code = status
            self.content = content
            self.headers = {"Content-Type": content_type}

        def json(self):
            return json.loads(self.content)

        def iter_content(self, chunk_size):
            yield self.content

        def close(self):
            pass

    def request(_session, method, url, **kwargs):
        calls.append((method, url, kwargs))
        if method == "POST":
            return Response(202, b'{"id":"job-1","status":"queued"}')
        if url.endswith("result.glb"):
            return Response(200, _valid_glb(), "model/gltf-binary")
        status = "failed" if failed else "done"
        return Response(200, json.dumps({"status": status, "error": "upstream failure"}).encode())

    monkeypatch.setattr(remote_module.requests.Session, "request", request)
    return calls


def test_real_registry_is_exclusive_even_with_modal_and_local_configuration(monkeypatch, upstream):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    settings = _Settings(
        modal_token_id="configured-modal-id",
        modal_token_secret="configured-modal-secret",
        trellis_python=Path(sys.executable),
    )
    service = upstream.registry.gen3d_from_settings(settings)
    assert isinstance(service, upstream.remote.RemoteTrellisService)
    assert service.name == "trellis-remote"


def test_real_reconstruction_service_rejects_alternative_injected_provider(upstream):
    with pytest.raises(TypeError, match="Only the university"):
        upstream.service.set_service(object())


def test_real_reconstruction_flow_uses_remote_even_with_local_interpreter_and_propagates_failure(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "fast")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    image = tmp_path / "reference.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nreference")
    monkeypatch.setattr(upstream.flow, "collect_references", lambda _scan: [("Chair0", image)])
    monkeypatch.setattr(upstream.flow.config, "set_scan", lambda _scan: None)
    recon_dir = tmp_path / "reconstructed_objs"
    monkeypatch.setattr(upstream.flow.config, "reconstruct_dir", lambda _scan: recon_dir)
    monkeypatch.setattr(upstream.flow, "_run", lambda *_a, **_kw: pytest.fail("local launcher was invoked"))
    upstream.service._SERVICE = None
    calls = _mock_api(monkeypatch, upstream.remote)
    result = upstream.flow.run_for_scan("scan-a", python=sys.executable)
    assert result["backend"] == "trellis-remote"
    assert result["python"] is None
    assert len([call for call in calls if call[0] == "POST"]) == 1
    assert calls[0][2]["data"]["pipeline_type"] == "512"

    upstream.service._SERVICE = None
    monkeypatch.setattr(upstream.flow.config, "reconstruct_dir", lambda _scan: tmp_path / "failed-reconstruct")
    _mock_api(monkeypatch, upstream.remote, failed=True)
    with pytest.raises(upstream.remote.TrellisError, match="job failed"):
        upstream.flow.run_for_scan("scan-a", python=sys.executable)


def test_real_chair_repair_uses_remote_mode_seed_reference_and_validates_options(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "fast")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    monkeypatch.setattr(upstream.service, "_SERVICE", None)
    fake_refs = tmp_path / "refs"
    fake_refs.mkdir()
    first = fake_refs / "reference-one.png"
    second = fake_refs / "reference-two.png"
    first.write_bytes(b"\x89PNG\r\n\x1a\none")
    second.write_bytes(b"\x89PNG\r\n\x1a\ntwo")
    out = tmp_path / "Chair0.glb"

    references = types.ModuleType("litereality_agent.pipeline.scene_init.ingest.references")
    references.chair_clusters = SimpleNamespace()
    monkeypatch.setitem(sys.modules, references.__name__, references)
    checks = types.ModuleType("litereality_agent.pipeline.scene_init.reconstruct.mesh_qc.checks")
    monkeypatch.setitem(sys.modules, checks.__name__, checks)
    chair = importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct.mesh_qc.chair_repair")

    calls = _mock_api(monkeypatch, upstream.remote)
    assert chair._trellis_one("scan-a", first, out, python=sys.executable, seed=7, decimation=50000) == 0
    assert chair._trellis_one("scan-a", second, out, python=None, seed=8, decimation=50000) == 0
    posts = [call for call in calls if call[0] == "POST"]
    assert len(posts) == 2
    assert [call[2]["data"]["seed"] for call in posts] == ["7", "8"]
    assert all(call[2]["data"]["pipeline_type"] == "512" for call in posts)
    assert [call[2]["files"]["image"][1] for call in posts] == [first.read_bytes(), second.read_bytes()]

    with pytest.raises(upstream.remote.TrellisError, match="export settings"):
        chair._trellis_one("scan-a", first, out, python=None, seed=8, decimation=123)
    assert len([call for call in calls if call[0] == "POST"]) == 2


def test_real_standalone_generate_3d_uses_university_registry(monkeypatch, tmp_path, upstream):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    image = tmp_path / "object.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nobject")
    calls = _mock_api(monkeypatch, upstream.remote)
    cli = importlib.import_module("litereality_agent.cli")
    rc = cli._generate_3d(SimpleNamespace(image=str(image), out=str(tmp_path / "object.glb"), seed=99, simplify=0.95))
    assert rc == 0
    post = next(call for call in calls if call[0] == "POST")
    assert post[2]["data"]["seed"] == "99"
    assert post[2]["data"]["pipeline_type"] == "1024_cascade"


def test_real_pipeline_runner_invalidates_fast_mode_and_preserves_downstream_invalidation(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {"TRELLIS_MODE": "normal"})
    image = tmp_path / "reference.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nreference")
    monkeypatch.setattr(upstream.flow, "collect_references", lambda _scan: [("Chair0", image)])

    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.result import StageResult, StageStatus
    from litereality_agent.pipeline.runner import PipelineRunner
    from litereality_agent.pipeline.stage import Stage

    scene = tmp_path / "scene"
    context = RunContext(
        scan="scan-a", capture_dir=tmp_path, scene_dir=scene, output_root=tmp_path,
        repo_root=tmp_path, settings=_Settings(),
    )
    root = context.object_root / "reconstructed_objs"
    root.mkdir(parents=True)
    output = root / "Chair0.glb"
    output.write_bytes(_valid_glb())
    fast = upstream.remote.RemoteTrellisService()
    fast.mode = "fast"
    fast.pipeline_type = "512"
    metadata = fast._base_metadata("Chair0", upstream.remote._sha256(image.read_bytes()), 42)
    metadata.update(status="done", job_id="fast-job", glb_sha256=upstream.remote._sha256(output.read_bytes()))
    upstream.remote._atomic_json(root / "Chair0.trellis.json", metadata)
    assert upstream.stage.complete(context) is False

    scene.mkdir(parents=True, exist_ok=True)
    state = {
        "version": 1,
        "scan": "scan-a",
        "stages": {
            "reconstruct": {"stage": "reconstruct", "status": "completed", "input_options": {"trellis_mode": "fast"}},
            "author": {"stage": "author", "status": "completed", "input_options": {}},
        },
    }
    context.state_path.parent.mkdir(parents=True, exist_ok=True)
    context.state_path.write_text(json.dumps(state), encoding="utf-8")
    ran = []
    reconstruct = Stage(
        "reconstruct",
        lambda _context, _options: (ran.append(True) or StageResult("reconstruct", StageStatus.COMPLETED)),
        is_complete=upstream.stage.complete,
    )
    author = Stage("author", lambda _context, _options: StageResult("author", StageStatus.COMPLETED))
    result = PipelineRunner((reconstruct, author)).run_stage(context, "reconstruct")
    saved = json.loads(context.state_path.read_text(encoding="utf-8"))
    assert result.status == StageStatus.COMPLETED
    assert ran == [True]
    assert "author" not in saved["stages"]
    assert saved["stages"]["reconstruct"]["input_options"]["trellis_mode"] == "normal"


def test_installed_upstream_contains_no_reachable_legacy_launcher_fallback(upstream):
    source = (upstream.checkout / "src/litereality_agent/pipeline/scene_init/reconstruct/flow.py").read_text(encoding="utf-8")
    assert 'raise RuntimeError("The university TRELLIS API is required; local TRELLIS fallback is disabled.")' in source
    assert "if not reconstructor.using_service() and python is None" not in source
