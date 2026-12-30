"""Explicit selection requires a pinned, installed offline adapter on PYTHONPATH."""

import hashlib
import json

import pytest
from litereality_agent.pipeline.scene_init.layout import stage


@pytest.mark.parametrize(
    "file", ["objects.pkl", "walls.pkl", "wall_holes.pkl", "floor.pkl"]
)
def test_layout_reuse(tmp_path, file):
    for name in (
        "objects.pkl",
        "objects.extracted.pkl",
        "objects.pre_layout.pkl",
        "walls.pkl",
        "wall_holes.pkl",
        "floor.pkl",
        "layout_shell.json",
    ):
        (tmp_path / name).write_bytes(b"{}")
    key = hashlib.sha256(b"{}\nroom-twin-layout-floor-top-v1").hexdigest()
    (tmp_path / "layout_baseline.json").write_text(
        json.dumps({"source_key": key, "shell": {}})
    )
    report = {}
    stage._record_layout_checkpoint(tmp_path, report)
    (tmp_path / "layout_report.json").write_text(json.dumps(report))
    assert stage.layout_checkpoint_current(tmp_path)
    (tmp_path / file).write_bytes(b"changed")
    assert not stage.layout_checkpoint_current(tmp_path), file
