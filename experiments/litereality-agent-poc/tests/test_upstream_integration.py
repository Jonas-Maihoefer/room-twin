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
from contextlib import nullcontext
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
    # Check the result of the first installation directly. A second invocation
    # would take the migration path and could hide a missing fresh-install write.
    cli_source = (checkout / "src/litereality_agent/cli.py").read_text(encoding="utf-8")
    assert 'getattr(args, "chair_qc", False)' in cli_source
    assert '"--chair-qc", dest="chair_qc", action="store_true", default=False,' in cli_source

    for name in list(sys.modules):
        if name == "litereality_agent" or name.startswith("litereality_agent."):
            del sys.modules[name]
    sys.path.insert(0, str(checkout / "src"))

    settings_module = types.ModuleType("litereality_agent.settings")
    settings_module.LiteRealitySettings = _Settings
    settings_module.load_settings = lambda **_kwargs: _Settings()
    sys.modules["litereality_agent.settings"] = settings_module
    open3d = types.ModuleType("open3d")
    open3d.io = SimpleNamespace(read_triangle_mesh=lambda *_args, **_kwargs: None)
    sys.modules["open3d"] = open3d
    # Scene-init CLI imports bbox_polish, but these tests never execute its image detector.
    sys.modules["cv2"] = types.ModuleType("cv2")
    preprocessing = types.ModuleType(
        "litereality_agent.pipeline.scene_init.ingest.preprocessing.vendor.litereality.scene_preprocessing"
    )
    preprocessing.Colors = type("Colors", (), {})
    for name in (
        "prepare_camera_data_for_retrieval", "process_all_folders", "process_object_images",
        "extract_scene_data", "save_scene_data",
    ):
        setattr(preprocessing, name, lambda *_args, **_kwargs: None)
    sys.modules[preprocessing.__name__] = preprocessing
    roomplan = types.ModuleType(
        "litereality_agent.pipeline.scene_init.ingest.preprocessing.vendor.litereality.roomplan"
    )
    for name in (
        "extract_rgbd", "get_object_pose", "get_scene_usda", "get_wall_and_object_floor_files",
        "get_line_segments_and_walls", "get_objects", "get_wall_holes",
    ):
        setattr(roomplan, name, lambda *_args, **_kwargs: None)
    sys.modules[roomplan.__name__] = roomplan
    stages_module = types.ModuleType("litereality_agent.pipeline.stages")
    stages_module.STAGES = ()
    sys.modules["litereality_agent.pipeline.stages"] = stages_module

    from litereality_agent.models import registry
    from litereality_agent.models.trellis import remote_service
    from litereality_agent.pipeline.scene_init.reconstruct import flow, service
    cli = importlib.import_module("litereality_agent.cli")

    remote_service.ENV_CONFIG = {}
    return SimpleNamespace(
        checkout=checkout,
        registry=registry,
        remote=remote_service,
        flow=flow,
        service=service,
        stage=importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct"),
        cli=cli,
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
    monkeypatch.setattr(upstream.flow, "collect_references", lambda _scan: [("ChairCluster0", image)])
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
    assert "chair_repair" not in json.loads(
        (recon_dir / "ChairCluster0.trellis.json").read_text(encoding="utf-8")
    )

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
    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.result import StageResult, StageStatus
    from litereality_agent.pipeline.runner import PipelineRunner
    from litereality_agent.pipeline.stage import Stage

    scene = tmp_path / "scene"
    context = RunContext(
        scan="scan-a", capture_dir=tmp_path, scene_dir=scene, output_root=tmp_path,
        repo_root=tmp_path, settings=_Settings(),
    )
    helper = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    from unittest.mock import patch

    with patch.dict(os.environ, context.environment, clear=True):
        helper.set_scan(context.scan)
        routing = helper.work_root() / "routing" / "routing_manifest.json"
        routing.parent.mkdir(parents=True)
        routing.write_text(json.dumps({"scans": {context.scan: [{"name": "Chair0", "route": "trellis"}]}}))
        refs_dir = helper.object_refs_root() / context.scan / "Chair0"
        refs_dir.mkdir(parents=True)
    image = refs_dir / "reference_1024.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nreference")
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
        routing = helper.work_root() / "routing" / "routing_manifest.json"
        routing.parent.mkdir(parents=True)
        routing.write_text(json.dumps({"scans": {context.scan: [{"name": "Chair0", "route": "trellis"}]}}))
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
        routing = helper.work_root() / "routing" / "routing_manifest.json"
        routing.parent.mkdir(parents=True)
        routing.write_text(json.dumps({"scans": {context.scan: [{"name": "Chair0", "route": "trellis"}]}}))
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
    procedural = reconstruction / "Cabinet0"
    procedural.mkdir(parents=True)
    (procedural / "Cabinet0.glb").write_bytes(_valid_glb())
    (procedural / "object.py").write_text("# built", encoding="utf-8")
    (procedural / "object.md").write_text("built", encoding="utf-8")
    with __import__("unittest.mock", fromlist=["patch"]).patch.dict(os.environ, context.environment, clear=True):
        helper.set_scan(context.scan)
        routing = helper.work_root() / "routing" / "routing_manifest.json"
        routing.parent.mkdir(parents=True)
        routing.write_text(json.dumps({"scans": {context.scan: [{"name": "Cabinet0", "route": "procedural"}]}}))
    # There is no TRELLIS workload; the procedural GLB plus its source sentinels are complete.
    assert upstream.stage.complete(context) is True


