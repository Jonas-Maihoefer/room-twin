import ast
import importlib.util
import sys
import types
from types import SimpleNamespace

import pytest

from install_upstream import PIN, _install_cpu_backend, install


def test_main_installer_rejects_wrong_upstream_commit(tmp_path, monkeypatch):
    import install_upstream

    monkeypatch.setattr(
        install_upstream.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout="0" * 40),
    )
    with pytest.raises(RuntimeError, match=f"must be pinned at {PIN}"):
        install(tmp_path)


@pytest.fixture
def pinned_dino_sources(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    files = {
        "settings.py": '''from typing import Literal
from pydantic import Field
class Settings:
    @classmethod
    def load(cls, root):
        return cls(
            _env_file=(root / "models.env", root / ".env"),
        )
    dino_backend: Literal["auto", "local", "modal"] = Field(
        default="auto", validation_alias="LR_DINO_BACKEND"
    )
    dino_embed_model: str = Field(
        default="facebook/dinov2-small", validation_alias="LR_DINO_EMBED_MODEL"
    )
    def as_environment(self):
        return {
            "LR_DINO_EMBED_MODEL": self.dino_embed_model,
        }
''',
        "models/registry.py": '''def detection_from_settings(settings):
    if settings.dino_backend == "local":
        from litereality_agent.models.grounding_dino.service import DinoSubprocessService

        if not settings.dino_python:
            raise RuntimeError("Local DINO requires LR_DINO_PYTHON pointing to a CUDA-enabled "
                               "torch/transformers environment.")
        return DinoSubprocessService(python=str(settings.dino_python),
                                     model_id=settings.dino_model, require_cuda=True)
''',
        "models/device.py": '''import os
def pick_device():
    import torch
    if torch.cuda.is_available():
        return "cuda"
''',
        "models/grounding_dino/service.py": '''from dataclasses import dataclass
import os, subprocess, tempfile, sys
from pathlib import Path
class Service:
    def __init__(self, *, model_id=None, env=None,
        require_cuda: bool = False,
        command=None):
        self.python = sys.executable
        self.command = command or [self.python]
        self.model_id = model_id or os.environ.get("LR_DINO_MODEL")
        self.env = env
        self.require_cuda = require_cuda
        self._proc = None
        self._stderr = None
        self._info: dict = {}
    def _ensure(self):
        environ = {**os.environ, **(self.env or {})}
        environ["PYTHONPATH"] = os.pathsep.join(filter(None, (
            str(SRC_ROOT), environ.get("PYTHONPATH"),
        )))
        # Model-loading progress can fill an unread stderr PIPE and deadlock the worker.
        self._stderr = tempfile.TemporaryFile(mode="w+t", encoding="utf-8")
        self._proc = subprocess.Popen(
            [])
        try:
            hello = self._rpc({"op": "ping"})
            if self.require_cuda and not hello.get("cuda"):
                raise RuntimeError("requires CUDA")
        except Exception:
            self.close()
            raise
    def _rpc(self, request):
        return {"ok": True}
    def close(self):
        pass
    # -- DetectionService -------------------------------------------------------
    def detect(self, image):
        self._ensure()
        path, is_tmp = self._as_path(image)
        if not resp.get("ok"):
            raise RuntimeError(f"DINO detect failed: {resp.get('error')}")
    def embed(self, images):
        self._ensure()
        paths: list[str] = []
        self._rpc({"op": "embed", "image_paths": paths, "upright": upright, "model_id": None})
        if not resp.get("ok"):
            raise RuntimeError(f"DINO embed failed: {resp.get('error')}")
''',
        "models/grounding_dino/worker.py": '''import sys
def _handle(req: dict) -> dict:
    op = req.get("op")
    if op == "ping":
        return {"ok": True, "model": inference.default_model_id(), "cuda": cuda, "gpu": gpu}
''',
    }
    for relative, content in files.items():
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return package


def test_cpu_installer_is_independent_and_idempotent(pinned_dino_sources):
    package = pinned_dino_sources
    _install_cpu_backend(package)
    first = {p: p.read_bytes() for p in package.rglob("*.py")}
    settings = (package / "settings.py").read_text()
    registry = (package / "models/registry.py").read_text()
    device = (package / "models/device.py").read_text()
    service = (package / "models/grounding_dino/service.py").read_text()
    worker = (package / "models/grounding_dino/worker.py").read_text()

    assert 'Literal["auto", "cpu", "local", "modal"]' in settings
    assert "dino_cpu_threads" in settings and '"LR_DINO_CPU_THREADS"' in settings
    assert "LR_DINO_CPU_ENV_FILE" in settings
    assert 'settings.dino_backend in {"cpu", "local"}' in registry
    assert "force_cpu=True" in registry
    assert 'os.environ.get("LR_DINO_FORCE_CPU") == "1"' in device
    assert "CUDA_VISIBLE_DEVICES" in service
    assert '"model_id": self.embed_model_id' in service
    assert "must be an absolute interpreter path" in service
    assert "torch.set_num_threads(threads)" in worker
    assert '"device": pick_device()' in worker
    for path in package.rglob("*.py"):
        ast.parse(path.read_text(encoding="utf-8"), filename=str(path))

    _install_cpu_backend(package)
    assert {p: p.read_bytes() for p in package.rglob("*.py")} == first


def test_cpu_installer_rejects_unexpected_upstream_layout(tmp_path):
    with pytest.raises(RuntimeError, match="Pinned upstream DINO source is missing"):
        _install_cpu_backend(tmp_path)


def test_cpu_registry_precedes_modal_and_forwards_model_and_thread_settings(pinned_dino_sources, monkeypatch):
    package = pinned_dino_sources
    _install_cpu_backend(package)
    captured = {}

    class Service:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    package_names = (
        "litereality_agent", "litereality_agent.models",
        "litereality_agent.models.grounding_dino",
    )
    for name in package_names:
        module = types.ModuleType(name)
        module.__path__ = []
        monkeypatch.setitem(sys.modules, name, module)
    sys.modules["litereality_agent"].models = sys.modules["litereality_agent.models"]
    sys.modules["litereality_agent.models"].grounding_dino = sys.modules[
        "litereality_agent.models.grounding_dino"
    ]
    service_module = types.ModuleType("litereality_agent.models.grounding_dino.service")
    service_module.DinoSubprocessService = Service
    monkeypatch.setitem(sys.modules, service_module.__name__, service_module)
    sys.modules["litereality_agent.models.grounding_dino"].service = service_module

    spec = importlib.util.spec_from_file_location("cpu_registry_test", package / "models/registry.py")
    registry = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(registry)
    settings = SimpleNamespace(
        dino_backend="cpu", dino_python="/absolute/cpu/python", dino_model="detector-id",
        dino_embed_model="embedder-id", dino_cpu_threads=6,
        modal_profile="configured", modal_token_id="token", modal_token_secret="secret",
    )

    registry.detection_from_settings(settings)

    assert captured == {
        "python": "/absolute/cpu/python", "model_id": "detector-id",
        "embed_model_id": "embedder-id", "force_cpu": True, "cpu_threads": 6,
    }


def test_cpu_device_override_beats_available_cuda_and_mps(pinned_dino_sources, monkeypatch):
    _install_cpu_backend(pinned_dino_sources)
    torch = types.ModuleType("torch")
    torch.cuda = SimpleNamespace(is_available=lambda: True)
    torch.backends = SimpleNamespace(mps=SimpleNamespace(is_available=lambda: True, is_built=lambda: True))
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setenv("LR_DINO_FORCE_CPU", "1")
    spec = importlib.util.spec_from_file_location("cpu_device_test", pinned_dino_sources / "models/device.py")
    device = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(device)

    assert device.pick_device() == "cpu"


@pytest.mark.parametrize("value", ["0", "-3", "invalid"])
def test_worker_rejects_invalid_cpu_thread_count(pinned_dino_sources, monkeypatch, value):
    _install_cpu_backend(pinned_dino_sources)
    monkeypatch.setenv("LR_DINO_CPU_THREADS", value)
    spec = importlib.util.spec_from_file_location(
        "cpu_worker_test", pinned_dino_sources / "models/grounding_dino/worker.py"
    )
    worker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(worker)
    with pytest.raises(ValueError, match="LR_DINO_CPU_THREADS must be a positive integer"):
        worker._configure_torch()
