"""Own a private, per-pipeline Blender process and relay Docker camera batches."""
from __future__ import annotations

import base64
import json
import hashlib
import io
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path

HERE = Path(__file__).resolve().parent


def configure():
    from dotenv import dotenv_values
    upstream = Path(os.environ["LR_BLENDER_UPSTREAM_ROOT"])
    for file in (upstream / ".env", HERE / ".env", upstream / "models.env"):
        for key, value in dotenv_values(file).items():
            if key in {"LR_RENDER_BACKEND", "LR_NATIVE_BLENDER_PATH", "LR_AUTHOR_RENDER_RES_DIV"} and value:
                os.environ.setdefault(key, value)
    backend = os.environ.setdefault("LR_RENDER_BACKEND", "native")
    if backend not in ("native", "docker"):
        raise ValueError(f"Invalid LR_RENDER_BACKEND={backend!r}, choose native or docker")
    if os.environ.setdefault("LR_AUTHOR_RENDER_RES_DIV", "2") not in "1 2 3 4 5 6 7 8".split():
        raise ValueError("LR_AUTHOR_RENDER_RES_DIV must be 1 through 8")
    return backend


def check_installation(upstream):
    helper = upstream / "src/litereality_agent/room_ops/rendering/room_render/render_room_cameras.py"
    if not helper.is_file() or "LR_NATIVE_BATCH" not in helper.read_text(encoding="utf-8"):
        raise RuntimeError(f"Run install_upstream.py on {upstream} to enable native camera batches "
                           "or select LR_RENDER_BACKEND=docker")


def executable():
    configured = os.environ.get("LR_NATIVE_BLENDER_PATH")
    if configured:
        path = Path(configured)
        if path.is_absolute() and path.is_file():
            return path
    else:
        standard = Path(os.environ.get("ProgramFiles", "/opt")) / "Blender Foundation"
        for path in [standard / "Blender 4.2/blender.exe", *standard.glob("Blender */blender.exe")]:
            if path.is_file():
                return path
        # Do not let a run-directory executable shadow a trusted installation.
        search = os.pathsep.join(p for p in os.get_exec_path() if Path(p).is_absolute())
        found = shutil.which("blender", path=search)
        if found and Path(found).is_absolute():
            return Path(found)
    raise RuntimeError(f"native Blender {configured!r} unavailable. Set LR_NATIVE_BLENDER_PATH "
                       "to an absolute executable or select LR_RENDER_BACKEND=docker")


def validate(spec):
    if set(spec) != {"frames", "width", "height", "size"}:
        raise ValueError("Unexpected native render parameters")
    for key, limit in (("width", 8192), ("height", 8192), ("size", 1024**3)):
        if type(spec[key]) is not int or not 1 <= spec[key] <= limit:
            raise ValueError(f"Invalid {key}")
    frames = spec["frames"]
    if not isinstance(frames, list) or not 1 <= len(frames) <= 512 or any(
        type(i) is not int or not 0 <= i <= 99999 for i in frames
    ):
        raise ValueError("Expected 1–512 capture indices in 0..99999")


def publish(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data), encoding="ascii")
    tmp.replace(path)


def hardware(info):
    renderer = info["renderer"].lower()
    return (info["device"] in {"AMD", "NVIDIA", "INTEL", "APPLE", "INTEL_UHD"}
            and bool(renderer) and not any(x in renderer for x in
            ("llvmpipe", "softpipe", "swiftshader", "software", "basic render", "gdi generic")))