def test_real_completion_checks_mixed_routes_using_upstream_asset_helpers(monkeypatch, tmp_path, upstream):
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    from litereality_agent.pipeline.context import RunContext
    from unittest.mock import patch

    output_root = tmp_path / "custom-output"
    context = RunContext("mixed-scan", tmp_path / "capture", output_root / "mixed-scan", output_root, tmp_path, _Settings())
    helper = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    with patch.dict(os.environ, context.environment, clear=True):
        helper.set_scan(context.scan)
        routing = helper.work_root() / "routing" / "routing_manifest.json"
        routing.parent.mkdir(parents=True)
        routing.write_text(json.dumps({"scans": {context.scan: [
            {"name": "ChairCluster0", "route": "trellis"},
            {"name": "Cabinet0", "route": "procedural"},
        ]}}), encoding="utf-8")
        chair_refs = helper.chair_clusters_root() / context.scan / "references"
        chair_refs.mkdir(parents=True)
        reference = chair_refs / "ChairCluster0.png"
        reference.write_bytes(b"\x89PNG\r\n\x1a\nchair")
        opening_refs = helper.opening_refs_root() / context.scan / "Door0"
        opening_refs.mkdir(parents=True)
        (opening_refs / "reference_1024.png").write_bytes(b"\x89PNG\r\n\x1a\nopening")
    recon = context.object_root / "reconstructed_objs"
    recon.mkdir(parents=True)
    assert upstream.stage.complete(context) is False  # required TRELLIS GLB/metadata are missing

    procedural = recon / "Cabinet0"
    procedural.mkdir()
    (procedural / "Cabinet0.glb").write_bytes(_valid_glb())
    (procedural / "object.py").write_text("# built", encoding="utf-8")
    (procedural / "object.md").write_text("built", encoding="utf-8")
    assert upstream.stage.complete(context) is False  # required opening is missing
    (recon / "Door0.glb").write_bytes(_valid_glb())
    assert upstream.stage.complete(context) is False  # required TRELLIS asset is still missing

    chair_glb = recon / "ChairCluster0.glb"
    chair_glb.write_bytes(_valid_glb())
    service = upstream.remote.RemoteTrellisService()
    metadata = service._base_metadata("ChairCluster0", upstream.remote._sha256(reference.read_bytes()), 42)
    metadata.update(status="done", job_id="mixed-cache", glb_sha256=upstream.remote._sha256(chair_glb.read_bytes()))
    upstream.remote._atomic_json(recon / "ChairCluster0.trellis.json", metadata)
    assert upstream.stage.complete(context) is True

    (procedural / "Cabinet0.glb").unlink()
    (procedural / "object.py").unlink()
    (procedural / "object.md").unlink()
    procedural.rmdir()
    assert upstream.stage.complete(context) is False  # the required procedural object is missing
    procedural.mkdir()
    (procedural / "Cabinet0.glb").write_bytes(_valid_glb())
    (procedural / "object.py").write_text("# built", encoding="utf-8")
    (procedural / "object.md").write_text("built", encoding="utf-8")
    assert upstream.stage.complete(context) is True

    (procedural / "object.md").unlink()
    assert upstream.stage.complete(context) is False  # procedural builder's own completion sentinel
    (procedural / "object.md").write_text("built", encoding="utf-8")
    assert upstream.stage.complete(context) is True
    (recon / "Door0.glb").unlink()
    assert upstream.stage.complete(context) is False
    (recon / "Door0.glb").write_bytes(_valid_glb())
    assert upstream.stage.complete(context) is True

    chair_glb.write_bytes(b"corrupt")
    assert upstream.stage.complete(context) is False
    chair_glb.write_bytes(_valid_glb())
    reference.unlink()
    assert upstream.stage.complete(context) is False


