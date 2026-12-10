from __future__ import annotations

import sys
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
