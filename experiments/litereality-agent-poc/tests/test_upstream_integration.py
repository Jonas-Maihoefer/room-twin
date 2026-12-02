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
        return Path(os.environ.get("LITEREALITY_OUTPUT", Path.cwd() / "upstream-test-output"))

    def resolved_scans_dir(self):
        return Path(os.environ.get("LR_SCANS_DIR", Path.cwd() / "upstream-test-scans"))


class _ApiResponse:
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


def test_real_completion_uses_run_context_and_pinned_path_helpers_in_fresh_context(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    from litereality_agent.pipeline.context import RunContext

    output_root = tmp_path / "custom-output"
    context = RunContext(
        scan="scan-custom",
        capture_dir=tmp_path / "capture",
        scene_dir=output_root / "scan-custom",
        output_root=output_root,
        repo_root=upstream.checkout,
        settings=_Settings(),
    )
    helper = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    from unittest.mock import patch

    with patch.dict(os.environ, context.environment, clear=True):
        helper.set_scan(context.scan)
        refs_dir = helper.object_refs_root() / context.scan / "Chair0"
        refs_dir.mkdir(parents=True)
    reference = refs_dir / "reference_1024.png"
    reference.write_bytes(b"\x89PNG\r\n\x1a\nreference")
    recon_root = context.object_root / "reconstructed_objs"
    recon_root.mkdir(parents=True)
    output = recon_root / "Chair0.glb"
    output.write_bytes(_valid_glb())
    service = upstream.remote.RemoteTrellisService()
    metadata = service._base_metadata("Chair0", upstream.remote._sha256(reference.read_bytes()), 42)
    metadata.update(status="done", job_id="cached-job", glb_sha256=upstream.remote._sha256(output.read_bytes()))
    upstream.remote._atomic_json(recon_root / "Chair0.trellis.json", metadata)

    monkeypatch.setattr(helper, "_CURRENT_SCAN", None)
    monkeypatch.delenv("LITEREALITY_OUTPUT", raising=False)
    monkeypatch.delenv("LITEREALITY_FINAL", raising=False)
    assert upstream.stage.complete(context) is True
    assert helper.current_scan() == context.scan
    with patch.dict(os.environ, context.environment, clear=True):
        assert helper.reconstruct_dir(context.scan) == recon_root

    from litereality_agent.pipeline.result import StageResult, StageStatus
    from litereality_agent.pipeline.runner import PipelineRunner
    from litereality_agent.pipeline.stage import Stage

    executions = []
    reconstruct_stage = Stage(
        "reconstruct",
        lambda _context, _options: (executions.append(True) or StageResult("reconstruct", StageStatus.COMPLETED)),
        is_complete=upstream.stage.complete,
    )
    runner = PipelineRunner((reconstruct_stage,))
    first = runner.run_stage(context, "reconstruct")
    second = runner.run_stage(context, "reconstruct")
    assert first.status == StageStatus.COMPLETED
    assert second.status == StageStatus.REUSED
    assert executions == [True]


def test_real_completion_rejects_missing_or_corrupt_references_and_assets(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    from litereality_agent.pipeline.context import RunContext

    output_root = tmp_path / "output"
    context = RunContext("scan-a", tmp_path, output_root / "scan-a", output_root, tmp_path, _Settings())
    helper = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    from unittest.mock import patch

    with patch.dict(os.environ, context.environment, clear=True):
        helper.set_scan(context.scan)
        object_dir = helper.object_refs_root() / context.scan / "Chair0"
        object_dir.mkdir(parents=True)
    recon_root = context.object_root / "reconstructed_objs"
    recon_root.mkdir(parents=True)
    output = recon_root / "Chair0.glb"
    output.write_bytes(_valid_glb())
    assert upstream.stage.complete(context) is False  # required reference is absent

    reference = object_dir / "reference_1024.png"
    reference.write_bytes(b"\x89PNG\r\n\x1a\nreference")
    service = upstream.remote.RemoteTrellisService()
    metadata = service._base_metadata("Chair0", upstream.remote._sha256(reference.read_bytes()), 42)
    metadata.update(status="done", job_id="cached-job", glb_sha256=upstream.remote._sha256(output.read_bytes()))
    upstream.remote._atomic_json(recon_root / "Chair0.trellis.json", metadata)
    assert upstream.stage.complete(context) is True

    output.write_bytes(b"corrupt")
    assert upstream.stage.complete(context) is False


def test_real_completion_accepts_procedural_only_reconstruction(monkeypatch, tmp_path, upstream):
    from litereality_agent.pipeline.context import RunContext

    output_root = tmp_path / "output"
    context = RunContext("procedural-scan", tmp_path, output_root / "procedural-scan", output_root, tmp_path, _Settings())
    helper = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    reconstruction = context.object_root / "reconstructed_objs"
    (reconstruction / "Door0").mkdir(parents=True)
    (reconstruction / "Door0" / "Door0.glb").write_bytes(_valid_glb())
    # There is no TRELLIS reference workload, but the procedural opening GLB is a
    # successful reconstruction artifact and must remain reusable.
    assert upstream.stage.complete(context) is True


def test_chair_repair_restart_resumes_accepted_repair_without_duplicate_post(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    monkeypatch.setattr(upstream.service, "_SERVICE", None)
    monkeypatch.setenv("LITEREALITY_OUTPUT", str(tmp_path / "repair-output"))
    from litereality_agent.pipeline.scene_init import paths as config

    scan = "repair-scan"
    config.set_scan(scan)
    chair_root = config.chair_clusters_root() / scan
    (chair_root / "references").mkdir(parents=True, exist_ok=True)
    (chair_root / "references" / "ChairCluster0.png").write_bytes(b"\x89PNG\r\n\x1a\noriginal")
    (chair_root / "chair_clusters.json").write_text(json.dumps({"clusters": [{"cluster_id": "ChairCluster0"}]}))
    recon_root = config.reconstruct_dir(scan)
    recon_root.mkdir(parents=True)
    glb = recon_root / "ChairCluster0.glb"
    glb.write_bytes(_valid_glb())
    references = types.ModuleType("litereality_agent.pipeline.scene_init.ingest.references")
    references.chair_clusters = SimpleNamespace()
    monkeypatch.setitem(sys.modules, references.__name__, references)
    checks = types.ModuleType("litereality_agent.pipeline.scene_init.reconstruct.mesh_qc.checks")
    quality = ["fail", "pass"]
    checks.qa_glb = lambda *_args: {"status": quality.pop(0), "flags": []}
    monkeypatch.setitem(sys.modules, checks.__name__, checks)
    chair = importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct.mesh_qc.chair_repair")
    chair.checks.qa_glb = lambda *_args: {"status": quality.pop(0), "flags": []}
    posts = []
    pipelines = []
    phase = [0]

    def handler(_session, method, url, **kwargs):
        if method == "POST":
            posts.append(kwargs["data"]["seed"])
            pipelines.append(kwargs["data"]["pipeline_type"])
            job_id = "initial-job-42" if len(posts) == 1 else "repair-job-43"
            if len(posts) == 2:
                upstream.remote.MAX_POLL_SECONDS = 0
            return _ApiResponse(202, json.dumps({"id": job_id, "status": "queued"}).encode())
        if url.endswith("result.glb"):
            return _ApiResponse(200, _valid_glb(), "model/gltf-binary")
        if "initial-job-42" in url:
            return _ApiResponse(200, b'{"status":"done"}')
        if phase[0] == 0:
            return _ApiResponse(200, b'{"status":"running"}')
        return _ApiResponse(200, b'{"status":"done"}')

    monkeypatch.setattr(upstream.remote.requests.Session, "request", handler)
    # First successful generation fails quality; repair image generation increments
    # seed 42 -> 43, and that accepted job is interrupted while polling.
    original_trellis_one = chair._trellis_one
    chair._trellis_one = lambda scan, ref, out, **kw: original_trellis_one(scan, ref, out, **kw)
    monkeypatch.setattr(chair.chair_clusters, "generate_for_cluster", lambda _s, _c, _r, _m, force: (chair_root / "references" / "ChairCluster0.png").write_bytes(b"\x89PNG\r\n\x1a\nrepair"), raising=False)
    monkeypatch.setattr(upstream.remote, "MAX_POLL_SECONDS", 600)
    upstream.remote.RemoteTrellisService().reconstruct(
        [chair_root / "references" / "ChairCluster0.png"],
        out_dir=str(recon_root),
        asset_id="ChairCluster0",
        seed=42,
    )
    with pytest.raises(upstream.remote.TrellisError, match="deadline"):
        chair.repair_scan(scan, max_attempts=2, seed=42)
    sidecar_path = glb.with_suffix(".trellis.json")
    pending = json.loads(sidecar_path.read_text())
    assert pending["job_id"] == "repair-job-43"
    assert pending["seed"] == 43
    assert pending["image_sha256"] == upstream.remote._sha256(b"\x89PNG\r\n\x1a\nrepair")
    assert pending["mode"] == "normal"
    assert posts == ["42", "43"]
    assert pipelines == ["1024_cascade", "1024_cascade"]

    phase[0] = 1
    monkeypatch.setattr(upstream.remote, "MAX_POLL_SECONDS", 600)
    monkeypatch.setenv("TRELLIS_MODE", "fast")  # recovery must honor the accepted job's mode
    resumed = upstream.flow.run_for_scan(scan)
    assert resumed["status"] == "ok"
    assert resumed["generated"] == 1
    quality_check = chair.repair_scan(scan, max_attempts=2, seed=42)
    assert quality_check["chairs"][0]["final"] == "pass"
    assert posts == ["42", "43"]
    recovered_metadata = json.loads(sidecar_path.read_text())
    assert recovered_metadata["status"] == "done"
    assert recovered_metadata["seed"] == 43
    assert recovered_metadata["mode"] == "normal"
    assert pipelines == ["1024_cascade", "1024_cascade"]


def test_exhausted_chair_repair_restores_original_sidecar_with_original_glb(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    monkeypatch.setenv("LITEREALITY_OUTPUT", str(tmp_path / "restore-output"))
    from litereality_agent.pipeline.scene_init import paths as config

    scan = "restore-scan"
    config.set_scan(scan)
    chair_root = config.chair_clusters_root() / scan
    (chair_root / "references").mkdir(parents=True, exist_ok=True)
    (chair_root / "references" / "ChairCluster0.png").write_bytes(b"\x89PNG\r\n\x1a\nref")
    (chair_root / "chair_clusters.json").write_text(json.dumps({"clusters": [{"cluster_id": "ChairCluster0"}]}))
    recon = config.reconstruct_dir(scan)
    recon.mkdir(parents=True)
    glb = recon / "ChairCluster0.glb"
    original_glb = _valid_glb()
    glb.write_bytes(original_glb)
    sidecar = glb.with_suffix(".trellis.json")
    image = chair_root / "references" / "ChairCluster0.png"
    service = upstream.remote.RemoteTrellisService()
    original_sidecar = service._base_metadata(
        "ChairCluster0", upstream.remote._sha256(image.read_bytes()), 42
    )
    original_sidecar.update(
        status="done", job_id="original-job", glb_sha256=upstream.remote._sha256(original_glb),
        glb_bytes=len(original_glb),
    )
    upstream.remote._atomic_json(sidecar, original_sidecar)
    refs = types.ModuleType("litereality_agent.pipeline.scene_init.ingest.references")
    refs.chair_clusters = SimpleNamespace()
    monkeypatch.setitem(sys.modules, refs.__name__, refs)
    checks = types.ModuleType("litereality_agent.pipeline.scene_init.reconstruct.mesh_qc.checks")
    checks.qa_glb = lambda *_args: {"status": "fail", "flags": []}
    monkeypatch.setitem(sys.modules, checks.__name__, checks)
    chair = importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct.mesh_qc.chair_repair")
    chair.checks.qa_glb = lambda *_args: {"status": "fail", "flags": []}
    monkeypatch.setattr(
        chair.chair_clusters,
        "generate_for_cluster",
        lambda *_args, **_kw: image.write_bytes(b"\x89PNG\r\n\x1a\nrepaired"),
        raising=False,
    )

    def handler(_session, method, url, **_kwargs):
        if method == "POST":
            return _ApiResponse(202, b'{"id":"repair-job","status":"queued"}')
        if url.endswith("result.glb"):
            return _ApiResponse(200, _valid_glb(), "model/gltf-binary")
        return _ApiResponse(200, b'{"status":"done"}')

    monkeypatch.setattr(upstream.remote.requests.Session, "request", handler)

    chair.repair_scan(scan, max_attempts=1, seed=42)
    assert glb.read_bytes() == original_glb
    assert json.loads(sidecar.read_text()) == original_sidecar


def test_installed_upstream_contains_no_reachable_legacy_launcher_fallback(upstream):
    source = (upstream.checkout / "src/litereality_agent/pipeline/scene_init/reconstruct/flow.py").read_text(encoding="utf-8")
    assert 'raise RuntimeError("The university TRELLIS API is required; local TRELLIS fallback is disabled.")' in source
    assert "if not reconstructor.using_service() and python is None" not in source
