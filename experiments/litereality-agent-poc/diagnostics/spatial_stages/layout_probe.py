"""Run explicitly against a disposable Room Twin-installed pinned checkout."""

import copy
import json
import sys
import types
from types import SimpleNamespace

import pytest
from litereality_agent.pipeline.scene_init import ingest
from litereality_agent.pipeline.scene_init.ingest import merge_boxes
from litereality_agent.pipeline.scene_init.layout import adapter, agent, stage


@pytest.fixture
def saved(tmp_path, monkeypatch):
    root = tmp_path / "object_init/input/scene_data/Room"
    root.mkdir(parents=True)
    (tmp_path / "object_init/object_refs/Room").mkdir(parents=True)
    (tmp_path / "object_init/object_init_summary.json").write_text("{}")
    (root / "merge_review.json").write_text(
        json.dumps(
            {
                "policy_version": merge_boxes.POLICY_VERSION,
                "settings": merge_boxes.policy_settings(),
            }
        )
    )
    for name in ("objects", "objects.extracted", "walls", "floor", "wall_holes"):
        (root / (name + ".pkl")).write_bytes(b"fixture")
    shell = {
        "walls": {
            "Wall0": {"start": [0, 0], "end": [4, 0], "thickness": 0.1, "height": 2.5}
        },
        "objects": {
            "Storage0": {
                "category": "storage",
                "center": [2, 2, 0.4],
                "size": [0.8, 0.6, 0.8],
                "yaw": 0,
            }
        },
        "openings": {},
        "floor_z": 0,
        "ceiling_z": 2.5,
        "floor": {
            "verts": [[0, 0, 0], [4, 0, 0], [4, 4, 0], [0, 4, 0]],
            "faces": [[0, 1, 2], [0, 2, 3]],
        },
    }
    monkeypatch.setattr(
        adapter, "shell_from_scene_data", lambda path: copy.deepcopy(shell)
    )
    monkeypatch.setenv("LR_LAYOUT_VIZ", "0")
    result = stage.run_layout("Room", scene_data_dir=root, use_agent=False)
    assert result["validation"]["passed"] and result["repair_decision"] == "not_needed"
    return root, shell, SimpleNamespace(object_root=tmp_path, scan="Room")


def test_sound_reuse(saved):
    root, _, context = saved
    assert stage.layout_checkpoint_current(root) and ingest.complete(context)


@pytest.fixture
def current(saved):
    root, _shell, context = saved
    backup = root / "objects.pre_layout.pkl"
    if not backup.exists():
        backup.write_bytes((root / "objects.pkl").read_bytes())
    path = root / "layout_report.json"
    report = json.loads(path.read_text())
    stage._record_layout_checkpoint(root, report)
    path.write_text(json.dumps(report))
    assert ingest.complete(context)
    return saved


@pytest.mark.parametrize(
    "filename",
    [
        "objects.extracted.pkl",
        "objects.pre_layout.pkl",
        "objects.pkl",
        "layout_shell.json",
        "layout_baseline.json",
        "walls.pkl",
        "wall_holes.pkl",
        "floor.pkl",
    ],
)
def test_inputs(current, filename):
    root, _, context = current
    path = root / filename
    path.write_bytes(path.read_bytes() + b" ")
    assert not stage.layout_checkpoint_current(root)
    assert not ingest.complete(context)


@pytest.mark.parametrize(
    "field", ["identity", "size", "center", "policy", "algorithm", "collision"]
)
def test_invalidation(current, field, monkeypatch):
    _root, shell, context = current
    obj = shell["objects"]["Storage0"]
    if field == "identity":
        shell["objects"]["Other"] = shell["objects"].pop("Storage0")
    if field == "size":
        obj["size"][0] = 2
    if field == "center":
        obj["center"][0] = 3
    if field == "collision":
        shell["objects"]["Other"] = copy.deepcopy(obj)
    if field == "policy":
        monkeypatch.setitem(stage.LAYOUT_CORRECTION_POLICY, "horizontal_m", 0.01)
    if field == "algorithm":
        monkeypatch.setattr(stage, "LAYOUT_CHECKPOINT_POLICY", "new-convention")
    assert not ingest.complete(context)


