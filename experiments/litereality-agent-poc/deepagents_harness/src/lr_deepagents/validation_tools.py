"""Narrow trusted validation tools that call the pinned upstream checks on the host.

Agent-authored commands stay inside the offline Docker container. These two tools expose only
fixed validation operations over paths authorized by the session PathPolicy.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

from langchain_core.tools import tool

from .sandbox import PathDenied, PathPolicy

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


def make_validation_tools(policy: PathPolicy) -> list:
    def checked_images(reference_image: str, preview_images: list[str]) -> tuple[Path, list[Path]]:
        if not preview_images:
            raise ValueError("provide at least one rendered preview")
        ref = policy.readable(reference_image)
        previews = [policy.readable(path) for path in preview_images]
        paths = [ref, *previews]
        if any(not p.is_file() or p.suffix.lower() not in IMAGE_EXTENSIONS for p in paths):
            raise ValueError("reference and preview paths must be existing authorized image files")
        return ref, previews

    @tool("check_completeness")
    async def check_completeness(reference_image: str, preview_images: list[str]) -> str:
        """Run the pinned upstream visual completeness check on an authorized reference and previews."""
        try:
            ref, previews = checked_images(reference_image, preview_images)
            import litereality_agent

            root = Path(litereality_agent.__file__).resolve().parent
            script = (root / "models" / "object_generation" / "articulated-glb-agent" / ".claude"
                      / "skills" / "image-to-articulated-glb" / "scripts" / "completeness_check.py")
            spec = importlib.util.spec_from_file_location("lr_upstream_completeness_check", script)
            if spec is None or spec.loader is None:
                raise RuntimeError(f"pinned completeness checker is unavailable: {script}")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            report = await asyncio.to_thread(module.check, ref, previews)
            if (not isinstance(report, dict) or type(report.get("pass")) is not bool
                    or not isinstance(report.get("missing"), list) or report.get("error")):
                return "Error: upstream completeness check did not return a valid result: " + json.dumps(
                    report, ensure_ascii=False, default=str
                )
            return json.dumps(report, ensure_ascii=False, separators=(",", ":"))
        except Exception as exc:  # noqa: BLE001
            return f"Error: completeness check failed: {type(exc).__name__}: {exc}"

    @tool("check_physics")
    async def check_physics(glb_path: str) -> str:
        """Run the pinned upstream `sim check` gate on an authorized GLB, outside offline Docker."""
        try:
            glb = policy.readable(glb_path)
            if not glb.is_file() or glb.suffix.lower() != ".glb":
                raise ValueError("glb_path must be an existing authorized .glb")
            log_dir = policy.writable(glb.parent / "sim")
            log_dir.mkdir(parents=True, exist_ok=True)
            log_path = log_dir / "physics-check.log"
            env_names = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE",
                         "APPDATA", "LOCALAPPDATA", "PYTHONPATH", "PYTHONHOME")
            child_env = {key: os.environ[key] for key in env_names if os.environ.get(key)}
            proc = await asyncio.to_thread(
                subprocess.run,
                [sys.executable, "-m", "litereality_agent.models.object_generation.sim", "check", str(glb)],
                cwd=str(glb.parent), env=child_env, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True, timeout=240, check=False,
            )
            full = proc.stdout or ""
            log_path.write_text(full, encoding="utf-8")
            report_path = glb.parent / "sim" / f"{glb.stem}.sim_check.json"
            report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else None
            if proc.returncode != 0 or not isinstance(report, dict) or report.get("pass") is not True:
                excerpt = full[:4000] + ("\n[see full authorized log]" if len(full) > 4000 else "")
                return json.dumps({"pass": False, "exit_code": proc.returncode,
                                   "report": report, "log": str(log_path), "output": excerpt},
                                  ensure_ascii=False)
            return json.dumps({"pass": True, "exit_code": 0, "report": report,
                               "log": str(log_path)}, ensure_ascii=False, separators=(",", ":"))
        except asyncio.TimeoutError:
            return "Error: upstream physics check timed out after 240 seconds"
        except Exception as exc:  # noqa: BLE001
            return f"Error: upstream physics check failed: {type(exc).__name__}: {exc}"

    return [check_completeness, check_physics]