def start(root):
    exe = executable()
    ready = root / "ready"
    ready.unlink(missing_ok=True)
    env = {k: v for k, v in os.environ.items() if k.upper() in {
        "SYSTEMROOT", "WINDIR", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMDRIVE",
        "PROGRAMFILES", "PROGRAMDATA", "DISPLAY", "HOME", "XDG_RUNTIME_DIR"}}
    env.update(TEMP=str(root), TMP=str(root), BLENDER_USER_CONFIG=str(root / "config"),
               BLENDER_USER_SCRIPTS=str(root / "scripts"), BLENDER_USER_DATAFILES=str(root / "data"))
    info = {}
    process = None
    try:
        with (root / "worker.log").open("wb") as log:
            process = subprocess.Popen(
                [str(exe), "--factory-startup", "--disable-autoexec", "--python-exit-code", "17",
                 "--python", str(HERE / "native_worker.py"), "--", str(root)],
                env=env, cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        deadline = time.monotonic() + 45
        while not ready.exists():
            if process.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError(f"startup timeout or exit {process.poll()}")
            time.sleep(.1)
        info = json.loads(ready.read_text())
        print("Blender graphics", info, flush=True)
        if not hardware(info) or not info["blender"].startswith("4.2."):
            raise RuntimeError("Expected hardware graphics and Blender 4.2.x")
        return process
    except Exception as exc:
        if process and process.poll() is None:
            process.kill()
            process.wait()
        tail = (root / "worker.log").read_bytes()[-1200:].decode(errors="replace")
        raise RuntimeError(f"native Blender {exe} {info}: {exc}. Check desktop graphics/driver "
                           f"or select LR_RENDER_BACKEND=docker. {tail}") from exc


@contextmanager
def session():
    with tempfile.TemporaryDirectory(prefix="lr-render-") as directory:
        root = Path(directory)
        process = start(root)
        done = threading.Event()

        def monitor():
            nonlocal process
            retries = 1
            while not done.wait(1):
                try:
                    if (root / "timeout").exists():
                        (root / "timeout").unlink()
                        process.kill()
                        process.wait()
                    if process.poll() is not None:
                        if not retries:
                            raise RuntimeError("worker crashed twice")
                        retries -= 1
                        process = start(root)
                    (root / "ready").touch()
                except Exception as exc:
                    publish(root / "failed", str(exc))
                    return

        thread = threading.Thread(target=monitor, daemon=True)
        thread.start()
        try:
            yield root
        finally:
            done.set()
            thread.join()
            (root / "stop").touch()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def submit(root, compiler, spec):
    validate(spec)
    with tempfile.TemporaryDirectory(dir=root, prefix="job-") as directory:
        job = Path(directory)
        digest = hashlib.sha256()
        with (job / "scene.blend").open("wb") as file:
            remaining = spec["size"]
            while remaining:
                chunk = base64.b64decode(compiler.stdout.readline(65540).strip(), validate=True)
                if not chunk or len(chunk) > remaining:
                    raise RuntimeError("Corrupt Docker snapshot stream")
                digest.update(chunk)
                file.write(chunk)
                remaining -= len(chunk)
        publish(job / "request", spec)
        deadline = time.monotonic() + 300
        while not (job / "result").exists():
            if (root / "failed").exists():
                raise RuntimeError((root / "failed").read_text())
            if time.monotonic() > deadline:
                (root / "timeout").touch()
                raise TimeoutError("native camera batch exceeded 300s")
            time.sleep(.05)
        result = json.loads((job / "result").read_text())
        print("Native render", json.dumps(result), flush=True)
        if "error" in result:
            raise RuntimeError(result["error"])
        if any(result.get(k) != v for k, v in dict(spec, revision=digest.hexdigest(), backend="native").items()):
            raise RuntimeError("Mismatched native response")
        from PIL import Image
        for frame in spec["frames"]:
            png = (job / f"{frame}.png").read_bytes()
            if (not png.startswith(b"\x89PNG\r\n\x1a\n") or
                    png[16:24] != struct.pack(">II", spec["width"], spec["height"])):
                raise RuntimeError(f"Invalid native PNG for camera {frame}")
            with Image.open(io.BytesIO(png)) as image:
                image.verify()
            with Image.open(io.BytesIO(png)) as image:
                image.load()
            compiler.stdin.write(base64.b64encode(png) + b"\n")
        compiler.stdin.flush()


def relay(command, root):
    bridge = HERE / "render_bridge.py"
    command[2:2] = ["-i", "--mount", f"type=bind,source={bridge},target=/lr/render_bridge.py,readonly",
                    "--env", "LR_NATIVE_BATCH=1"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as compiler:
        count = 0
        # Bound a stuck compile, broken transfer or blocked Docker stdin too.
        watchdog = threading.Timer(1800, compiler.kill)
        watchdog.start()
        try:
            for line in iter(lambda: compiler.stdout.readline(1024 * 1024), b""):
                if line.startswith(b"LR_BATCH "):
                    if count:
                        raise RuntimeError("Unexpected second camera batch")
                    submit(root, compiler, json.loads(line[9:]))
                    count += 1
                else:
                    sys.stdout.buffer.write(line)
            status = compiler.wait()
            if not count and not status:
                raise RuntimeError("No camera batch received. Re-run install_upstream.py")
            return status
        except BaseException:
            compiler.kill()
            raise
        finally:
            watchdog.cancel()


def launch(args):
    if configure() == "docker":
        return subprocess.call(args)
    check_installation(Path(os.environ["LR_BLENDER_UPSTREAM_ROOT"]))
    with session() as root:
        return subprocess.call(args, env=dict(os.environ, LR_RENDER_SESSION=str(root)))


if __name__ == "__main__":
    if sys.argv[1:] == ["--author-divisor"]:
        configure()
        print(os.environ["LR_AUTHOR_RENDER_RES_DIV"])
        sys.exit(0)
    sys.exit(launch(sys.argv[1:]))
