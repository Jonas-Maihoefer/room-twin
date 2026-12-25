import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from spatial_fidelity.core import BaselineError, load_baseline
from spatial_fidelity.core import Policy, compare, from_shell
from spatial_fidelity import pipeline
from spatial_fidelity.pipeline import _literal_shell, ensure_baseline


ROOT = Path(__file__).resolve().parents[4]


def test_pipeline_baseline_is_create_once_and_tracks_original_source(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    for name in ("room.json", "metadata.json", "room.usdz", "mesh.obj"):
        (source / name).write_bytes((ROOT / "backend" / "testdata" / name).read_bytes())
    state = tmp_path / "scene" / ".litereality"
    first, fingerprint = ensure_baseline(source, state)
    second, same_fingerprint = ensure_baseline(source, state)
    assert fingerprint == same_fingerprint
    assert second["baseline_fingerprint"] == first["baseline_fingerprint"]
    assert set(first["source_fingerprints"]) >= {"room.json", "room.usdz", "mesh.obj"}

    room_path = source / "room.json"
    room_path.write_bytes(room_path.read_bytes() + b"\n")
    with pytest.raises(BaselineError):
        ensure_baseline(source, state)
    assert load_baseline(state / "spatial_baseline.json")["baseline_fingerprint"] == fingerprint


def test_existing_source_baseline_survives_validator_upgrade_without_rewrite(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    room_path = source / "room.json"
    room_path.write_text(json.dumps(_roomplan_fixture()), encoding="utf-8")
    identity_map = tmp_path / "identity-map.json"
    identity_map.write_text(json.dumps({
        "table-source-uuid": "Table1", "wall-source-uuid": "Wall0",
        "door-source-uuid": "Door0", "floor-source-uuid": "Floor0",
    }), encoding="utf-8")
    attachments = tmp_path / "attachments.json"
    attachments.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(pipeline, "IDENTITY_MAP", identity_map)
    monkeypatch.setattr(pipeline, "ATTACHMENTS", attachments)

    state = tmp_path / "scene" / ".litereality"
    first, fingerprint = ensure_baseline(source, state)
    baseline_path = state / "spatial_baseline.json"
    original_bytes = baseline_path.read_bytes()

    monkeypatch.setattr(pipeline, "VALIDATOR", "room-twin-spatial-fidelity/test-upgrade")
    reused, reused_fingerprint = ensure_baseline(source, state)
    assert reused_fingerprint == fingerprint
    assert reused["provenance"] == first["provenance"]
    assert baseline_path.read_bytes() == original_bytes

    room_path.write_text(json.dumps(_roomplan_fixture(position_x=0.76)), encoding="utf-8")
    with pytest.raises(BaselineError, match="different source or geometry"):
        ensure_baseline(source, state)
    assert baseline_path.read_bytes() == original_bytes


def test_pipeline_recipe_adapter_reads_literal_shell_without_executing_code(tmp_path):
    recipe = tmp_path / "Room.py"
    recipe.write_text(
        "import pathlib\npathlib.Path('SHOULD_NOT_EXIST').write_text('bad')\n"
        "SHELL = {'objects': {'Table1': {'center': [0, 0, 0], 'size': [1, 1, 1]}}}\n",
        encoding="utf-8",
    )
    assert _literal_shell(recipe)["objects"]["Table1"]["size"] == [1, 1, 1]
    assert not (tmp_path / "SHOULD_NOT_EXIST").exists()


def test_usdz_only_baseline_reads_composed_geometry_and_opening_parent(tmp_path):
    from zipfile import ZipFile, ZipInfo

    from pxr import Gf, Usd, UsdGeom

    capture = tmp_path / "scan"
    capture.mkdir()
    stage = Usd.Stage.CreateInMemory()
    stage.SetDefaultPrim(UsdGeom.Xform.Define(stage, "/room").GetPrim())
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    group_path = "/room/Parametric_grp/Arch_grp/Wall_0_grp"
    group = UsdGeom.Xform.Define(stage, group_path)
    group.AddTranslateOp().Set(Gf.Vec3d(2, 0, 0))
    for name, center, size in (("Wall0", (0, 1.5, 0), (4, 3, 0.02)),
                               ("Door0", (0.5, 1, 0), (0.8, 2, 0.01))):
        cube = UsdGeom.Cube.Define(stage, group_path + "/" + name)
        cube.CreateSizeAttr(1)
        cube.AddTranslateOp().Set(Gf.Vec3d(*center))
        cube.AddScaleOp().Set(Gf.Vec3f(*size))
    floor = UsdGeom.Mesh.Define(stage, "/room/Parametric_grp/Floor_grp/Floor0")
    floor.CreatePointsAttr([(-1, 0, -2), (4, 0, -2), (4, 0, 1), (-1, 0, 1)])
    floor.CreateFaceVertexCountsAttr([4])
    floor.CreateFaceVertexIndicesAttr([0, 1, 2, 3])
    entry = ZipInfo("parametric.usda")
    # USDZ members are uncompressed and payloads start at 64-byte boundaries.
    padding = 64 - (30 + len(entry.filename) + 4)
    entry.extra = b"\xfe\xca" + padding.to_bytes(2, "little") + bytes(padding)
    with ZipFile(capture / "room.usdz", "w") as archive:
        archive.writestr(entry, stage.GetRootLayer().ExportToString())

    baseline, _ = ensure_baseline(capture, tmp_path / "state")
    geometry = baseline["geometry"]
    assert set(baseline["source_fingerprints"]) == {"room.usdz"}
    assert geometry["walls"]["Wall0"]["dimensions"] == pytest.approx([4, 0.02, 3])
    assert geometry["openings"]["Door0"]["position"] == pytest.approx([2.5, 0, 1])
    assert geometry["openings"]["Door0"]["parent_wall"] == "Wall0"
    assert geometry["openings"]["Door0"]["sill"] == pytest.approx(0)
    assert geometry["floor_bounds_xy"] == [-1, 4, -1, 2]
    assert geometry["ceiling_elevation"] == pytest.approx(3)
    assert len(geometry["floor_surface"]) == 1


def test_strict_floor_surface_detects_missing_geometry_with_unchanged_bounds():
    from spatial_fidelity.core import Policy, compare, from_shell

    def snapshot(faces):
        return from_shell({"floor_z": 0, "ceiling_z": 3,
                           "floor": {"verts": [[0, 0, 0], [2, 0, 0], [2, 2, 0], [0, 2, 0]],
                                     "faces": faces}})

    baseline = snapshot([[0, 1, 2, 3]])
    baseline.pop("floor_polygon")
    assert compare(baseline, snapshot([[0, 1, 2], [0, 2, 3]]), Policy.strict())["passed"]
    result = compare(baseline, snapshot([[0, 1, 2]]), Policy.strict())
    assert not result["passed"]
    assert [violation["code"] for violation in result["blocking_violations"]] == ["floor_surface_change"]


def test_rgbd_source_frame_fingerprints_are_part_of_the_immutable_baseline(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    for name in ("room.json", "metadata.json", "room.usdz", "mesh.obj"):
        (source / name).write_bytes((ROOT / "backend" / "testdata" / name).read_bytes())
    rgbd = tmp_path / "rgbd"
    rgbd.mkdir()
    for name in ("frame_0001.jpg", "frame_0001.json", "depth_0001.png", "conf_0001.png"):
        (rgbd / name).write_bytes(name.encode())
    baseline, fingerprint = ensure_baseline(source, tmp_path / "scene" / ".litereality", rgbd)
    assert set(baseline["source_fingerprints"]) >= {
        "rgbd/frame_0001.jpg", "rgbd/frame_0001.json", "rgbd/depth_0001.png", "rgbd/conf_0001.png",
    }
    (rgbd / "frame_0001.json").write_bytes(b"changed camera pose")
    with pytest.raises(BaselineError):
        ensure_baseline(source, tmp_path / "scene" / ".litereality", rgbd)
    assert load_baseline(tmp_path / "scene" / ".litereality" / "spatial_baseline.json")["baseline_fingerprint"] == fingerprint


def test_compiled_evidence_is_bound_to_exact_blend_and_layout(tmp_path):
    import hashlib
    import json

    from spatial_fidelity.pipeline import _compiled_evidence

    blend, layout, manifest, evidence = (tmp_path / name for name in ("Room.blend", "room_layout.json", "manifest.json", "spatial_evidence.json"))
    blend.write_bytes(b"deterministic blend fixture")
    layout.write_text('{"objects": []}', encoding="utf-8")
    manifest.write_text('{"assets": []}', encoding="utf-8")
    digest = lambda path: "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    snapshot = {"schema": "room-twin-spatial-snapshot/v1", "evidence": "evaluated_blender_meshes"}
    evidence.write_text(json.dumps({
        "schema": "room-twin-compiled-spatial-evidence/v1",
        "artifact": {"path": blend.name, "sha256": digest(blend)},
        "layout_sha256": digest(layout), "manifest_sha256": digest(manifest), "snapshot": snapshot,
    }), encoding="utf-8")
    assert _compiled_evidence(evidence, blend, layout, manifest) == snapshot
    blend.write_bytes(b"substituted artifact")
    with pytest.raises(RuntimeError, match="does not match the current Room.blend"):
        _compiled_evidence(evidence, blend, layout, manifest)


def test_compiled_evidence_rejects_aabb_only_and_stale_layout(tmp_path):
    import hashlib
    import json

    from spatial_fidelity.pipeline import _compiled_evidence

    blend, layout, manifest, evidence = (tmp_path / name for name in ("Room.blend", "room_layout.json", "manifest.json", "spatial_evidence.json"))
    blend.write_bytes(b"blend")
    layout.write_text('{"objects": []}', encoding="utf-8")
    manifest.write_text('{"assets": []}', encoding="utf-8")
    digest = lambda path: "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()
    evidence.write_text(json.dumps({"schema": "room-twin-compiled-spatial-evidence/v1",
                                    "artifact": {"path": blend.name, "sha256": digest(blend)},
                                    "layout_sha256": digest(layout), "manifest_sha256": digest(manifest),
                                    "snapshot": {"schema": "room-twin-spatial-snapshot/v1",
                                                 "evidence": "compiled world AABBs"}}), encoding="utf-8")
    with pytest.raises(RuntimeError, match="not extracted from evaluated Blender meshes"):
        _compiled_evidence(evidence, blend, layout, manifest)
    layout.write_text('{"objects": [{"id": "changed"}]}', encoding="utf-8")
    with pytest.raises(RuntimeError, match="does not match the current room_layout.json"):
        _compiled_evidence(evidence, blend, layout, manifest)


def _roomplan_fixture(position_x=0.75):
    def item(uid, category, dimensions, position, parent=None):
        x, y, z = position
        transform = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, x, z, -y, 1]
        entity = {"identifier": uid, "category": {category: {}},
                  "dimensions": dimensions, "transform": transform}
        if parent:
            entity["parentIdentifier"] = parent
        return entity

    wall_uuid = "wall-source-uuid"
    return {
        "objects": [item("table-source-uuid", "table", [1, 0.75, 1], [position_x, 0.8, 0.375])],
        "walls": [item(wall_uuid, "wall", [4, 2.5, 0.1], [0, 0, 1.25])],
        "doors": [item("door-source-uuid", "door", [0.9, 2.1, 0.1], [1, 0, 1.05], wall_uuid)],
        "windows": [], "openings": [],
        "floors": [item("floor-source-uuid", "floor", [4, 0.1, 4], [0, 0, 0])],
        "ceiling_elevation": 2.45,
        "floor_polygon": [[-2, -2], [2, -2], [2, 2], [-2, 2]],
    }


def _layout_shell(position_x=0.895):
    return {
        "objects": {"Table1": {"center": [position_x, 0.8, 0.375],
                                 "size": [1, 1, 0.75], "yaw": 0, "category": "table"}},
        "walls": {"Wall0": {"start": [-2, 0, 1.25], "end": [2, 0, 1.25],
                             "thickness": 0.1, "height": 2.5, "yaw": 0}},
        "openings": {"Door0": {"wall": "Wall0", "offset": 3, "width": 0.9,
                                "height": 2.1, "sill": 0}},
        "floor_z": 0, "ceiling_z": 2.45,
        "floor": {"verts": [[-2, -2, 0], [2, -2, 0], [2, 2, 0], [-2, 2, 0]]},
    }


def test_validated_layout_becomes_immutable_reference_and_strict_checks_use_it(tmp_path, monkeypatch):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    (source_dir / "room.json").write_text(json.dumps(_roomplan_fixture()), encoding="utf-8")
    identity_map = tmp_path / "identity-map.json"
    identity_map.write_text(json.dumps({
        "table-source-uuid": "Table1", "wall-source-uuid": "Wall0",
        "door-source-uuid": "Door0", "floor-source-uuid": "Floor0",
    }), encoding="utf-8")
    attachments = tmp_path / "attachments.json"
    attachments.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(pipeline, "IDENTITY_MAP", identity_map)
    monkeypatch.setattr(pipeline, "ATTACHMENTS", attachments)

    scene = tmp_path / "scene"
    scene_data = pipeline._layout_scene_data(scene)
    scene_data.mkdir(parents=True)
    shell_path = scene_data / "layout_shell.json"
    shell_path.write_text(json.dumps(_layout_shell()), encoding="utf-8")
    for name in ("objects.extracted.pkl", "objects.pre_layout.pkl", "objects.pkl",
                 "layout_baseline.json", "layout_validation.json"):
        (scene_data / name).write_bytes(("fixture:" + name).encode())
    (scene_data / "layout_report.json").write_text(json.dumps({"agent_calls": 0}), encoding="utf-8")

    context = SimpleNamespace(scene_dir=scene, capture_dir=source_dir,
                              state_path=scene / ".litereality" / "pipeline.json", environment={})
    monkeypatch.setattr(pipeline, "_upstream_layout_checkpoint_current", lambda _path: True)
    monkeypatch.setattr(pipeline, "_inspect_upstream_layout", lambda _path: {"passed": True, "conflicts": []})

    source_path = scene / ".litereality" / "spatial_baseline.json"
    accepted = pipeline.validate_checkpoint(context, "ingest")
    assert accepted["passed"]
    original_bytes = source_path.read_bytes()
    source_baseline = load_baseline(source_path)
    reference = load_baseline(scene / ".litereality" / "reconciled_layout.json")
    assert reference["reference_type"] == "validated-reconciled-layout"
    assert reference["provenance"]["source_baseline_fingerprint"] == source_baseline["baseline_fingerprint"]
    correction = reference["provenance"]["corrections"][0]
    assert correction["horizontal_displacement_m"] == pytest.approx(0.145)
    assert correction["method"] == "deterministic"
    assert source_path.read_bytes() == original_bytes

    reconstructed = pipeline.validate_checkpoint(context, "reconstruct")
    assert reconstructed["passed"], reconstructed["report"]
    assert reconstructed["policy"] == "strict-against-reconciled-layout"
    assert reconstructed["reconciled_layout_fingerprint"] == reference["baseline_fingerprint"]
    assert reconstructed["report"]["source_deviation"]["measurements"][0]["horizontal_displacement_m"] == pytest.approx(0.145)

    faithful = from_shell(_layout_shell())
    assert compare(reference, faithful, Policy.strict())["passed"]
    drift_4mm = from_shell(_layout_shell(position_x=0.899))
    drift_8mm = from_shell(_layout_shell(position_x=0.903))
    assert compare(reference, drift_4mm, Policy.strict())["passed"]
    accumulated = compare(reference, drift_8mm, Policy.strict())
    assert not accumulated["passed"]
    assert any(item["code"] == "horizontal_displacement"
               for item in accumulated["blocking_violations"])

    reference_bytes = (scene / ".litereality" / "reconciled_layout.json").read_bytes()
    report_path = scene_data / "layout_report.json"
    rewritten_report = json.loads(report_path.read_text(encoding="utf-8"))
    rewritten_report["diagnostic_rewrite"] = "same-accepted-layout"
    report_path.write_text(json.dumps(rewritten_report), encoding="utf-8")
    repeated_ingest = pipeline.validate_checkpoint(context, "ingest")
    assert repeated_ingest["passed"], repeated_ingest
    assert (scene / ".litereality" / "reconciled_layout.json").read_bytes() == reference_bytes
    repeated_reconstruction = pipeline.validate_checkpoint(context, "reconstruct")
    assert repeated_reconstruction["passed"], repeated_reconstruction["report"]

    (scene_data / "objects.pkl").write_bytes(b"changed-after-layout-acceptance")
    stale = pipeline.validate_checkpoint(context, "reconstruct", write_report=False)
    assert not stale["passed"]
    assert stale["report"]["blocking_violations"][0]["code"] == "reconciled_reference_invalid"
    assert (scene / ".litereality" / "reconciled_layout.json").read_bytes() == reference_bytes


def test_checkpoint_current_invalidates_attestation_from_older_validator(tmp_path, monkeypatch):
    state_dir = tmp_path / "scene" / ".litereality"
    report_dir = state_dir / "spatial_fidelity"
    report_dir.mkdir(parents=True)
    context = SimpleNamespace(scene_dir=state_dir.parent, capture_dir=tmp_path / "source",
                              state_path=state_dir / "pipeline.json", environment={})
    current = {
        "schema": "room-twin-spatial-attestation/v1", "stage": "seed", "passed": True,
        "baseline_fingerprint": "a" * 64, "input_fingerprints": {},
        "reconciled_layout_fingerprint": "b" * 64, "layout_artifact_fingerprints": {},
        "output_fingerprints": {}, "validator": pipeline.VALIDATOR,
        "policy": {}, "upstream_revision": pipeline.PIN,
    }
    monkeypatch.setattr(pipeline, "validate_checkpoint",
                        lambda _context, _stage, write_report=True: current)
    report_path = report_dir / "seed.json"
    report_path.write_text(json.dumps({**current, "validator": "room-twin-spatial-fidelity/3"}),
                           encoding="utf-8")
    assert not pipeline.checkpoint_current(context, "seed")
    report_path.write_text(json.dumps(current), encoding="utf-8")
    assert pipeline.checkpoint_current(context, "seed")


def test_failed_layout_or_tampered_reference_never_establishes_or_replaces_state_b(tmp_path, monkeypatch):
    source_dir = tmp_path / "source"
    source_dir.mkdir()
    (source_dir / "room.json").write_text(json.dumps(_roomplan_fixture()), encoding="utf-8")
    identity_map = tmp_path / "identity-map.json"
    identity_map.write_text(json.dumps({"table-source-uuid": "Table1", "wall-source-uuid": "Wall0",
                                        "door-source-uuid": "Door0", "floor-source-uuid": "Floor0"}), encoding="utf-8")
    attachments = tmp_path / "attachments.json"
    attachments.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(pipeline, "IDENTITY_MAP", identity_map)
    monkeypatch.setattr(pipeline, "ATTACHMENTS", attachments)
    scene = tmp_path / "scene"
    scene_data = pipeline._layout_scene_data(scene)
    scene_data.mkdir(parents=True)
    (scene_data / "layout_shell.json").write_text(json.dumps(_layout_shell()), encoding="utf-8")
    for name in ("objects.extracted.pkl", "objects.pre_layout.pkl", "objects.pkl", "layout_baseline.json"):
        (scene_data / name).write_bytes(name.encode())
    (scene_data / "layout_report.json").write_text("{}", encoding="utf-8")
    context = SimpleNamespace(scene_dir=scene, capture_dir=source_dir,
                              state_path=scene / ".litereality" / "pipeline.json", environment={})
    monkeypatch.setattr(pipeline, "_upstream_layout_checkpoint_current", lambda _path: True)
    monkeypatch.setattr(pipeline, "_inspect_upstream_layout", lambda _path: {"passed": False})
    rejected = pipeline.validate_checkpoint(context, "ingest")
    assert not rejected["passed"]
    assert not (scene / ".litereality" / "reconciled_layout.json").exists()