def test_chair_repair_is_gated_and_ordinary_chair_generation_stays_available(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "fast")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    monkeypatch.setattr(upstream.service, "_SERVICE", None)
    import importlib

    chair = importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct.mesh_qc.chair_repair")
    with pytest.raises(RuntimeError, match="temporarily unsupported in this PoC"):
        chair.repair_scan("scan-a")
    with pytest.raises(upstream.remote.TrellisError, match="temporarily unsupported in this PoC"):
        upstream.registry.gen3d_from_settings().reconstruct(
            [tmp_path / "unused.png"], out_dir=str(tmp_path / "disabled"),
            asset_id="ChairCluster0", seed=43, chair_repair=True,
        )

    image = tmp_path / "chair.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nordinary chair")
    calls = _mock_api(monkeypatch, upstream.remote)
    output = upstream.registry.gen3d_from_settings().reconstruct(
        [image], out_dir=str(tmp_path / "out"), asset_id="ChairCluster0", seed=42
    )
    assert Path(output).is_file()
    assert len([call for call in calls if call[0] == "POST"]) == 1
    metadata = json.loads((tmp_path / "out" / "ChairCluster0.trellis.json").read_text())
    assert "chair_repair" not in metadata


def test_explicit_chair_qc_flag_fails_before_pipeline_execution(monkeypatch, tmp_path, upstream, capsys):
    flow = importlib.import_module("litereality_agent.pipeline.scene_init.flow")
    monkeypatch.setattr(flow, "process_scan", lambda *_args: pytest.fail("pipeline ran before rejection"))
    with pytest.raises(SystemExit) as error:
        flow.main(["--scan", str(tmp_path), "--chair-qc"])
    assert error.value.code == 2
    assert "chair repair is temporarily unsupported in this PoC" in capsys.readouterr().err


def test_public_chair_qc_request_reaches_clear_reconstruction_cli_rejection(
    monkeypatch, tmp_path, upstream, capsys
):
    from litereality_agent.pipeline.context import RunContext
    scene_cli_flow = importlib.import_module("litereality_agent.pipeline.scene_init.flow")

    captured = {}

    class Runner:
        def run(self, _context, **kwargs):
            captured.update(kwargs)
            return []

    monkeypatch.setattr(upstream.cli, "PipelineRunner", Runner)
    monkeypatch.setattr(upstream.cli, "_context", lambda _args: object())
    monkeypatch.setattr(
        upstream.cli,
        "_live_viewer",
        lambda _args, _context: nullcontext(lambda _note: None),
    )
    monkeypatch.setattr(upstream.cli, "_print_results", lambda _results: 0)
    args = upstream.cli._parser().parse_args(["run", "scan-a", "--chair-qc"])
    assert args.handler(args) == 0
    assert captured["options"]["reconstruct"] == {"chair_qc": True}

    context = RunContext(
        "scan-a", tmp_path, tmp_path / "scene", tmp_path, tmp_path,
        SimpleNamespace(procedural_model="test-model"),
    )
    monkeypatch.setattr(
        upstream.stage,
        "run_module",
        lambda _context, _module, stage_args, **_kwargs: scene_cli_flow.main(
            [str(value) for value in stage_args]
        ),
    )
    with pytest.raises(SystemExit) as error:
        upstream.stage.run(context, captured["options"]["reconstruct"])
    assert error.value.code == 2
    assert "chair repair is temporarily unsupported in this PoC" in capsys.readouterr().err


