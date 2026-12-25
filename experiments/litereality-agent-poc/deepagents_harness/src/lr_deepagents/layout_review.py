"""Deep Agents layout review with Qwen-only image inspection."""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

from deepagents import create_deep_agent

from .file_tools import make_file_tools
from .model_factory import make_model
from .sandbox import PathPolicy


def review_layout(prompt: str, image_paths: list[str], *, read_root: str | Path,
                  timeout_seconds: float = 300) -> str:
    """Ask DeepSeek to review one layout issue after a Qwen visual check.

    The agent can only call the existing, sandboxed ``analyze_images`` tool. It cannot run
    commands or edit the scene; the upstream geometry solver validates any returned proposal.
    """
    root = Path(read_root).resolve()
    review_images = list(image_paths)
    source_image_path = os.environ.get("LR_LAYOUT_SOURCE_EVIDENCE_IMAGE", "").strip()
    if source_image_path:
        source_image = Path(source_image_path).expanduser().resolve()
        if not source_image.is_file():
            raise FileNotFoundError(f"layout source evidence image does not exist: {source_image}")
        staged_image = root / "source-geometry-evidence.png"
        if source_image != staged_image:
            shutil.copyfile(source_image, staged_image)
        review_images.append(str(staged_image))
    policy = PathPolicy(cwd=root, read_roots=(root,), read_only=True)
    vision_tools = [tool for tool in make_file_tools(policy) if tool.name == "analyze_images"]
    if not vision_tools:
        raise RuntimeError("the Qwen analyze_images capability is unavailable")
    model = make_model(SimpleNamespace(role="layout", timeout_seconds=timeout_seconds), role="layout")
    agent = create_deep_agent(
        model=model,
        tools=[],
        system_prompt=(
            "You review one room layout issue. Use the supplied measurements and Qwen visual "
            "findings, including any supplemental source measurements. Keep the stated source "
            "fidelity bounds; do not treat evidence as permission to change them. Return only "
            "the requested JSON object with no explanation outside it. "
            "Prefer action none when the evidence does not justify a bounded correction."
        ),
    )

    async def invoke() -> str:
        findings = await asyncio.wait_for(
            vision_tools[0].ainvoke({
                "image_paths": review_images,
                "question": (
                    "Inspect the supplied room photographs and any supplemental geometry "
                    "evidence image. Distinguish photographed facts from plotted measurements, "
                    "proxies, and uncertainty. Report only facts relevant to the target object's "
                    "placement, contact with nearby objects or walls, and whether the measured "
                    "box appears plausible. Do not propose coordinates."
                ),
                "labels": [Path(path).name for path in review_images],
                "json_mode": False,
                "timeout_seconds": timeout_seconds,
                "max_image_dimension": 1280,
            }),
            timeout=timeout_seconds,
        )
        reviewer_prompt = prompt.replace(
            "READ THEM with the Read tool before answering — they are the evidence for\n"
            "whether the box actually bounds the thing it claims to.",
            "Use the Qwen image findings below as visual evidence for whether the box bounds "
            "the thing it claims to.",
        ).replace(
            'Read their member_images too, then use "split" to restore the original members.',
            'Use the supplied Qwen member-image findings, then use "split" to restore the original members.',
        )
        bounded_prompt = reviewer_prompt[:12000]
        evidence_path = os.environ.get("LR_LAYOUT_SOURCE_EVIDENCE", "").strip()
        if evidence_path:
            try:
                source_measurements = Path(evidence_path).read_text(encoding="utf-8")
            except OSError:
                source_measurements = ""
            if source_measurements:
                bounded_prompt += (
                    "\n\nSupplemental quantitative source measurements (evidence, not a proposed correction):\n"
                    + source_measurements[:10000]
                )
        bounded_prompt += "\n\nQwen visual findings (evidence only):\n" + str(findings)[:4000]
        result = await asyncio.wait_for(
            agent.ainvoke(
                {"messages": [{"role": "user", "content": bounded_prompt}]},
                config={"recursion_limit": 8},
            ),
            timeout=timeout_seconds,
        )
        messages = result.get("messages", []) if isinstance(result, dict) else []
        for message in reversed(messages):
            content = getattr(message, "content", "")
            if isinstance(content, str) and content.strip():
                return content.strip()
            if isinstance(content, list):
                text = "\n".join(
                    str(block.get("text", "")) for block in content
                    if isinstance(block, dict) and block.get("type") == "text"
                ).strip()
                if text:
                    return text
        return ""

    return asyncio.run(invoke())
