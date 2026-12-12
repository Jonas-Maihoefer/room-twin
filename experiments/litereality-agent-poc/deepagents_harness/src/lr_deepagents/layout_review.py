"""Deep Agents layout review with Qwen-only image inspection."""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from deepagents import create_deep_agent

from .file_tools import make_file_tools
from .model_factory import make_model
from .sandbox import PathPolicy


def review_layout(prompt: str, image_paths: list[str], *, read_root: str | Path,
                  timeout_seconds: float = 240) -> str:
    """Ask DeepSeek to review one layout issue after a Qwen visual check.

    The agent can only call the existing, sandboxed ``analyze_images`` tool. It cannot run
    commands or edit the scene; the upstream geometry solver validates any returned proposal.
    """
    root = Path(read_root).resolve()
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
            "findings. Return only the requested JSON object with no explanation outside it. "
            "Prefer action none when the evidence does not justify a bounded correction."
        ),
    )

    async def invoke() -> str:
        findings = await asyncio.wait_for(
            vision_tools[0].ainvoke({
                "image_paths": image_paths,
                "question": (
                    "Inspect the room photographs and report only visual facts relevant to the "
                    "target object's likely placement, contact with nearby objects or walls, "
                    "and whether the measured box appears plausible. Do not propose coordinates."
                ),
                "labels": [Path(path).name for path in image_paths],
                "json_mode": False,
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
        bounded_prompt = (
            reviewer_prompt[:12000]
            + "\n\nQwen visual findings (evidence only):\n"
            + str(findings)[:4000]
        )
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
