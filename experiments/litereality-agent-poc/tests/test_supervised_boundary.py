"""Offline NTFS lock and actual launcher argument checks."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

import runtime

ROOT = Path(__file__).resolve().parents[1]


def test_owner_interruption_and_hardlinks(tmp_path, monkeypatch):
    lock = runtime.RunLock(tmp_path)
    history = tmp_path / "historical"
    history.write_bytes(b"untouched")
    lock.path.parent.mkdir()
    lock.path.hardlink_to(history)
    with pytest.raises(runtime.RuntimeStop):
        lock.acquire()
    lock.path.unlink()
    owner = lock.path.with_name("run.owner.json")
    owner.hardlink_to(history)
    with monkeypatch.context() as patch:
        def interrupt(*args):
            raise KeyboardInterrupt
        patch.setattr(runtime, "_atomic_json", interrupt)
        with pytest.raises(KeyboardInterrupt):
            lock.acquire()
    with lock:
        assert json.loads(owner.read_text())["pid"] == os.getpid()
    assert history.read_bytes() == b"untouched"


def test_competing_process_and_crash(tmp_path):
    worker = subprocess.Popen([sys.executable, "-c", """
from runtime import RunLock, Path
import sys
lock = RunLock(Path(sys.argv[1]))
lock.acquire()
print("locked", flush=True)
sys.stdin.readline()
""", str(tmp_path)], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert worker.stdout.readline().strip() == b"locked"
        with pytest.raises(runtime.RuntimeStop, match="active writer"):
            runtime.RunLock(tmp_path).acquire()
    finally:
        worker.kill()
        worker.wait(timeout=10)
    with runtime.RunLock(tmp_path):
        pass


@pytest.mark.parametrize("options,end", [
    ("", "publish"), ("-ResumeMaterials", "publish"), ("-StopBeforePublication", "author"),
    ("-StopBeforePublication -Polish", "author"),
    ("-StopBeforePublication -ResumeMaterials", "author"),
    ("-StopBeforePublication -PublishAcceptedCandidate", None),
])
@pytest.mark.parametrize("scene", ["fixture", "office_room"])
def test_supervised_command(tmp_path, options, end, scene):
    if scene == "office_room" and end:
        end = "author"
    fake = tmp_path / "offline.ps1"
    fake.write_text("""
$global:LASTEXITCODE = 0
if ($args -contains '--author-divisor') { '2' }
elseif ($args -contains 'capture') { '{"candidate_id":"offline"}' }
else { Add-Content -LiteralPath $env:COMMAND_LOG -Value ($args | ConvertTo-Json -Compress) }
""")
    scan = tmp_path / scene
    scan.mkdir()
    output = tmp_path / "output"
    (output / scene / "realism_authoring/room").mkdir(parents=True)
    log = tmp_path / "args.jsonl"
    script = """
function git { '28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1' }
function docker { $global:LASTEXITCODE = 0; 'offline' }
& ./run_pipeline.ps1 -Scan $env:SCAN -RoomPlanSource $env:SCAN -OutputRoot $env:OUT -ContinueAfterSeedApproval """ + options
    result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=ROOT,
                            env=dict(os.environ, LR_PYTHON=str(fake), LR_UPSTREAM_ROOT=str(tmp_path),
                                     LR_RESTART_ROOT=str(tmp_path), SCAN=str(scan), OUT=str(output), COMMAND_LOG=str(log)),
                            capture_output=True, text=True, timeout=30)
    if not end:
        assert result.returncode and not log.exists()
        return
    assert result.returncode == 0, result.stderr
    commands = [json.loads(line) for line in log.read_text().splitlines()]
    command = commands[-1]
    assert command[command.index("--through")+1] == end
    assert "--strict" in command
    if end == "author":
        assert all("publish" not in args and "author-publish" not in args for args in commands)
    if "Materials" in options:
        assert "--materials" in command and "--quality-pass" in command


@pytest.mark.parametrize("key", ["LR_IMAGE_BUDGET_LEDGER", "LR_VISION_CACHE", "LR_CANCEL_FILE"])
def test_restart_controls(tmp_path, monkeypatch, key):
    from restart_guard import check_controls

    for control in ("LR_IMAGE_BUDGET_LEDGER", "LR_VISION_CACHE", "LR_CANCEL_FILE"):
        monkeypatch.delenv(control, raising=False)
    monkeypatch.setenv(key, str(tmp_path / "runtime/control"))
    check_controls(tmp_path)
    monkeypatch.setenv(key, str(tmp_path.parent / "historical"))
    with pytest.raises(ValueError, match=key):
        check_controls(tmp_path)
