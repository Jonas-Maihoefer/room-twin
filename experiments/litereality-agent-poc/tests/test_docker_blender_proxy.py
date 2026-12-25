from __future__ import annotations

import importlib.util
import tempfile
from pathlib import Path


MODULE_PATH = Path(__file__).parents[1] / "docker_blender_proxy.py"
SPEC = importlib.util.spec_from_file_location("docker_blender_proxy", MODULE_PATH)
assert SPEC and SPEC.loader
proxy = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(proxy)


def test_blender_command_mounts_only_run_and_readonly_upstream(tmp_path: Path):
    run = tmp_path / "run"
    upstream = tmp_path / "pinned-upstream"
    run.mkdir()
    upstream.mkdir()
    script = run / "compile.py"

    command = proxy.build_command(["-b", str(script), "--python", str(upstream / "tool.py")], run, run, upstream)

    assert command[:5] == ["docker", "run", "--rm", "--network", "none"]
    assert "type=bind,source=" + str(run.resolve()) + ",target=/run" in command
    assert "type=bind,source=" + str(upstream.resolve()) + ",target=/upstream,readonly" in command
    assert command[-5:] == ["blender", "-b", "/run/compile.py", "--python", "/upstream/tool.py"]


def test_blender_proxy_rejects_paths_outside_approved_mounts(tmp_path: Path):
    run = tmp_path / "run"
    upstream = tmp_path / "upstream"
    run.mkdir()
    upstream.mkdir()
    secret = tmp_path / "credentials.env"
    secret.write_text("secret", encoding="utf-8")

    try:
        proxy.build_command([str(secret)], run, run, upstream)
    except SystemExit as exc:
        assert "outside the permitted" in str(exc)
    else:
        raise AssertionError("outside paths must never be mounted or passed through")


def test_blender_proxy_mounts_only_the_named_capture_readonly(tmp_path: Path):
    run = tmp_path / "run"
    upstream = tmp_path / "upstream"
    capture = tmp_path / "capture"
    for folder in (run, upstream, capture):
        folder.mkdir()
    command = proxy.build_command(
        ["--", str(capture / "room.usdz")], run, run, upstream, {"LR_BLENDER_SCAN_ROOT": str(capture)}
    )
    assert f"type=bind,source={capture.resolve()},target=/capture,readonly" in command
    assert command[-2:] == ["--", "/capture/room.usdz"]
    assert f"type=bind,source={capture.parent.resolve()},target=/capture,readonly" not in command


def test_blender_proxy_mounts_only_a_private_temp_subdirectory():
    with tempfile.TemporaryDirectory(prefix="tmp-proxy-") as directory:
        temp_dir = Path(directory)
        shell_json = temp_dir / "shell.json"
        run = temp_dir / "run"
        upstream = temp_dir / "upstream"
        run.mkdir()
        upstream.mkdir()

        command = proxy.build_command(["--", str(shell_json)], run, run, upstream)

        assert f"type=bind,source={temp_dir},target=/hosttmp/{temp_dir.name}" in command
        assert command[-2:] == ["--", f"/hosttmp/{temp_dir.name}/shell.json"]


def test_blender_proxy_maps_only_approved_render_paths(tmp_path: Path):
    run = tmp_path / "run"
    upstream = tmp_path / "upstream"
    run.mkdir()
    upstream.mkdir()

    command = proxy.build_command(
        ["-b"], run, run, upstream,
        {
            "SB_ROOM_PY": str(run / "Room.py"),
            "RVC_MODULE_DIR": str(upstream / "rendering"),
            "LR_AUTHOR_RENDER_RES_DIV": "4",
            "OPENROUTER_API_KEY": "must-not-be-forwarded",
        },
    )

    assert ["--env", "SB_ROOM_PY=/run/Room.py"] == command[command.index("--env"):command.index("--env") + 2]
    assert "RVC_MODULE_DIR=/upstream/rendering" in command
    assert "LR_AUTHOR_RENDER_RES_DIV=4" in command
    assert not any("OPENROUTER_API_KEY" in arg for arg in command)


def test_author_preview_resolution_is_clamped_before_container_handoff(tmp_path: Path):
    run = tmp_path / "run"
    upstream = tmp_path / "upstream"
    run.mkdir()
    upstream.mkdir()

    command = proxy.build_command(["-b"], run, run, upstream,
                                  {"LR_AUTHOR_RENDER_RES_DIV": "100"})

    assert "LR_AUTHOR_RENDER_RES_DIV=8" in command


def test_acceptance_renderer_uses_fast_visual_quality_in_container(tmp_path: Path):
    with tempfile.TemporaryDirectory(prefix="tmp-rvc-proxy-") as directory:
        temp_dir = Path(directory)
        run = temp_dir / "run"
        upstream = temp_dir / "upstream"
        run.mkdir()
        upstream.mkdir()
        command = proxy.build_command(
            ["-b", "--python", str(temp_dir / "_rvc_driver.py"), "--"], run, run, upstream,
        )

        assert "LR_ACCEPTANCE_RENDER_FAST=1" in command
