"""Explicit offline integration checks for the installed production adapter."""

from copy import deepcopy
from importlib import import_module
import sys
import types
from hashlib import sha256
import json
from types import SimpleNamespace
import uuid

import pytest
from litereality_agent.pipeline.scene_init.layout import agent, converge, stage

from litereality_agent.pipeline.realism_authoring import author

from spatial_fidelity.core import _canonical_hash, from_shell


repair = import_module("litereality_agent.pipeline.scene_init.layout.repair")


def read(path):
    return json.loads(path.read_bytes())


@pytest.fixture
def shell(tmp_path, monkeypatch):
    room = dict(
        floor_z=0, ceiling_z=3,
        floor={"verts": [[0, 0, 0], [5, 0, 0], [5, 4, 0], [0, 4, 0]]},
        walls={}, openings={}, meta={"batch_dir": str(tmp_path)},
        objects={"Desk": dict(center=[2, 2, 0.5], size=[2, 1, 1], category="desk", yaw=0)},
    )
    ref = dict(schema="room-twin-spatial-baseline/v1",
               reference_type="validated-reconciled-layout", geometry=from_shell(room))
    ref["baseline_fingerprint"] = _canonical_hash(ref)
    path = tmp_path / ".litereality/reconciled_layout.json"
    path.parent.mkdir()
    path.write_text(json.dumps(ref))
    monkeypatch.setenv("LR_OBSERVE_SCENE", str(tmp_path))
    monkeypatch.setenv("LR_OBSERVE_ATTEMPT", uuid.uuid4().hex)
    return room


def events(root):
    return [(read(p)["stage"], p.parent)
            for p in sorted(root.glob(".reliability/spatial/*/*/event.json"))]


def test_layout_siblings(shell, tmp_path, monkeypatch):
    image = tmp_path / "references/Desk/rank1.jpg"
    image.parent.mkdir(parents=True)
    image.touch()
    proposals = iter([3, 12, -1])

    def apply(current, choices):
        trial = deepcopy(current)
        trial["objects"]["Desk"]["center"][0] = 2 + choices[0]["mm"] / 1000
        return trial, choices

    def check(room):
        # Offline collision oracle. Keep actual solve, branch selection and capture.
        mm = round((room["objects"]["Desk"]["center"][0] - 2) * 1000)
        if mm == -1:
            return []
        return [SimpleNamespace(object="Desk", other=None, severity="error",
                                magnitude={0: 2, 3: 1, 12: 3}[mm])]

    monkeypatch.setattr(converge, "check", check)
    monkeypatch.setattr(repair, "repair", lambda r: (deepcopy(r), [], []))
    monkeypatch.setattr(agent, "propose", lambda *a, **k: {"mm": next(proposals)})
    monkeypatch.setattr(agent, "apply_proposals", apply)
    result = converge.solve(shell, deepcopy(shell), use_agent=True, max_rounds=3)
    assert result[0]["objects"]["Desk"]["center"][0] == 1.999
    rows = events(tmp_path)
    assert [name for name, _ in rows] == [
        "layout." + s for s in ("input", "deterministic", "proposed", "accepted",
                                "proposed", "rejected", "proposed", "accepted")]
    snapshots = []
    for _, folder in rows:
        event = read(folder / "event.json")
        assert not event["errors"], event
        source = folder / "proposal.json"
        entry = event["artifacts"][source.relative_to(tmp_path).as_posix()]
        assert sha256(source.read_bytes()).hexdigest() == entry["sha256"]
        assert (tmp_path / entry["blob"]).read_bytes() == source.read_bytes()
        snapshots.append(read(folder / "shell.json"))
    assert [s["against_state_b"]["passed"] for s in snapshots] == [
        True, True, True, True, False, False, True, True]
    assert any(v["code"] == "horizontal_displacement"
               for v in snapshots[4]["blocker_changes"]["new"])
    for index, delta in [(4, .009), (6, .004)]:
        row = next(r for r in snapshots[index]["against_previous"]["measurements"]
                   if r["entity_id"] == "Desk")
        assert row["horizontal_displacement_m"] == pytest.approx(delta)
        assert snapshots[index]["previous_snapshot_sha256"] == snapshots[3]["snapshot_sha256"]


@pytest.mark.parametrize("merged", [True, False])
def test_duplicate_extraction(tmp_path, monkeypatch, merged):
    from litereality_agent.pipeline.scene_init.layout import adapter, scene_data
    monkeypatch.setattr(scene_data, "_build_from_scene_data", lambda *a, **k: {})
    row = dict(object_type="Desk", position=[1, 1, 1], rotation=0, bbox=[1, 1, 1])
    rows = [dict(row, merged_members=[row, row], object_type="Cluster")] if merged else [row, row]
    monkeypatch.setattr(adapter, "load_objects", lambda root: rows)
    with pytest.raises(ValueError, match="duplicate"):
        adapter.shell_from_scene_data(tmp_path)


