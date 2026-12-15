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

from spatial_fidelity import pipeline
from spatial_fidelity.pipeline import checkpoint_current, gate_stage

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures"
BLENDER = os.environ.get("LR_BLENDER_BIN")
BLENDER_DOCKER = os.environ.get("LR_BLENDER_DOCKER") == "1"


def _blender_command(args: list[str], run_root: Path) -> list[str]:
    if BLENDER:
        return [BLENDER, *args]
    if BLENDER_DOCKER:
        from docker_blender_proxy import build_command

        return build_command(args, run_root, run_root, ROOT)
    raise RuntimeError("no Blender runner configured")


def _run_blender(args: list[str], run_root: Path) -> None:
    subprocess.run(_blender_command(args, run_root), check=True, capture_output=True, text=True)


@pytest.mark.skipif(not (BLENDER or BLENDER_DOCKER),
                    reason="set LR_BLENDER_BIN or LR_BLENDER_DOCKER=1 to run the offline Blender integration fixture")
def test_evaluated_blender_fixture_passes_strict_seed_then_detects_scene_move(tmp_path, monkeypatch):
    fixture = tmp_path / "built"
    fixture.mkdir()
    _run_blender(["-b", "--python", str(FIXTURES / "build_blender_room_fixture.py"), "--", str(fixture)], tmp_path)
    blend, layout, manifest = (fixture / name for name in ("Room.blend", "room_layout.json", "manifest.json"))
    evidence = fixture / "spatial_evidence.json"
    exporter = ROOT / "spatial_fidelity" / "blender_export.py"

    def export_evidence():
        _run_blender(["-b", str(blend), "--python", str(exporter), "--",
                      str(blend), str(layout), str(manifest), str(evidence)], tmp_path)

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
    # Model the real prerequisite boundary: State B is issued only from the accepted
    # upstream layout artifacts after both upstream checks pass.
    scene_data = pipeline._layout_scene_data(scene)
    scene_data.mkdir(parents=True)
    shell = pipeline._literal_shell(room_dir / "Room.py")
    (scene_data / "layout_shell.json").write_text(json.dumps(shell), encoding="utf-8")
    for name in ("objects.extracted.pkl", "objects.pre_layout.pkl", "objects.pkl",
                 "layout_baseline.json", "layout_validation.json"):
        (scene_data / name).write_bytes(("fixture:" + name).encode())
    (scene_data / "layout_report.json").write_text(json.dumps({"agent_calls": 0}), encoding="utf-8")
    monkeypatch.setattr(pipeline, "_upstream_layout_checkpoint_current", lambda _path: True)
    monkeypatch.setattr(pipeline, "_inspect_upstream_layout", lambda _path: {"passed": True})
    assert gate_stage(context, "ingest")["passed"]
    record = gate_stage(context, "seed")
    assert record["passed"] and record["report"]["compiled_scene"]["passed"]
    assert record["report"]["compiled_scene"]["verification_coverage"] == "complete"
    assert record["report"]["compiled_scene"]["checked_counts"] == {
        "objects": 1, "walls": 1, "openings": 1, "floors": 0,
    }
    assert not any(item["entity_id"] == "Door_Leaf"
                   for item in record["report"]["compiled_scene"]["warnings"])
    assert any(item.get("kind") == "floor" for item in record["report"]["compiled_scene"]["measurements"])
    assert checkpoint_current(context, "seed")
    compiled = json.loads(evidence.read_text(encoding="utf-8"))["snapshot"]
    assert compiled["openings"]["Door0"]["parent_wall"] == "Wall0"
    assert compiled["openings"]["Door0"]["cutout_validation"]["passed"]
    assert compiled["walls"]["Wall0"]["dimensions"] == pytest.approx([4, 0.1, 2.5])
    assert abs(compiled["ceiling_elevation"] - 2.45) <= 0.005

    _run_blender(["-b", str(preview / "Room.blend"), "--python",
                  str(FIXTURES / "mutate_blender_room_fixture.py"), "--", "move_table"], tmp_path)
    _run_blender(["-b", str(preview / "Room.blend"), "--python", str(exporter), "--",
                  str(preview / "Room.blend"), str(preview / "room_layout.json"),
                  str(preview / "manifest.json"), str(preview / "spatial_evidence.json")], tmp_path)
    with pytest.raises(RuntimeError, match="Spatial fidelity gate rejected seed"):
        gate_stage(context, "seed")
    attestation = json.loads((scene / ".litereality/spatial_fidelity/seed.json").read_text(encoding="utf-8"))
    assert any(item["code"] == "horizontal_displacement"
               for item in attestation["report"]["compiled_scene"]["blocking_violations"])
    assert not checkpoint_current(context, "seed")

    _run_blender(["-b", str(preview / "Room.blend"), "--python",
                  str(FIXTURES / "mutate_blender_room_fixture.py"), "--", "move_aperture"], tmp_path)
    _run_blender(["-b", str(preview / "Room.blend"), "--python", str(exporter), "--",
                  str(preview / "Room.blend"), str(preview / "room_layout.json"),
                  str(preview / "manifest.json"), str(preview / "spatial_evidence.json")], tmp_path)
    with pytest.raises(RuntimeError, match="Spatial fidelity gate rejected seed"):
        gate_stage(context, "seed")
    attestation = json.loads((scene / ".litereality/spatial_fidelity/seed.json").read_text(encoding="utf-8"))
    codes = {item["code"] for item in attestation["report"]["compiled_scene"]["blocking_violations"]}
    assert {"opening_cutout_blocked", "horizontal_displacement", "opening_wall_offset_changed"} <= codes

    # Rebuild a clean fixture so the following mutation proves the wall mesh check itself.
    _run_blender(["-b", "--python", str(FIXTURES / "build_blender_room_fixture.py"), "--", str(fixture)], tmp_path)
    shutil.copy2(fixture / "Room.blend", preview / "Room.blend")

    _run_blender(["-b", str(preview / "Room.blend"), "--python",
                  str(FIXTURES / "mutate_blender_room_fixture.py"), "--", "fill_door_cutout"], tmp_path)
    _run_blender(["-b", str(preview / "Room.blend"), "--python", str(exporter), "--",
                  str(preview / "Room.blend"), str(preview / "room_layout.json"),
                  str(preview / "manifest.json"), str(preview / "spatial_evidence.json")], tmp_path)
    with pytest.raises(RuntimeError, match="Spatial fidelity gate rejected seed"):
        gate_stage(context, "seed")
    attestation = json.loads((scene / ".litereality/spatial_fidelity/seed.json").read_text(encoding="utf-8"))
    assert any(item["code"] == "opening_cutout_blocked"
               for item in attestation["report"]["compiled_scene"]["blocking_violations"])
