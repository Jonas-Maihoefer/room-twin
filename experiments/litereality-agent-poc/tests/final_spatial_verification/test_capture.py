"""Exercise the production observation format without generating a scene."""

from argparse import Namespace
from hashlib import sha256
import json

import pytest

from diagnostics.spatial_stages.stages import record, load_stage
from spatial_fidelity.core import _canonical_hash
from .test_geometry import scene


def test_repeated_proposal_and_recovery(tmp_path):
    reference = tmp_path / "B.json"
    baseline = dict(
        schema="room-twin-spatial-baseline/v1",
        reference_type="validated-reconciled-layout",
        geometry=scene(),
    )
    baseline["baseline_fingerprint"] = _canonical_hash(baseline)
    reference.write_text(json.dumps(baseline))
    saved = reference.read_bytes()
    source = tmp_path / "working.json"

    def take(name, geometry, parent=None, gap=None):
        output = tmp_path / (name + ".json")
        source.write_text(json.dumps(geometry) if geometry is not None else "{")
        args = Namespace(
            reference=str(reference),
            input=str(source),
            format="canonical",
            stage="proposal",
            candidate_id=name,
            output=str(output),
            manifest=None,
            entity_map=None,
            previous=parent,
            missing_before=gap,
        )
        result = record(args)
        assert (
            result["sources"]["input"]["sha256"]
            == sha256(source.read_bytes()).hexdigest()
        )
        assert result["reference_fingerprint"] == baseline["baseline_fingerprint"]
        if parent:
            assert (
                result["previous_snapshot_sha256"]
                == load_stage(parent)["snapshot_sha256"]
            )
            assert result["previous_candidate_id"] == parent.stem
        return output, result

    base, a = take("seed", scene())
    good, b = take("first", scene(x=0.003), base)
    assert a["against_state_b"]["passed"] and b["against_state_b"]["passed"]
    rejected, bad = take("rejected", scene(x=0.012), good)
    assert not bad["against_state_b"]["passed"]
    assert any(
        v["code"] == "horizontal_displacement" for v in bad["blocker_changes"]["new"]
    )
    frozen = rejected.read_bytes()
    with pytest.raises(FileExistsError):
        take("rejected", scene(), good)
    with pytest.raises(ValueError):
        take("interrupted", None, good)
    assert not (tmp_path / "interrupted.json").exists()
    _, retry = take("sibling", scene(x=-0.001), good, ["interrupted"])
    assert retry["missing_before"] == ["interrupted"]
    assert retry["against_state_b"]["passed"]
    for result, delta in [(bad, 0.009), (retry, 0.004)]:
        row = next(
            r
            for r in result["against_previous"]["measurements"]
            if r["entity_id"] == "Desk"
        )
        assert row["horizontal_displacement_m"] == pytest.approx(delta)
    assert rejected.read_bytes() == frozen
    assert load_stage(rejected)["geometry"] == scene(x=0.012)
    assert reference.read_bytes() == saved
    # A different valid baseline must never inherit the old chain.
    baseline.pop("baseline_fingerprint")
    baseline["geometry"] = scene(x=0.002)
    baseline["baseline_fingerprint"] = _canonical_hash(baseline)
    reference = tmp_path / "unrelated.json"
    reference.write_text(json.dumps(baseline))
    with pytest.raises(ValueError, match="reference"):
        take("cross", scene(), good)
    assert not (tmp_path / ".reliability").exists()


def test_missing_geometry_is_not_zero(tmp_path):
    ref = dict(
        schema="room-twin-spatial-baseline/v1",
        reference_type="validated-reconciled-layout",
        geometry=scene(),
    )
    ref["baseline_fingerprint"] = _canonical_hash(ref)
    path = tmp_path / "base"
    path.write_text(json.dumps(ref))
    missing = scene()
    missing["objects"].clear()
    source = tmp_path / "input"
    source.write_text(json.dumps(missing))
    data = record(
        Namespace(
            reference=str(path),
            input=str(source),
            format="canonical",
            stage="review",
            candidate_id="other",
            output=str(tmp_path / "out"),
            manifest=None,
            entity_map=None,
            previous=None,
        )
    )
    result = data["against_state_b"]
    assert not result["passed"]
    assert not any(
        row["entity_id"] == "Desk" and row.get("horizontal_displacement_m") == 0
        for row in result["measurements"]
    )
