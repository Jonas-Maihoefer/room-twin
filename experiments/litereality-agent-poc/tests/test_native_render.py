"""Native camera transport checks. The snapshot test is opt-in and uses no agents."""
import base64
import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import native_render as native


def test_configuration_precedence(tmp_path, monkeypatch):
    upstream = tmp_path / "upstream"
    upstream.mkdir()
    monkeypatch.setattr(native, "HERE", tmp_path)
    monkeypatch.setenv("LR_BLENDER_UPSTREAM_ROOT", str(upstream))
    # configure() writes resolved values into os.environ for subprocesses.
    monkeypatch.setenv("LR_RENDER_BACKEND", "")
    monkeypatch.setenv("LR_NATIVE_BLENDER_PATH", "")
    monkeypatch.delenv("LR_RENDER_BACKEND", raising=False)
    monkeypatch.delenv("LR_NATIVE_BLENDER_PATH", raising=False)
    assert native.configure() == "native"
    monkeypatch.delenv("LR_RENDER_BACKEND")
    (upstream / "models.env").write_text("LR_RENDER_BACKEND=docker")
    path = tmp_path / "Portable Blender.exe"
    path.touch()
    (tmp_path / ".env").write_text(f"LR_RENDER_BACKEND=native\nLR_NATIVE_BLENDER_PATH={path.as_posix()}")
    assert native.configure() == "native"
    assert native.executable() == path
    monkeypatch.delenv("LR_RENDER_BACKEND")
    (upstream / ".env").write_text("LR_RENDER_BACKEND=docker")
    assert native.configure() == "docker"
    monkeypatch.setenv("LR_RENDER_BACKEND", "auto")
    with pytest.raises(ValueError, match="native or docker"):
        native.configure()


def test_explicit_docker_does_not_start_worker(monkeypatch):
    monkeypatch.setenv("LR_RENDER_BACKEND", "docker")
    monkeypatch.setenv("LR_BLENDER_UPSTREAM_ROOT", ".")
    monkeypatch.setattr(native.subprocess, "call", lambda args: 42)
    assert native.launch(["pipeline"]) == 42


def test_no_fallback(monkeypatch):
    monkeypatch.setenv("LR_NATIVE_BLENDER_PATH", "no/such/path")
    with pytest.raises(RuntimeError, match="LR_RENDER_BACKEND=docker"):
        native.executable()
    assert native.hardware(dict(device="AMD", renderer="Radeon RX Vega"))
    for renderer in ["llvmpipe (LLVM)", "SwiftShader", "GDI Generic", ""]:
        assert not native.hardware(dict(device="AMD", renderer=renderer))


@pytest.mark.parametrize("changes", [
    {"width": 0}, {"height": 999999}, {"frames": ["../path"]}, {"frames": [True]},
    {"frames": []}, {"size": -1}, {"output": "C:/"}, {"script": "code"},
])
def test_reject_unsafe_request(changes):
    spec = dict(width=960, height=720, frames=[8, 11], size=123)
    native.validate(spec)
    with pytest.raises(ValueError):
        native.validate(spec | changes)


