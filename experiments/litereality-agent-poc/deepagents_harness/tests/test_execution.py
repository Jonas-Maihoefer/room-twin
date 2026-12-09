from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lr_deepagents.execution import DockerExecution, ExecutionError
from lr_deepagents.sandbox import PathDenied, PathPolicy


def test_job_workspace_and_read_roots_have_separate_mounts(tmp_path):
    workspace = tmp_path / "job"
    image_dir = tmp_path / "references"
    skills = tmp_path / "skill"
    workspace.mkdir()
    image_dir.mkdir()
    skills.mkdir()
    policy = PathPolicy(workspace, (image_dir, skills))
    execution = DockerExecution(policy, (image_dir, skills))

    assert execution._mounts() == [
        (workspace.resolve(), "/workspace", "rw"),
        (image_dir.resolve(), "/inputs/0", "ro"),
        (skills.resolve(), "/inputs/1", "ro"),
    ]
    policy.path_aliases = execution.path_aliases
    assert policy.writable("/workspace/build.py") == (workspace / "build.py").resolve()
    assert policy.readable("/inputs/0/ref.png") == (image_dir / "ref.png").resolve()
    assert policy.readable("/inputs/1/scripts/validate.py") == (
        skills / "scripts" / "validate.py"
    ).resolve()
    with pytest.raises(PathDenied):
        policy.writable("/inputs/1/scripts/validate.py")


def test_prompt_paths_are_translated_to_container_mounts(tmp_path):
    workspace = tmp_path / "job"
    image_dir = tmp_path / "references"
    workspace.mkdir()
    image_dir.mkdir()
    execution = DockerExecution(PathPolicy(workspace, (image_dir,)), (image_dir,))
    prompt = f"Use {workspace / 'thing.glb'} and read {image_dir / 'ref.png'}"

    translated = execution.rewrite_prompt(prompt)
    assert "/workspace/thing.glb" in translated
    assert "/inputs/0/ref.png" in translated


@pytest.mark.asyncio
async def test_read_only_sessions_cannot_execute(tmp_path):
    execution = DockerExecution(PathPolicy(tmp_path, read_only=True))
    with pytest.raises(ExecutionError, match="read_only"):
        await execution.execute("python3 -c 'print(1)'")


def test_execution_uses_no_network_and_has_bounded_resources(tmp_path):
    execution = DockerExecution(PathPolicy(tmp_path))
    argv = execution.command_argv("job", "/workspace", "python3 -c 'print(1)'")
    assert argv[argv.index("--network") + 1] == "none"
    assert "--memory=6g" in argv and "--cpus=4" in argv
    assert "--cap-drop=ALL" in argv and "--read-only" in argv
    assert argv[-4:] == [execution.image, "bash", "-lc", "python3 -c 'print(1)'"]


def test_docker_bind_mounts_use_valid_windows_compatible_options(tmp_path):
    workspace = tmp_path / "job"
    refs = tmp_path / "refs"
    workspace.mkdir()
    refs.mkdir()
    execution = DockerExecution(PathPolicy(workspace, (refs,)), (refs,))
    argv = execution.command_argv("job", "/workspace", "true")
    mounts = [argv[i + 1] for i, value in enumerate(argv[:-1]) if value == "--mount"]
    assert mounts[0].endswith("target=/workspace")
    assert "target=/inputs/0,readonly" in mounts[1]
    assert ",rw" not in " ".join(mounts)
