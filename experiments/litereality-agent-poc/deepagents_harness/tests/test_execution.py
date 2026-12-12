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


def test_single_file_read_root_uses_private_read_only_directory_mount(tmp_path):
    workspace = tmp_path / "job"
    source_dir = tmp_path / "private references"
    workspace.mkdir()
    source_dir.mkdir()
    image = source_dir / "reference image.png"
    image.write_bytes(b"reference image")
    sibling = source_dir / "unapproved.txt"
    sibling.write_text("private sibling", encoding="utf-8")

    policy = PathPolicy(workspace, (image,))
    execution = DockerExecution(policy, (image,))
    staged_dir = execution._mounts()[1][0]
    try:
        assert staged_dir.is_dir()
        assert sorted(path.name for path in staged_dir.iterdir()) == [image.name]
        assert (staged_dir / image.name).read_bytes() == image.read_bytes()
        assert execution._mounts() == [
            (workspace.resolve(), "/workspace", "rw"),
            (staged_dir.resolve(), "/inputs/0", "ro"),
        ]
        assert execution.translate_path(image) == f"/inputs/0/{image.name}"
        assert f"/inputs/0/{image.name}" in execution.rewrite_prompt(str(image))

        policy.path_aliases = execution.path_aliases
        assert policy.readable(f"/inputs/0/{image.name}") == image.resolve()
        with pytest.raises(PathDenied):
            policy.readable(f"/inputs/0/{sibling.name}")
    finally:
        execution.close()
    assert not staged_dir.exists()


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


def test_nested_windows_paths_with_spaces_are_normalized(tmp_path):
    workspace = tmp_path / "job files" / "door"
    helpers = tmp_path / "upstream package" / "skill scripts"
    workspace.mkdir(parents=True)
    helpers.mkdir(parents=True)
    execution = DockerExecution(PathPolicy(workspace, (helpers,)), (helpers,))
    host_path = str(helpers / "validate object.py")
    mixed_path = host_path.replace("\\", "/", 1).replace("/", "\\", 2)

    translated = execution.rewrite_prompt(f"Run '{mixed_path}' from {workspace / 'build.py'}")

    assert "/inputs/0/validate object.py" in translated
    assert "/workspace/build.py" in translated
    assert "\\" not in translated


def test_file_policy_accepts_host_and_container_paths_but_denies_other_roots(tmp_path):
    workspace = tmp_path / "job files" / "door"
    inputs = tmp_path / "shared helpers" / "scripts"
    outside = tmp_path / "private"
    workspace.mkdir(parents=True)
    inputs.mkdir(parents=True)
    outside.mkdir()
    policy = PathPolicy(workspace, (inputs,))
    execution = DockerExecution(policy, (inputs,))
    policy.path_aliases = execution.path_aliases

    assert policy.readable(str(inputs / "validate.py")) == (inputs / "validate.py").resolve()
    assert policy.readable("/inputs/0/validate.py") == (inputs / "validate.py").resolve()
    assert policy.writable("/workspace/build.py") == (workspace / "build.py").resolve()
    with pytest.raises(PathDenied):
        policy.readable(str(outside / "secret.txt"))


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