def test_clean_layout(shell, tmp_path, monkeypatch):
    from litereality_agent.pipeline.scene_init.layout import adapter, adjust
    monkeypatch.setenv("LR_LAYOUT_VIZ", "0")
    monkeypatch.setenv("AEO_NO_FLOOR_SNAP", "0")
    monkeypatch.setattr(adapter, "shell_from_scene_data", lambda root: shell)
    monkeypatch.setattr(adjust, "check", lambda room: [])
    for name in ("objects", "objects.extracted", "walls", "wall_holes", "floor"):
        (tmp_path / (name + ".pkl")).write_bytes(name.encode())
    report = stage.run_layout("test", scene_data_dir=tmp_path, use_agent=False)
    assert report["repair_decision"] == "not_needed"
    backup = tmp_path / "objects.pre_layout.pkl"
    assert backup.read_bytes() == b"objects"
    assert stage.layout_checkpoint_current(tmp_path)
    monkeypatch.setenv("AEO_NO_FLOOR_SNAP", "1")
    assert not stage.layout_checkpoint_current(tmp_path)
    monkeypatch.setenv("AEO_NO_FLOOR_SNAP", "0")
    path = tmp_path / "layout_report.json"
    data = read(path)
    original = path.read_bytes()
    del data["layout_checkpoint"]["architecture"]
    path.write_text(json.dumps(data))
    assert not stage.layout_checkpoint_current(tmp_path)
    path.write_bytes(original)
    for item in tmp_path.glob("*.pkl"):
        content = item.read_bytes()
        item.unlink()
        assert not stage.layout_checkpoint_current(tmp_path)
        item.write_bytes(content)
    backup.write_bytes(b"historical")
    assert "error" in stage.run_layout("test", scene_data_dir=tmp_path, use_agent=False)
    assert backup.read_bytes() == b"historical"


@pytest.mark.parametrize("mode", ["enabled", "disabled", "missing", "corrupt", "extraction", "unbound"])
def test_author_gate(tmp_path, monkeypatch, shell, mode):
    from litereality_agent.pipeline.room_qc import publish
    import stage_capture

    monkeypatch.setitem(sys.modules, "litereality_agent.agent.providers",
                        types.ModuleType("providers"))
    acceptance = import_module("litereality_agent.pipeline.realism_authoring.acceptance")
    root = tmp_path / "realism_authoring"
    ctx = SimpleNamespace(scene_dir=tmp_path, object_root=tmp_path, capture_dir=tmp_path,
                          seed_room=tmp_path / "seed/room", authoring_root=root,
                          authored_room=root / "room", preview_dir=root / "room_preview")
    ctx.seed_room.mkdir(parents=True)
    (ctx.seed_room / "Room.py").write_text("SHELL = " + repr(shell))
    if mode == "disabled":
        monkeypatch.delenv("LR_OBSERVE_SCENE")
    if mode == "missing":
        monkeypatch.setenv("LR_OBSERVE_ATTEMPT", "invalid")
    if mode == "unbound":
        (tmp_path / ".litereality/reconciled_layout.json").unlink()
    if mode == "extraction":
        def fail(*a, **k):
            raise ValueError("synthetic extraction failure")
        monkeypatch.setattr(stage_capture.stages, "record", fail)
    recipe = ctx.authored_room / "Room.py"

    def substitute(context, module, args, *, log_name):
        if log_name == "author":
            (root / ".author_result.json").write_text('{"session_ok": true}')
        if log_name in ("author", "materials"):
            shell["objects"]["Desk"]["center"][0] = 2.003 if log_name == "author" else 2.012
            recipe.write_text("SHELL = " + repr(shell))
            if mode == "corrupt" and log_name == "author":
                events(tmp_path)[0][1].joinpath("event.json").write_text("{")
        return int(log_name == "publish_compile"), tmp_path / "log"

    async def interrupted(*a, **k):
        recipe.write_text("broken(")
        raise RuntimeError("offline interruption")

    for module in (author, acceptance, publish):
        monkeypatch.setattr(module, "run_module", substitute)
    monkeypatch.setattr(acceptance, "repair", interrupted)
    monkeypatch.setattr(acceptance, "assess", lambda *a: dict(accepted=False, status="needs_repair"))
    result = author.run(ctx, dict(refine_objects=True, materials=True, quality_pass=True))
    assert not result.details["acceptance"]["accepted"]
    assert result.error and not (tmp_path / ".reliability/accepted.json").exists()
    assert publish.run(ctx, {}).error
    if mode in ("disabled", "missing", "corrupt"):
        return
    rows = dict(events(tmp_path))
    for label in ("seed", "author.init", "author.session.exit", "object refinement.input",
                  "object refinement.output", "materials.input", "materials.output",
                  "model quality.output", "review.0.input", "review.0.rejected",
                  "repair.0.input", "repair.0.failed", "publish.collision.input",
                  "publish.collision.output", "publish.quality.output"):
        assert label in rows
    if mode in ("extraction", "unbound"):
        assert read(rows["author.init"] / "event.json")["errors"]
        return
    assert not read(rows["review.0.rejected"] / "decision.json")["accepted"]
    assert read(rows["repair.0.failed"] / "event.json")["errors"]
    for label, good in [("author.init", True), ("materials.input", True), ("materials.output", False)]:
        event = read(rows[label] / "event.json")
        entry = event["artifacts"]["realism_authoring/room/Room.py"]
        content = (tmp_path / entry["blob"]).read_bytes()
        assert sha256(content).hexdigest() == entry["sha256"]
        assert content != recipe.read_bytes()
        assert read(rows[label] / "recipe.json")["against_state_b"]["passed"] is good