def test_reviewer_binding(monkeypatch, tmp_path):
    module = types.ModuleType("lr_deepagents.layout_review")
    monkeypatch.setitem(sys.modules, module.__name__, module)
    monkeypatch.setattr(
        agent,
        "_context",
        lambda *_: {"object_id": "Chair", "reference_images": ["test.jpg"]},
    )
    module.review_layout = lambda *a, **kw: '{"action":"none","object_id":"Wrong"}'
    v = SimpleNamespace(other="Wall")
    assert agent.propose({}, v, tmp_path)["object_id"] == "Chair"
    module.review_layout = lambda *a, **kw: "bad reply"
    assert agent.propose({}, v, tmp_path)["action"] == "none"


def test_transform_applied_once():
    import numpy as np

    matrix = np.eye(4)
    matrix[3, :3] = [1, 0.5, -2]
    entry = {
        "object_type": "Table0",
        "position": [1, 0.5, -2],
        "bbox": [0.8, 1, 0.6],
        "transform": matrix,
    }
    expected = {"center": [1.25, 2.1, 0.5], "size": [0.9, 0.55, 1], "yaw": 0}
    shell = {"objects": {"Table0": expected}}
    for _ in range(2):
        adapter.apply_to_objects([entry], shell)
        measured = adapter.object_from_entry(entry)
        for key in ("center", "size", "yaw"):
            assert measured[key] == pytest.approx(expected[key])
        assert entry["evidence_geometry"]["position"] == [1, 0.5, -2]


def test_changed_source_cannot_be_resealed(current):
    root, _, context = current
    (root / "objects.extracted.pkl").write_bytes(b"different extraction")
    report = {}
    stage._record_layout_checkpoint(root, report)
    (root / "layout_report.json").write_text(json.dumps(report))
    assert not ingest.complete(context)
    assert not stage.layout_checkpoint_current(root)


def test_irrelevant_metadata_keeps_checkpoint(current):
    root, _, context = current
    (root / "layout.html").write_text("another view")
    assert stage.layout_checkpoint_current(root) and ingest.complete(context)


def test_articulated_reference_and_geometry(tmp_path, monkeypatch):
    from litereality_agent.models.object_generation.room_twin_checkpoint import (
        publish_checkpoint,
    )
    from litereality_agent.pipeline.scene_init import flow

    monkeypatch.setattr(flow.config, "work_root", lambda: tmp_path)
    monkeypatch.setattr(flow.config, "current_scan", lambda: "Room")
    reference = tmp_path / "opening_refs/Room/Door0/reference_1024.png"
    reference.parent.mkdir(parents=True)
    reference.write_bytes(b"synthetic")
    d = tmp_path / "Door0"
    (d / "previews").mkdir(parents=True)
    for name in (
        "Door0.glb",
        "object.py",
        "object.md",
        "previews/a.png",
        "previews/b.png",
    ):
        (d / name).write_bytes(b"test")
    assert not flow._asset_is_built(tmp_path, "Door0")
    publish_checkpoint(d, reference)
    assert flow._asset_is_built(tmp_path, "Door0")
    (d / "Door0.glb").write_bytes(b"changed")
    assert not flow._asset_is_built(tmp_path, "Door0")
    (d / "Door0.glb").write_bytes(b"test")
    reference.write_bytes(b"changed")
    assert not flow._asset_is_built(tmp_path, "Door0")


def test_neural_sidecar_alone_is_not_identity(tmp_path, monkeypatch):
    from litereality_agent.pipeline.scene_init import flow

    monkeypatch.setattr(flow.config, "work_root", lambda: tmp_path)
    monkeypatch.setattr(flow.config, "current_scan", lambda: "Room")
    (tmp_path / "Sofa0.glb").write_bytes(b"unrelated mesh")
    assert not flow._asset_is_built(tmp_path, "Sofa0")
    (tmp_path / "Sofa0.trellis.json").write_text("{}")
    assert not flow._asset_is_built(tmp_path, "Sofa0")