def test_truncated_scene(tmp_path):
    compiler = SimpleNamespace(stdout=io.BytesIO(base64.b64encode(b"abc") + b"\n"))
    with pytest.raises(RuntimeError, match="Corrupt"):
        native.submit(tmp_path, compiler, dict(width=960, height=720, frames=[8], size=4))
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(not os.getenv("LR_TEST_BLENDER_SNAPSHOT"), reason="requires Docker, GPU and Office snapshot")
def test_snapshot_across_proxies(tmp_path, monkeypatch):
    from PIL import Image

    snapshot = Path(os.environ["LR_TEST_BLENDER_SNAPSHOT"])
    upstream = Path(os.environ["LITEREALITY_UPSTREAM_CHECKOUT"]).resolve()
    native.check_installation(upstream)
    monkeypatch.setenv("LR_BLENDER_UPSTREAM_ROOT", str(upstream))
    monkeypatch.setenv("LR_BLENDER_RUN_ROOT", str(tmp_path))
    monkeypatch.setenv("LR_RENDER_BACKEND", "native")
    native.configure()
    shutil.copy(snapshot / "Room.blend", tmp_path)
    shutil.copytree(snapshot / "assets/materials", tmp_path / "materials")
    driver = tmp_path / "_rvc_driver.py"
    driver.write_text("""
import bpy, sys
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, "/upstream/src/litereality_agent/room_ops/rendering/room_render")
import render_room_cameras as R
bpy.ops.wm.open_mainfile(filepath="/run/Room.blend", load_ui=False, use_scripts=False)
images = [i for i in bpy.data.images if i.source == "FILE" and i.filepath]
assert len(images) == 21
for image in images:
    image.filepath = "/run/materials/" + Path(image.filepath).name
    image.reload()
scene = SimpleNamespace(render_w=1920, render_h=1440)
frames = [int(i) for i in sys.argv[sys.argv.index("--") + 1:]]
R.render_room_from_cameras(scene, "/run", frames=frames, res_div=2, describe=False, rotate=False)
""")
    with native.session() as root:
        monkeypatch.setenv("LR_RENDER_SESSION", str(root))
        pid = json.loads((root / "ready").read_text())["pid"]
        for frames in ([8, 11, 16, 20], [11]):
            result = subprocess.run(
                [sys.executable, str(native.HERE / "docker_blender_proxy.py"), "-b", "--python",
                 str(driver), "--", *map(str, frames)], cwd=tmp_path, check=True,
                stdout=subprocess.PIPE, text=True, timeout=360)
            line = next(s for s in result.stdout.splitlines() if s.startswith("Native render "))
            metadata = json.loads(line.removeprefix("Native render "))
            assert metadata["pid"] == pid and metadata["frames"] == frames
            for frame in frames:
                with Image.open(tmp_path / f"frame_{frame:05d}.png") as im:
                    assert im.size == (960, 720)
                    if frame == 11:
                        # Saved pre-setup scene has mean luma ~80, initialized world ~166.
                        from PIL import ImageStat
                        assert 150 < ImageStat.Stat(im.convert("L")).mean[0] < 180
    assert not root.exists()

def test_divisor_precedence(tmp_path, monkeypatch):
    monkeypatch.setattr(native, "HERE", tmp_path)
    monkeypatch.setenv("LR_BLENDER_UPSTREAM_ROOT", str(tmp_path))
    monkeypatch.delenv("LR_AUTHOR_RENDER_RES_DIV", raising=False)
    (tmp_path / "models.env").write_text("LR_AUTHOR_RENDER_RES_DIV=8")
    native.configure()
    assert os.environ["LR_AUTHOR_RENDER_RES_DIV"] == "8"
    monkeypatch.setenv("LR_AUTHOR_RENDER_RES_DIV", "3")
    native.configure()
    assert os.environ["LR_AUTHOR_RENDER_RES_DIV"] == "3"
    monkeypatch.setenv("LR_AUTHOR_RENDER_RES_DIV", "0")
    with pytest.raises(ValueError, match="DIV"):
        native.configure()


@pytest.mark.parametrize("valid_metadata", [False, True])
def test_bad_publication(tmp_path, monkeypatch, valid_metadata):
    import hashlib
    import struct

    def fake_worker(path, spec):
        result = dict(spec, backend="native", revision=hashlib.sha256(b"abc").hexdigest())
        (path.parent / "result").write_text(json.dumps(result if valid_metadata else {}))
        (path.parent / "8.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(8) + struct.pack(">II", 960, 720))

    monkeypatch.setattr(native, "publish", fake_worker)
    compiler = SimpleNamespace(stdout=io.BytesIO(b"YWJj\n"), stdin=io.BytesIO())
    with pytest.raises((RuntimeError, OSError)):
        native.submit(tmp_path, compiler, dict(width=960, height=720, frames=[8], size=3))
    assert not compiler.stdin.getvalue()
    assert not list(tmp_path.iterdir())


def test_materials_resume_keeps_quality_without_refinement():
    script = (native.HERE / "run_pipeline.ps1").read_text(encoding="utf-8")
    branch = script.split("$polishArgs = if ($ResumeMaterials)")[1].split("elseif")[0]
    assert "'--materials', '--quality-pass'" in branch
    assert "--polish" not in branch and "--refine-objects" not in branch
