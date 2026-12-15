from __future__ import annotations

import sys
import types
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lr_deepagents.file_tools import make_file_tools
from lr_deepagents.sandbox import PathPolicy


def test_read_is_progressive_and_reports_next_range(tmp_path):
    target = tmp_path / "helper.py"
    target.write_text("".join(f"line {i}\n" for i in range(1, 251)))
    read = next(tool for tool in make_file_tools(PathPolicy(tmp_path)) if tool.name == "Read")

    result = read.invoke({"file_path": str(target)})

    assert "line 1" in result and "line 200" in result and "line 201\n" not in result
    assert "showing lines 1-200 of 250" in result and "offset=201" in result


def test_read_can_explicitly_return_a_full_file(tmp_path):
    target = tmp_path / "helper.py"
    target.write_text("".join(f"line {i}\n" for i in range(1, 251)))
    read = next(tool for tool in make_file_tools(PathPolicy(tmp_path)) if tool.name == "Read")

    result = read.invoke({"file_path": str(target), "limit": -1})

    assert "line 250" in result and "showing lines" not in result


def test_sandbox_path_denials_are_nonfatal_and_keep_write_boundary(tmp_path):
    room = tmp_path / "room"
    sibling = tmp_path / "private"
    room.mkdir()
    sibling.mkdir()
    outside = sibling / "private.txt"
    outside.write_text("secret", encoding="utf-8")
    tools = make_file_tools(PathPolicy(room))
    read = next(tool for tool in tools if tool.name == "Read")
    write = next(tool for tool in tools if tool.name == "Write")
    ls = next(tool for tool in tools if tool.name == "ls")

    blocked_read = read.invoke({"file_path": str(outside)})
    blocked_write = write.invoke({"file_path": str(outside), "content": "changed"})
    blocked_ls = ls.invoke({"path": str(sibling)})

    assert blocked_read.startswith("BLOCKED:") and "Do not retry" in blocked_read
    assert blocked_write.startswith("BLOCKED:") and "read-only" in blocked_write
    assert blocked_ls.startswith("BLOCKED:")
    assert outside.read_text(encoding="utf-8") == "secret"


def test_missing_in_scope_path_is_a_recoverable_lookup_miss(tmp_path):
    tools = make_file_tools(PathPolicy(tmp_path))
    read = next(tool for tool in tools if tool.name == "Read")
    ls = next(tool for tool in tools if tool.name == "ls")

    missing_file = read.invoke({"file_path": "missing.md"})
    missing_folder = ls.invoke({"path": "output"})

    assert missing_file.startswith("NOT_FOUND:") and "Do not retry" in missing_file
    assert missing_folder.startswith("NOT_FOUND:") and "ls ." in missing_folder


def test_write_preserves_large_room_recipe_against_placeholder_rewrite(tmp_path):
    room = tmp_path / "room"
    room.mkdir()
    target = room / "Room.py"
    original = "class RoomScene:\n" + ("    pass\n" * 5000)
    target.write_text(original, encoding="utf-8")
    write = next(tool for tool in make_file_tools(PathPolicy(room)) if tool.name == "Write")

    result = write.invoke({"file_path": "Room.py", "content": "PLACEHOLDER"})

    assert result.startswith("Error: refusing to replace")
    assert target.read_text(encoding="utf-8") == original


def test_room_recipe_edit_rejects_truncation_and_keeps_source(tmp_path):
    room = tmp_path / "room"
    room.mkdir()
    target = room / "Room.py"
    original = "class RoomScene:\n" + ("    pass\n" * 5000)
    target.write_text(original, encoding="utf-8")
    edit = next(tool for tool in make_file_tools(PathPolicy(room)) if tool.name == "Edit")

    result = edit.invoke({
        "file_path": "Room.py",
        "old_string": original,
        "new_string": "PLACEHOLDER",
    })

    assert result.startswith("Error: refusing to replace")
    assert target.read_text(encoding="utf-8") == original


async def test_vision_analysis_checkpoint_survives_tool_rebuild_and_validates_image(tmp_path, monkeypatch):
    from lr_deepagents.file_tools import make_file_tools

    image = tmp_path / "reference.jpg"
    image.write_bytes(b"first image bytes")
    cache = tmp_path / "vision-cache.json"
    monkeypatch.setenv("LR_VISION_CACHE", str(cache))
    calls = []

    class Vision:
        def ask(self, *args, **kwargs):
            calls.append((args, kwargs))
            return "visible: pale tiled floor"

    module = types.ModuleType("litereality_agent.models.gateway_vlm")
    module.vlm = Vision()
    monkeypatch.setitem(sys.modules, "litereality_agent.models.gateway_vlm", module)
    policy = PathPolicy(tmp_path)
    analysis = next(t for t in make_file_tools(policy) if t.name == "analyze_images")
    request = {"image_paths": [str(image)], "question": "Describe the floor", "labels": ["floor"], "json_mode": False}

    assert await analysis.ainvoke(request) == "visible: pale tiled floor"
    # A new tool instance models a process restart; the exact operation is reused from disk.
    analysis_after_restart = next(t for t in make_file_tools(policy) if t.name == "analyze_images")
    assert await analysis_after_restart.ainvoke(request) == "visible: pale tiled floor"
    assert len(calls) == 1 and cache.is_file()
    image.write_bytes(b"changed image bytes")
    assert await analysis_after_restart.ainvoke(request) == "visible: pale tiled floor"
    assert len(calls) == 2


async def test_vision_analysis_bounds_image_size_and_cache_identity(tmp_path, monkeypatch):
    from PIL import Image

    image = tmp_path / "reference.jpg"
    Image.new("RGB", (2000, 1500), "white").save(image)
    cache = tmp_path / "vision-cache.json"
    monkeypatch.setenv("LR_VISION_CACHE", str(cache))
    calls = []

    class Vision:
        def ask(self, _role, parts, **kwargs):
            image_paths = [part for part in parts if isinstance(part, Path)]
            assert len(image_paths) == 1 and image_paths[0].is_file()
            with Image.open(image_paths[0]) as sent:
                calls.append((sent.size, kwargs["timeout"]))
            return "visible: desk edge and wall"

    module = types.ModuleType("litereality_agent.models.gateway_vlm")
    module.vlm = Vision()
    monkeypatch.setitem(sys.modules, "litereality_agent.models.gateway_vlm", module)
    analysis = next(tool for tool in make_file_tools(PathPolicy(tmp_path)) if tool.name == "analyze_images")
    request = {
        "image_paths": [str(image)], "question": "Describe the desk edge",
        "max_image_dimension": 1280,
    }

    assert await analysis.ainvoke(request) == "visible: desk edge and wall"
    assert calls == [((1280, 960), 360.0)]
    with Image.open(image) as original:
        assert original.size == (2000, 1500)
    # Identical requests are cached, but a different sent-image resolution is a new request.
    assert await analysis.ainvoke(request) == "visible: desk edge and wall"
    assert len(calls) == 1
    await analysis.ainvoke({**request, "timeout_seconds": 300, "max_image_dimension": 720})
    assert calls[-1] == ((720, 540), 300.0)
