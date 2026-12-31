"""Run the locally pinned Blender Docker image against only this run's files."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


IMAGE = "room-twin/litereality-exec:blender-4.2.3"


def container_path(value: str, run_root: Path, upstream_root: Path, scan_root: Path | None = None) -> str:
    candidate = Path(value)
    if not candidate.is_absolute():
        return value
    resolved = candidate.resolve(strict=False)
    for root, target in ((run_root, "/run"), (upstream_root, "/upstream"), (scan_root, "/capture")):
        if root is None:
            continue
        try:
            relative = resolved.relative_to(root)
        except ValueError:
            continue
        return str(Path(target, relative.as_posix())).replace("\\", "/")
    temp_root = Path(tempfile.gettempdir()).resolve()
    try:
        relative = resolved.relative_to(temp_root)
    except ValueError:
        relative = None
    if relative and len(relative.parts) >= 2 and relative.parts[0].lower().startswith("tmp"):
        temp_dir = temp_root / relative.parts[0]
        if temp_dir.is_dir():
            return str(Path("/hosttmp", relative.parts[0], *relative.parts[1:])).replace("\\", "/")
    raise SystemExit(f"Blender argument is outside the permitted run/upstream mounts: {value}")


def build_command(
    argv: list[str], cwd: Path, run_root: Path, upstream_root: Path,
    env: dict[str, str] | None = None,
) -> list[str]:
    run_root = run_root.resolve()
    upstream_root = upstream_root.resolve()
    cwd = cwd.resolve()
    scan_value = (env or {}).get("LR_BLENDER_SCAN_ROOT")
    scan_root = Path(scan_value).resolve(strict=True) if scan_value else None
    if scan_root is not None and not scan_root.is_dir():
        raise ValueError(f"Blender scan root is not a directory: {scan_root}")
    try:
        workdir = container_path(str(cwd), run_root, upstream_root, scan_root)
    except SystemExit:
        workdir = "/run"
    args = [container_path(arg, run_root, upstream_root, scan_root) if Path(arg).is_absolute() else arg for arg in argv]
    temp_dirs = set()
    temp_root = Path(tempfile.gettempdir()).resolve()
    for value in [str(cwd), *[arg for arg in argv if Path(arg).is_absolute()]]:
        path = Path(value).resolve(strict=False)
        if any(path.is_relative_to(base) for base in (run_root, upstream_root, scan_root) if base):
            continue
        try:
            relative = path.relative_to(temp_root)
        except ValueError:
            continue
        if len(relative.parts) >= 2 and relative.parts[0].lower().startswith("tmp"):
            candidate = temp_root / relative.parts[0]
            if candidate.is_dir():
                temp_dirs.add(candidate)
    command = [
        "docker", "run", "--rm", "--network", "none",
        "--mount", f"type=bind,source={run_root},target=/run",
        "--mount", f"type=bind,source={upstream_root},target=/upstream,readonly",
    ]
    if scan_root is not None:
        command.extend(("--mount", f"type=bind,source={scan_root},target=/capture,readonly"))
    # Only the visual render helper needs these host paths inside Blender. Keep the
    # container environment closed by default, and translate each approved path through
    # the same run/upstream mount allowlist as command arguments.
    for key in ("SB_ROOM_PY", "RVC_MODULE_DIR", "LR_AUTHOR_RENDER_RES_DIV"):
        value = (env or {}).get(key)
        if value:
            if key == "LR_AUTHOR_RENDER_RES_DIV":
                try:
                    value = str(max(1, min(8, int(value))))
                except ValueError:
                    value = "2"
            else:
                value = container_path(value, run_root, upstream_root, scan_root)
            command.extend(("--env", f"{key}={value}"))
    # The strict render-vs-capture driver is separate from the author preview worker.
    # Lower only its EEVEE sample quality; all validation thresholds and view coverage stay fixed.
    if any(Path(arg).name == "_rvc_driver.py" for arg in argv):
        command.extend(("--env", "LR_ACCEPTANCE_RENDER_FAST=1"))
    for directory in sorted(temp_dirs):
        command.extend(("--mount", f"type=bind,source={directory},target=/hosttmp/{directory.name}"))
    command.extend(("--workdir", workdir, IMAGE, "blender", *args))
    if (env or {}).get("LR_RESTART_ROOT"):
        if run_root != Path(env["LR_RESTART_ROOT"]).resolve() or temp_dirs:
            raise ValueError("Blender writes must stay in the private restart root")
        # Nested read-only mounts protect inputs even through /run aliases.
        for rel in ("output/office_room/scene_init", "output/office_room/capture",
                    "output/office_room/.litereality", "output/office_room/.reliability", "evidence"):
            path = run_root / rel
            if path.is_dir():
                index = command.index("--workdir")
                command[index:index] = ["--mount", f"type=bind,source={path},target=/run/{rel},readonly"]
    return command


def main() -> int:
    run_root = Path(os.environ["LR_BLENDER_RUN_ROOT"])
    upstream_root = Path(os.environ["LR_BLENDER_UPSTREAM_ROOT"])
    from native_render import check_installation, configure, relay, session
    backend = configure()
    command = build_command(sys.argv[1:], Path.cwd(), run_root, upstream_root, dict(os.environ))
    if backend == "native" and any(
        Path(arg).name in {"_blender_frames.py", "_rvc_driver.py"} for arg in sys.argv[1:]
    ):
        check_installation(upstream_root)
        position = command.index("blender") + 1
        command[position:position] = ["--python-exit-code", "17"]
        if directory := os.environ.get("LR_RENDER_SESSION"):
            return relay(command, Path(directory))
        with session() as root:
            return relay(command, root)
    return subprocess.call(command)


if __name__ == "__main__":
    raise SystemExit(main())