@pytest.mark.parametrize("proposal", ["partial", "rejected", "none"])
def test_followup_review(saved, monkeypatch, proposal):
    import importlib

    from litereality_agent.pipeline.scene_init.layout import converge

    repair = importlib.import_module(
        "litereality_agent.pipeline.scene_init.layout.repair"
    )
    from PIL import Image

    root, shell, _ = saved
    shell["objects"]["Storage0"]["center"][1] = 0.1
    shell["meta"] = {"batch_dir": str(root)}
    refs = root / "references/Storage0"
    refs.mkdir(parents=True)
    Image.new("RGB", (40, 40), "blue").save(refs / "rank0.jpg")
    calls = []

    def propose(candidate, *args, **kwargs):
        calls.append(copy.deepcopy(candidate["meta"].get("layout_feedback", {})))
        if proposal == "none":
            return {"action": "none"}
        y = (0.2 if proposal == "partial" else 2) if len(calls) == 1 else 0.4
        return {"object_id": "Storage0", "action": "translate", "center": [2, y, 0.4]}

    monkeypatch.setattr(agent, "propose", propose)
    monkeypatch.setattr(repair, "repair", lambda s: (copy.deepcopy(s), [], []))
    result, _, _, report = converge.solve(shell, copy.deepcopy(shell), use_agent=True)
    if proposal == "none":
        assert (
            report["stop_reason"] == "no_progress" and converge.quality(result)[0] > 0
        )
    else:
        assert report["stop_reason"] == "validated" and converge.quality(result)[0] == 0
        assert calls[1]["Storage0"]


@pytest.fixture
def disk_scene(tmp_path, monkeypatch):
    """Use actual scene_data conversion and the actual ingest completion predicate."""
    import pickle

    root = tmp_path / "object_init/input/scene_data/Room"
    root.mkdir(parents=True)
    (tmp_path / "object_init/object_refs/Room").mkdir(parents=True)
    (tmp_path / "object_init/object_init_summary.json").write_text("{}")
    (root / "merge_review.json").write_text(
        json.dumps(
            {
                "policy_version": merge_boxes.POLICY_VERSION,
                "settings": merge_boxes.policy_settings(),
            }
        )
    )
    monkeypatch.setenv("LR_LAYOUT_VIZ", "0")
    objects = [
        {
            "object_type": "Storage0",
            "position": [2, 0.4, -2],
            "bbox": [0.8, 0.8, 0.6],
            "rotation": [0, 0, 0],
        }
    ]
    walls = [
        {"file": "wall.usda", "pose": {"position": [2, 1.25, 0], "bbox": [4, 2.5, 0.1]}}
    ]
    floor = {
        "points": [[0, 0, 0], [4, 0, 0], [4, 0, -4], [0, 0, -4]],
        "faces": [[0, 1, 2], [0, 2, 3]],
    }
    data = {
        "walls": walls,
        "objects": objects,
        "objects.extracted": objects,
        "objects.pre_layout": objects,
        "wall_holes": {},
        "floor": floor,
    }

    def save(name):
        (root / (name + ".pkl")).write_bytes(pickle.dumps(data[name]))

    for key in data:
        save(key)
    context = SimpleNamespace(scan="Room", object_root=tmp_path)
    result = stage.run_layout("Room", scene_data_dir=root, use_agent=False)
    assert result["validation"]["passed"] and ingest.complete(context)
    return data, save, root, context


@pytest.mark.parametrize(
    "change", ["walls", "floor", "wall_holes", "objects", "merge", "review"]
)
def test_real_ingest_dependencies(disk_scene, change, monkeypatch):
    data, save, _root, context = disk_scene
    if change == "walls":
        data[change][0]["pose"]["position"][2] = -0.3
    if change == "floor":
        data[change]["points"][1][0] = 4.2
    if change == "wall_holes":
        data[change]["wall.usda"] = {"dimension": [0.8, 2]}
    if change == "objects":
        data[change][0]["position"][0] = 2.2
    if change in data:
        save(change)
    if change == "merge":
        monkeypatch.setenv("LR_BOX_MERGE_THRESH", ".12345")
    if change == "review":
        monkeypatch.setenv(
            "LR_LAYOUT_AGENT", "0" if merge_boxes.policy_settings()[3] else "1"
        )
    assert not ingest.complete(context)


def test_duplicate_extraction_identity(tmp_path):
    import pickle

    entries = [
        {
            "object_type": "Table0",
            "position": [x, 0.5, 0],
            "bbox": [1, 1, 1],
            "rotation": [0, 0, 0],
        }
        for x in (1, 3)
    ]
    for name, value in (("walls", []), ("objects", entries), ("wall_holes", {})):
        (tmp_path / (name + ".pkl")).write_bytes(pickle.dumps(value))
    with pytest.raises(ValueError):
        adapter.shell_from_scene_data(tmp_path)