@pytest.mark.parametrize("flags", [[], ["--no-chair-qc"]], ids=["default", "explicitly-disabled"])
def test_public_pipeline_cli_propagates_chair_qc_disabled_by_default(
    monkeypatch, upstream, flags
):
    captured = {}

    class Runner:
        def run(self, _context, **kwargs):
            captured.update(kwargs)
            return []

    monkeypatch.setattr(upstream.cli, "PipelineRunner", Runner)
    monkeypatch.setattr(upstream.cli, "_context", lambda _args: object())
    monkeypatch.setattr(
        upstream.cli,
        "_live_viewer",
        lambda _args, _context: nullcontext(lambda _note: None),
    )
    monkeypatch.setattr(upstream.cli, "_print_results", lambda _results: 0)

    args = upstream.cli._parser().parse_args(["run", "scan-a", *flags])
    assert args.handler(args) == 0
    assert captured["options"]["reconstruct"] == {"chair_qc": False}


def test_installer_repairs_older_install_missing_public_cli_defaults(
    monkeypatch, upstream, capsys
):
    cli_path = upstream.checkout / "src/litereality_agent/cli.py"
    installed = cli_path.read_text(encoding="utf-8")
    legacy = installed.replace(
        'getattr(args, "chair_qc", False)', 'getattr(args, "chair_qc", True)'
    ).replace(
        '"--chair-qc", dest="chair_qc", action="store_true", default=False,\n'
        '        help="unsupported in this PoC; requesting automatic chair repair fails clearly",',
        '"--chair-qc", dest="chair_qc", action="store_true", default=True,\n'
        '        help="QC generated chair meshes and regenerate the ones that fail (default)",',
    )
    assert legacy != installed
    cli_path.write_text(legacy, encoding="utf-8")
    try:
        installer_module = importlib.import_module("install_upstream")
        monkeypatch.setattr(
            installer_module.subprocess,
            "run",
            lambda *_args, **_kwargs: SimpleNamespace(stdout=PIN + "\n"),
        )
        install(upstream.checkout)
        assert "Updated LiteReality-Agent CLI defaults" in capsys.readouterr().out
        corrected = cli_path.read_text(encoding="utf-8")
        assert 'getattr(args, "chair_qc", False)' in corrected
        assert '"--chair-qc", dest="chair_qc", action="store_true", default=False,' in corrected
    finally:
        cli_path.write_text(installed, encoding="utf-8")


def test_supported_reconstruction_stage_does_not_enable_chair_qc(monkeypatch, tmp_path, upstream):
    from litereality_agent.pipeline.context import RunContext

    context = RunContext(
        "scan-a", tmp_path, tmp_path / "scene", tmp_path, tmp_path,
        SimpleNamespace(procedural_model="test-model"),
    )
    captured = {}

    def run_module(_context, module, args, **_kwargs):
        captured["module"] = module
        captured["args"] = args
        return 0, ""

    monkeypatch.setattr(upstream.stage, "run_module", run_module)
    result = upstream.stage.run(context, {})
    assert result.status == "completed"
    assert "--chair-qc" not in captured["args"]
    assert "--full" not in captured["args"]


def test_pending_legacy_repair_job_is_preserved_for_manual_recovery(monkeypatch, tmp_path, upstream):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    image = tmp_path / "reference.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nreference")
    out = tmp_path / "out"
    out.mkdir()
    sidecar = out / "ChairCluster0.trellis.json"
    service = upstream.remote.RemoteTrellisService()
    metadata = service._base_metadata("ChairCluster0", upstream.remote._sha256(image.read_bytes()), 43)
    metadata.update(status="running", job_id="legacy-repair-job", chair_repair=True)
    upstream.remote._atomic_json(sidecar, metadata)
    before = sidecar.read_bytes()
    calls = _mock_api(monkeypatch, upstream.remote)

    with pytest.raises(upstream.remote.TrellisError, match="legacy chair-repair job is pending"):
        service.reconstruct([image], out_dir=str(out), asset_id="ChairCluster0", seed=42)
    assert sidecar.read_bytes() == before
    assert [call for call in calls if call[0] == "POST"] == []

def test_installed_upstream_contains_no_reachable_legacy_launcher_fallback(upstream):
    source = (upstream.checkout / "src/litereality_agent/pipeline/scene_init/reconstruct/flow.py").read_text(encoding="utf-8")
    assert 'raise RuntimeError("The university TRELLIS API is required; local TRELLIS fallback is disabled.")' in source
    assert "if not reconstructor.using_service() and python is None" not in source
