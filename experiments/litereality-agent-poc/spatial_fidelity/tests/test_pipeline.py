from pathlib import Path

import pytest

from spatial_fidelity.core import BaselineError, load_baseline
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
