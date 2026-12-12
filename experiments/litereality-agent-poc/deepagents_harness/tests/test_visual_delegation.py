from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lr_deepagents.file_tools import make_file_tools
from lr_deepagents.sandbox import PathPolicy


@pytest.mark.asyncio
async def test_read_never_returns_raw_image_and_qwen_receives_authorized_paths(tmp_path, monkeypatch):
    image = tmp_path / "scan.png"
    image.write_bytes(b"not decoded by the coding model")
    policy = PathPolicy(tmp_path, read_roots=())
    tools = {tool.name: tool for tool in make_file_tools(policy)}

    read_result = tools["Read"].invoke({"file_path": str(image)})
    assert "analyze_images" in read_result
    assert "base64" not in read_result.lower() and "not decoded" not in read_result

    captured = {}
    fake_vlm = ModuleType("litereality_agent.models.gateway_vlm")
    fake_vlm.vlm = SimpleNamespace(ask=lambda alias, parts, **kwargs: (
        captured.update(alias=alias, parts=parts, options=kwargs) or "Qwen findings"
    ))
    monkeypatch.setitem(sys.modules, "litereality_agent.models.gateway_vlm", fake_vlm)
    result = await tools["analyze_images"].ainvoke({
        "image_paths": [str(image)], "question": "What is visible?", "labels": ["scan A"]
    })
    assert result == "Qwen findings"
    assert captured["alias"] == "vision"
    assert captured["parts"][0] == "IMAGE 1 — scan A"
    assert captured["parts"][1] == image.resolve()


@pytest.mark.asyncio
async def test_visual_tool_enforces_path_policy(tmp_path):
    outside = tmp_path.parent / "outside.png"
    outside.write_bytes(b"x")
    tools = {tool.name: tool for tool in make_file_tools(PathPolicy(tmp_path))}
    result = await tools["analyze_images"].ainvoke({
        "image_paths": [str(outside)], "question": "inspect"
    })
    assert result.startswith("BLOCKED:")
    assert "policy boundary, not a transient failure" in result
