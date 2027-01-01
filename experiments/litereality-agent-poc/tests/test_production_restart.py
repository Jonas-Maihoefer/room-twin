"""Offline checks for the production adapter and the supervised restart boundary."""
import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

import preview_identity
import procedural_checkpoint as procedural
import reliability
from docker_blender_proxy import build_command
from restart_guard import guard
from spatial_fidelity.core import _canonical_hash, from_room_layout, from_shell
from stage_capture import observe


def test_relocated_procedural_dependencies(tmp_path):
    root = tmp_path / "source"
    location = Path("reconstructed_objs/Table0")
    directory = root / location
    ref = Path("object_init/object_refs/Room/Table0/reference_1024.png")
    source = Path("object_init/input/scene_data/Room/objects.pkl")
    route = Path("object_init/routing/routing_manifest.json")
    for path in (root / ref, root / source, directory / "Table0.glb", directory / "object.py",
                 directory / "object.md", directory / "previews/a.png", directory / "previews/b.png"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
    (root / route).parent.mkdir()
    row = dict(name="Table0", category="table", route="procedural", reference=str(root / ref))
    (root / route).write_text(json.dumps({"scans": {"Room": [row]}}))
    procedural.publish_checkpoint(directory, root / ref)
    moved = tmp_path / "other"
    root.rename(moved)
    assert procedural.checkpoint_current(moved / location, moved / ref)
    for dependency in (ref, source, location / "object.py", location / "Table0.glb"):
        (moved / dependency).write_bytes(b"changed")
        assert not procedural.checkpoint_current(moved / location, moved / ref)
        (moved / dependency).write_bytes(b"fixture")
    (moved / route).write_text(json.dumps({"scans": {"Room": [row, row]}}))
    assert not procedural.checkpoint_current(moved / location, moved / ref)
    with pytest.raises(ValueError):
        procedural.routed_reference(moved, "Room", "Table0", "../other.png")


def test_preview_reuse_and_stale_mesh(tmp_path):
    obj = tmp_path / "obj"
    obj.mkdir()
    glb = tmp_path / "Table.glb"
    glb.write_bytes(b"mesh")
    recipe = obj / "object.py"
    recipe.write_bytes(b"first")

    def key():
        return preview_identity.inputs(obj, obj, "Table", False, "blender")

    preview_identity.save(glb, key())
    assert preview_identity.current(glb, key())
    recipe.write_bytes(b"second")
    assert not preview_identity.current(glb, key())
    recipe.write_bytes(b"first")
    glb.write_bytes(b"stale")
    assert not preview_identity.current(glb, key())


@pytest.mark.parametrize("names", [["Table", "table"], [".."], ["a/b"], ["C:other"], ["a\\b"]])
def test_bad_asset_names(names):
    with pytest.raises(ValueError):
        preview_identity.validate_assets([{"object": name} for name in names])


def test_ambiguous_manifest():
    result = from_room_layout({"objects": []}, manifest={"assets": [
        {"glb": "a/shared.glb"}, {"glb": "b/shared.glb"}]})
    assert any(item["code"] == "duplicate_asset_mapping" for item in result["diagnostics"])


def test_preserve_rejected_proposal_and_delta(tmp_path, monkeypatch):
    room = tmp_path / "realism_authoring/room"
    room.mkdir(parents=True)
    shell = {"objects": {"Table0": {"category": "table", "center": [1, 1, .5],
              "size": [1, 1, 1], "yaw": 0}}, "walls": {}, "openings": {},
             "floor": {"verts": [[0, 0, 0], [4, 0, 0], [4, 3, 0], [0, 3, 0]]},
             "floor_z": 0, "ceiling_z": 2.5}
    ref = {"schema": "room-twin-spatial-baseline/v1", "reference_type": "validated-reconciled-layout",
           "geometry": from_shell(shell)}
    ref["baseline_fingerprint"] = _canonical_hash(ref)
    baseline = tmp_path / ".litereality/reconciled_layout.json"
    baseline.parent.mkdir()
    baseline.write_text(json.dumps(ref))
    monkeypatch.setenv("LR_OBSERVE_SCENE", str(tmp_path))
    monkeypatch.setenv("LR_OBSERVE_ATTEMPT", uuid.uuid4().hex)
    recipe = room / "Room.py"
    for i, stage in enumerate(("author.init", "review.rejected", "repair.output")):
        shell["objects"]["Table0"]["center"][0] = 2 if i == 1 else 1
        recipe.write_text("SHELL = " + repr(shell))
        observe(stage, room, candidate=f"attempt-{i}", decision={"accepted": False})
    events = sorted(tmp_path.glob(".reliability/spatial/*/*/event.json"))
    assert len(events) == 3
    rejected = json.loads(events[1].read_text())
    assert not rejected["errors"]
    blob = rejected["artifacts"]["realism_authoring/room/Room.py"]["blob"]
    assert (tmp_path / blob).read_text() != recipe.read_text()
    for path, key in zip(events[1:], ("new", "resolved")):
        assert json.loads(path.with_name("recipe.json").read_text())["blocker_changes"][key]
    assert not (tmp_path / ".reliability/accepted.json").exists()
    recipe.write_text("not a literal")
    observe("failed", room)
    assert json.loads(max(tmp_path.glob(".reliability/spatial/*/*/event.json")).read_text())["errors"]


def test_candidate_parent_and_seed_identity(tmp_path):
    room = tmp_path / "realism_authoring/room"
    room.mkdir(parents=True)
    (room / "Room.py").write_text("first")
    (room / "texture.png").write_bytes(b"data")
    (tmp_path / "scene.json").write_text("{}")
    state = tmp_path / ".litereality/reconciled_layout.json"
    state.parent.mkdir()
    state.write_text("original")
    reliability.capture_candidate(tmp_path, [room], stage="materials", candidate_id="first")
    reliability.capture_candidate(tmp_path, [room], stage="materials", candidate_id="second", parent="first")
    script = ("from reliability import restore_candidate; from pathlib import Path; "
              "import sys; restore_candidate(Path(sys.argv[1]), 'second', dry_run=False)")
    (room / "Room.py").write_text("mutated")
    subprocess.run([sys.executable, "-c", script, str(tmp_path)], check=True,
                   cwd=Path(__file__).resolve().parents[1])
    assert (room / "Room.py").read_text() == "first"
    state.write_text("changed")
    plan = reliability.recovery_plan(tmp_path, "author-review", "second")
    assert not plan["safe_to_run"] and any("baseline" in error for error in plan["missing_evidence"])
    parent = tmp_path / ".reliability/candidates/first/manifest.json"
    body = json.loads(parent.read_text())
    body["iteration"] += 1
    parent.write_text(json.dumps(body))
    with pytest.raises(reliability.RecoveryError, match="lineage"):
        reliability.verify_candidate(tmp_path, "second")


def test_private_mounts_and_linked_scene(tmp_path):
    scene = tmp_path / "output/office_room"
    capture = scene / "capture/office_room"
    capture.mkdir(parents=True)
    (scene / "scene_init").mkdir()
    command = build_command([], scene, tmp_path, tmp_path.parent / "upstream",
                            {"LR_RESTART_ROOT": str(tmp_path), "LR_BLENDER_SCAN_ROOT": str(capture)})
    assert any("target=/run/output/office_room/scene_init,readonly" in arg for arg in command)
    with pytest.raises(ValueError):
        build_command([], scene, tmp_path, tmp_path.parent / "upstream", {"LR_RESTART_ROOT": str(scene)})
    source = tmp_path / "seed"
    source.write_text("read only")
    (scene / "linked").hardlink_to(source)
    with pytest.raises(ValueError, match="Linked"):
        guard(scene, tmp_path, capture)
    assert source.read_text() == "read only"


def test_colocated_preview_inputs(tmp_path):
    (tmp_path / "object.py").write_text("# recipe")
    output = tmp_path / "Desk.glb"
    staged = tmp_path / "stage/Desk.glb"
    staged.parent.mkdir()
    other = tmp_path / "dependency/Desk.glb"
    other.parent.mkdir()
    other.write_bytes(b"texture source")

    def key(candidate=None):
        return preview_identity.inputs(tmp_path, tmp_path, "Desk", True, "blender",
                                       output=output, candidate=candidate)

    original = key()
    staged.write_bytes(b"geometry")
    assert key(staged) == original
    staged.replace(output)
    preview_identity.save(output, original)
    assert preview_identity.current(output, key())
    other.write_bytes(b"changed")
    assert not preview_identity.current(output, key())
