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
