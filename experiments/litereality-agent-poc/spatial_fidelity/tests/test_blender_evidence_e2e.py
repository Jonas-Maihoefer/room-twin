"""Offline Blender integration fixture for the actual strict seed gate.

Set LR_BLENDER_BIN to a local Blender executable to enable this test. It needs no model
service, network access, TRELLIS assets, or inference credentials.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from spatial_fidelity.pipeline import checkpoint_current, gate_stage

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures"
BLENDER = os.environ.get("LR_BLENDER_BIN")


@pytest.mark.skipif(not BLENDER, reason="set LR_BLENDER_BIN to run the offline Blender integration fixture")
def test_evaluated_blender_fixture_passes_strict_seed_then_detects_scene_move(tmp_path):
    fixture = tmp_path / "built"
    fixture.mkdir()
    subprocess.run([BLENDER, "-b", "--python", str(FIXTURES / "build_blender_room_fixture.py"), "--", str(fixture)],
                   check=True, capture_output=True, text=True)
    blend, layout, manifest = (fixture / name for name in ("Room.blend", "room_layout.json", "manifest.json"))
    evidence = fixture / "spatial_evidence.json"
    exporter = ROOT / "spatial_fidelity" / "blender_export.py"

    def export_evidence():
        subprocess.run([BLENDER, "-b", str(blend), "--python", str(exporter), "--",
                        str(blend), str(layout), str(manifest), str(evidence)],
                       check=True, capture_output=True, text=True)

    export_evidence()
    scene = tmp_path / "scene"
    room_dir = scene / "scene_init/scene_stage/room_init/room"
    preview = scene / "scene_init/scene_stage/room_init/room_preview"
    room_dir.mkdir(parents=True)
    preview.mkdir(parents=True)
    shutil.copy2(fixture / "room/Room.py", room_dir / "Room.py")
    for path in (blend, layout, manifest, evidence):
        shutil.copy2(path, preview / path.name)
    context = SimpleNamespace(scene_dir=scene, capture_dir=fixture / "source",
                              state_path=scene / ".litereality/pipeline.json", environment={})
    record = gate_stage(context, "seed")
    assert record["passed"] and record["report"]["compiled_scene"]["passed"]
    assert record["report"]["compiled_scene"]["checked_counts"] == {
        "objects": 1, "walls": 1, "openings": 1, "floors": 1,
    }
    assert checkpoint_current(context, "seed")

    subprocess.run([BLENDER, "-b", str(preview / "Room.blend"), "--python",
                    str(FIXTURES / "mutate_blender_room_fixture.py"), "--", "move_table"],
                   check=True, capture_output=True, text=True)
    subprocess.run([BLENDER, "-b", str(preview / "Room.blend"), "--python", str(exporter), "--",
                    str(preview / "Room.blend"), str(preview / "room_layout.json"),
                    str(preview / "manifest.json"), str(preview / "spatial_evidence.json")],
                   check=True, capture_output=True, text=True)
    with pytest.raises(RuntimeError, match="Spatial fidelity gate rejected seed"):
        gate_stage(context, "seed")
    attestation = json.loads((scene / ".litereality/spatial_fidelity/seed.json").read_text(encoding="utf-8"))
    assert any(item["code"] == "horizontal_displacement"
               for item in attestation["report"]["compiled_scene"]["blocking_violations"])
    assert not checkpoint_current(context, "seed")
