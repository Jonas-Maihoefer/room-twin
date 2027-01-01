import json
from argparse import Namespace
from copy import deepcopy

import pytest

from diagnostics.spatial_stages.stages import load_stage, record, report
from spatial_fidelity.core import _canonical_hash, from_shell


def scene():
    return from_shell(
        {
            "floor_z": 0,
            "ceiling_z": 2.5,
            "floor": {"verts": [[0, 0, 0], [4, 0, 0], [4, 3, 0], [0, 3, 0]]},
            "walls": {},
            "openings": {},
            "objects": {
                "Table1": {
                    "category": "table",
                    "center": [1, 1, 0.5],
                    "size": [1, 1, 1],
                    "yaw": 0,
                }
            },
        }
    )


def test_chain_and_immutable_observations(tmp_path):
    geom = scene()
    reference = {
        "schema": "room-twin-spatial-baseline/v1",
        "reference_type": "validated-reconciled-layout",
        "geometry": geom,
    }
    reference["baseline_fingerprint"] = _canonical_hash(reference)
    ref = tmp_path / "reference.json"
    ref.write_text(json.dumps(reference))
    source = tmp_path / "scene.json"
    source.write_text(json.dumps(geom))
    first = tmp_path / "first.json"
    second = tmp_path / "second.json"
    args = Namespace(
        reference=str(ref),
        input=str(source),
        format="canonical",
        stage="accepted",
        output=str(first),
        previous=None,
        candidate_id="a",
        manifest=None,
        entity_map=None,
    )
    a = record(args)
    assert a["against_state_b"]["passed"]
    changed = deepcopy(geom)
    changed["objects"]["Table1"]["position"][0] += 0.02
    source.write_text(json.dumps(changed))
    args.output = str(second)
    args.previous = str(first)
    args.stage = "refined"
    args.candidate_id = "b"
    b = record(args)
    assert any(
        x["code"] == "horizontal_displacement" for x in b["blocker_changes"]["new"]
    )
    assert b["against_previous"]["measurements"][0][
        "horizontal_displacement_m"
    ] == pytest.approx(0.02)
    assert b["previous_snapshot_sha256"] == a["snapshot_sha256"]
    with pytest.raises(FileExistsError):
        record(args)
    out = tmp_path / "report.html"
    report([first, second], out)
    assert "Spatial stage observations" in out.read_text(encoding="utf-8")
    contents = json.loads(first.read_text())
    contents["stage"] = "tampered"
    first.write_text(json.dumps(contents))
    with pytest.raises(ValueError):
        load_stage(first)


def test_demo_is_portable_and_deterministic(tmp_path):
    from .demo import generate

    one = generate(tmp_path / "one")
    assert one.read_bytes() == generate(tmp_path / "two").read_bytes()
    with pytest.raises(ValueError, match="out-of-order"):
        report(
            [one.parent / "3.json", one.parent / "2.json"], tmp_path / "reversed.html"
        )
    with pytest.raises(FileExistsError):
        report([one.parent / "1.json"], one)
    assert b"2000-01-01" in one.read_bytes()


def test_cache_inspection_and_unlinked_report(tmp_path):
    from .demo import generate

    root = tmp_path / "data"
    generate(root)
    layout = tmp_path / "cache"
    layout.mkdir()
    args = Namespace(
        input=root / "b.json",
        reference=root / "b.json",
        output=tmp_path / "seed.json",
        format="baseline",
        previous=None,
        stage="Seed",
        candidate_id="</script>",
        manifest=None,
        layout_dir=layout,
        entity_map=None,
    )
    first = record(args)
    assert first["against_state_b"]["passed"]
    assert "Missing layout checkpoint" in first["layout_cache"]["issues"]
    (layout / "walls.pkl").write_bytes(b"synthetic")
    args.previous = args.output
    args.output = tmp_path / "next.json"
    args.stage = "QC"
    args.missing_before = "Materials"
    second = record(args)
    assert second["layout_cache"]["changed_files"] == ["walls.pkl"]
    assert (
        second["layout_cache"]["observed_inputs_sha256"]
        != first["layout_cache"]["observed_inputs_sha256"]
    )
    out = tmp_path / "gap.html"
    report([args.output], out)
    text = out.read_text(encoding="utf8")
    assert '"linked": false' in text and '"missing_before": "Materials"' in text
    assert '"candidate_id": "</script>"' not in text


def test_compiled_envelope_and_wrong_state_a(tmp_path):

    from .demo import generate
    from .stages import candidate

    root = tmp_path / "demo"
    generate(root)
    source = tmp_path / "compiled.json"
    source.write_text(
        json.dumps(
            {"schema": "room-twin-compiled-spatial-evidence/v1", "snapshot": scene()}
        )
    )
    assert candidate(source, "compiled") == scene()
    stage = load_stage(root / "2.json")
    stage.pop("snapshot_sha256")
    stage["source_baseline_fingerprint"] = "other"
    stage["snapshot_sha256"] = _canonical_hash(stage)
    path = tmp_path / "another.json"
    path.write_text(json.dumps(stage))
    with pytest.raises(ValueError, match="provenance"):
        report([path], tmp_path / "fail.html", root / "a.json")


def test_layout_report_has_object_only_evidence(tmp_path):
    from .stages import candidate

    path = tmp_path / "layout_report.json"
    path.write_text(
        json.dumps(
            {
                "geometry": {
                    "raw_proposed": {
                        "Desk": {"size": [1, 1, 1], "center": [2, 1, 0.5], "yaw": 30}
                    }
                }
            }
        )
    )
    candidate_geometry = candidate(path, "layout-report", layout_step="raw_proposed")
    assert candidate_geometry["objects"]["Desk"]["position"] == [2, 1, 0.5]
    assert candidate_geometry["floor_elevation"] is None
    assert candidate_geometry["extraction"]["limitations"]
    with pytest.raises(ValueError, match="unavailable"):
        candidate(path, "layout-report", layout_step="final")


def test_duplicate_json_keys_are_rejected(tmp_path):
    from .stages import candidate

    path = tmp_path / "duplicated.json"
    path.write_text('{"objects":{"Chair0":{},"Chair0":{}}}')
    with pytest.raises(ValueError, match="duplicate JSON key"):
        candidate(path, "canonical")
