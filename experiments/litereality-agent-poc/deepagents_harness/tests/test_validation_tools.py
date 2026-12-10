from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lr_deepagents.sandbox import PathPolicy
from lr_deepagents.validation_tools import make_validation_tools


@pytest.mark.asyncio
async def test_validation_tools_reject_paths_outside_the_authorized_workspace(tmp_path):
    workspace = tmp_path / "job"
    outside = tmp_path / "outside"
    workspace.mkdir()
    outside.mkdir()
    completeness, physics = make_validation_tools(PathPolicy(workspace))

    result = await completeness.ainvoke({"reference_image": str(outside / "reference.png"),
                                         "preview_images": [str(outside / "preview.png")]})
    assert result.startswith("Error:") and "outside" in result
    result = await physics.ainvoke({"glb_path": str(outside / "object.glb")})
    assert result.startswith("Error:") and "outside" in result
