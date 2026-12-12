"""Docker-backed execution for agent-authored Python and Blender scripts.

Only the selected workspace is writable. Read roots are mounted separately and read-only;
the container receives no host environment, Docker socket, or network access.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
import shlex
import tempfile
import uuid
from pathlib import Path

from langchain_core.tools import tool

from .sandbox import PathPolicy, echter_pfad, liegt_in

DEFAULT_IMAGE = "room-twin/litereality-exec:blender-4.2.3"
MAX_OUTPUT = 14_000
MAX_TIMEOUT = 900


class ExecutionError(RuntimeError):
    pass


class DockerExecution:
    def __init__(self, policy: PathPolicy, read_roots=(), *, image=None, docker=None):
        self.policy = policy
        self._temporary_input_dirs: list[tempfile.TemporaryDirectory] = []
        self._input_roots: list[tuple[Path, Path, str | None]] = []
        for root in (echter_pfad(p) for p in read_roots):
            if root.is_file():
                # Docker Desktop's Windows 9p bind mounts can expose a single host file as an
                # unreadable mount (EIO). Stage that one authorized file in its own directory,
                # then mount the directory read-only. Never mount its broader source parent.
                temporary = tempfile.TemporaryDirectory(prefix="lr-agent-input-")
                self._temporary_input_dirs.append(temporary)
                staged_dir = Path(temporary.name)
                shutil.copy2(root, staged_dir / root.name)
                self._input_roots.append((root, staged_dir, root.name))
            else:
                self._input_roots.append((root, root, None))
        self.image = image or os.environ.get("LR_EXECUTION_IMAGE", DEFAULT_IMAGE)
        self.docker = docker or shutil.which("docker") or "docker"

    def close(self):
        """Remove private staged copies of file-only read roots after the agent session."""
        while self._temporary_input_dirs:
            self._temporary_input_dirs.pop().cleanup()

    @property
    def path_aliases(self):
        aliases = [("/workspace", self.policy.cwd)]
        for index, (original, _mounted, filename) in enumerate(self._input_roots):
            target = f"/inputs/{index}"
            aliases.append((f"{target}/{filename}", original) if filename else (target, original))
        return aliases

    def _mounts(self):
        mounts = [(self.policy.cwd, "/workspace", "rw")]
        seen = {self.policy.cwd}
        for _original, root, _filename in self._input_roots:
            if root in seen or liegt_in(root, self.policy.cwd):
                continue
            seen.add(root)
            mounts.append((root, f"/inputs/{len(mounts) - 1}", "ro"))
        return mounts

    def translate_path(self, path: str | Path) -> str:
        """Translate an authorized host path to the matching container mount path."""
        host = self.policy.readable(path)
        if liegt_in(host, self.policy.cwd):
            suffix = host.relative_to(self.policy.cwd).as_posix()
            return "/workspace" if suffix == "." else f"/workspace/{suffix}"
        for index, (original, _mounted, filename) in enumerate(self._input_roots):
            if filename and host == original:
                return f"/inputs/{index}/{filename}"
            if not filename and liegt_in(host, original):
                suffix = host.relative_to(original).as_posix()
                return f"/inputs/{index}" if suffix == "." else f"/inputs/{index}/{suffix}"
        raise ExecutionError(f"Path is not mounted in the execution container: {path}")

    def rewrite_prompt(self, prompt: str) -> str:
        # Match either Windows separator at every level, including paths quoted by another tool.
        roots = [(self.policy.cwd, "/workspace")]
        roots.extend(
            (original, f"/inputs/{index}/{filename}" if filename else f"/inputs/{index}")
            for index, (original, _mounted, filename) in enumerate(self._input_roots)
        )
        for root, target in sorted(roots, key=lambda x: len(str(x[0])), reverse=True):
            parts = str(root).replace("\\", "/").split("/")
            pattern = r"[\\/]".join(re.escape(part) for part in parts if part)
            prompt = re.sub(pattern, target, prompt, flags=re.IGNORECASE if os.name == "nt" else 0)
        # Normalize nested suffixes only after an authorized mount prefix was translated.
        prompt = re.sub(
            r"(?P<mount>/workspace|/inputs/\d+)[\\/]+(?P<suffix>[^\r\n\"'<>|]*)",
            lambda match: match.group("mount") + "/" + match.group("suffix").replace("\\", "/"),
            prompt,
        )
        return prompt

    def command_argv(self, name: str, container_cwd: str, command: str) -> list[str]:
        argv = [
            self.docker, "run", "--name", name, "--rm", "--init", "--network", "none",
            "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
            "--pids-limit=256", "--memory=6g", "--cpus=4", "--user=1000:1000",
            "--tmpfs", "/tmp:rw,noexec,nosuid,size=1g", "--workdir", container_cwd,
        ]
        for host, target, mode in self._mounts():
            mount = f"type=bind,source={host},target={target}"
            if mode == "ro":
                mount += ",readonly"
            argv.extend(["--mount", mount])
        argv.extend([self.image, "bash", "-lc", command])
        return argv

    async def execute(self, command: str, *, cwd="", timeout=120):
        if self.policy.read_only:
            raise ExecutionError("execution is disabled for read_only sessions")
        if not command.strip():
            raise ExecutionError("command must not be empty")
        workdir = self.policy.readable(cwd or self.policy.cwd)
        if not workdir.is_dir():
            raise ExecutionError(f"working directory is not a directory: {cwd}")
        container_cwd = self.translate_path(workdir)
        name = f"lr-agent-{uuid.uuid4().hex[:16]}"
        log_name = f"{name}.log"
        log_dir = self.policy.cwd / ".agent-logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = f"/workspace/.agent-logs/{log_name}"
        # Keep the complete output in the authorized job workspace. Send only a small, useful
        # excerpt to the model; the agent can inspect the log with Read when needed.
        wrapped = (
            f"{{\n{command}\n}} > {shlex.quote(log_path)} 2>&1; status=$?; "
            f"size=$(wc -c < {shlex.quote(log_path)}); "
            f"if [ \"$size\" -le 12000 ]; then cat {shlex.quote(log_path)}; "
            f"else head -c 5000 {shlex.quote(log_path)}; "
            f"printf '\\n\\n[... output compacted; full log: {log_path} ...]\\n\\n'; "
            f"grep -E -i 'error|warning|traceback|exception|fail|hard|violation|pass|complete' "
            f"{shlex.quote(log_path)} | head -n 30 | head -c 3000; "
            f"tail -c 5000 {shlex.quote(log_path)}; fi; "
            f"printf '\\n[exit status: %s; full log: {log_path}]\\n' \"$status\"; exit \"$status\""
        )
        argv = self.command_argv(name, container_cwd, wrapped)
        timeout = min(max(float(timeout), 1), MAX_TIMEOUT)
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(
                asyncio.gather(_read_bounded(proc.stdout), _read_bounded(proc.stderr)),
                timeout=timeout,
            )
            await asyncio.wait_for(proc.wait(), timeout=2)
        except asyncio.TimeoutError:
            if proc and proc.returncode is None:
                proc.kill()
                await proc.wait()
            await self._cleanup(name)
            raise ExecutionError(f"command timed out after {timeout:g}s") from None
        except asyncio.CancelledError:
            if proc and proc.returncode is None:
                proc.kill()
                await proc.wait()
            await self._cleanup(name)
            raise
        except OSError as exc:
            raise ExecutionError(f"Docker execution unavailable: {exc}") from exc
        out = stdout.decode("utf-8", errors="replace")
        err = stderr.decode("utf-8", errors="replace")
        if proc.returncode:
            raise ExecutionError(
                f"command exited {proc.returncode}\nstdout:\n{out}\nstderr:\n{err}"
            )
        return f"exit_code: {proc.returncode}\noutput:\n{out}{err}"

    async def _cleanup(self, name):
        try:
            proc = await asyncio.create_subprocess_exec(
                self.docker, "rm", "-f", name,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
            )
            await asyncio.wait_for(proc.wait(), timeout=10)
        except (OSError, asyncio.TimeoutError):
            pass


async def _read_bounded(stream):
    chunks = bytearray()
    truncated = False
    while True:
        chunk = await stream.read(8192)
        if not chunk:
            break
        remaining = MAX_OUTPUT - len(chunks)
        if remaining > 0:
            chunks.extend(chunk[:remaining])
        if len(chunk) > remaining:
            truncated = True
    if truncated:
        chunks.extend(b"\n[output truncated]")
    return bytes(chunks)


def make_execution_tool(execution: DockerExecution):
    @tool("Bash")
    async def bash(command: str, cwd: str = "", timeout: int = 120) -> str:
        """Run a command in the isolated Docker workspace. cwd must be within an authorized workspace or read root."""
        try:
            return await execution.execute(command, cwd=cwd, timeout=timeout)
        except Exception as exc:  # noqa: BLE001 - command failures must be visible to the model
            return f"Error: {type(exc).__name__}: {exc}"

    return bash
