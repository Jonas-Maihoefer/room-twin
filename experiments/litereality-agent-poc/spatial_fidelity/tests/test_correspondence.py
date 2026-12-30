"""Regression cases for conflicting canonical identity and coordinate metadata."""

from copy import deepcopy

import pytest

from spatial_fidelity.core import Policy, compare, from_room_layout, from_shell


def geometry():
    g = from_shell(
        {
            "floor_z": 0,
            "ceiling_z": 2.5,
            "floor": {"verts": [[0, 0, 0], [4, 0, 0], [4, 3, 0], [0, 3, 0]]},
            "objects": {
                "Chair1": {"center": [1, 1, 0.5], "size": [0.5, 0.5, 1], "yaw": 0}
            },
        }
    )
    g["objects"]["Chair1"]["source_uuid"] = "original"
    return g


@pytest.mark.parametrize(
    "field,value", [("units", "millimeters"), ("up", "Y"), ("axes", "arkit_y_up")]
)
def test_incompatible_declared_frame(field, value):
    base = geometry()
    other = deepcopy(base)
    other["coordinate_frame"][field] = value
    for reference, candidate in [(base, other), (other, base)]:
        result = compare(reference, candidate, Policy.strict())
        assert not result["passed"]
        assert any(
            "coordinate_frame" in v["code"] for v in result["blocking_violations"]
        )


@pytest.mark.parametrize("field", ["id", "source_uuid"])
def test_conflicting_explicit_identity_under_unchanged_key(field):
    base = geometry()
    other = deepcopy(base)
    other["objects"]["Chair1"][field] = "different"
    result = compare(base, other, Policy.strict())
    assert not result["passed"]
    assert any("identity" in v["code"] for v in result["blocking_violations"])


def test_matching_and_implicit_metadata_are_compatible():
    base = geometry()
    candidate = deepcopy(base)
    assert compare(base, candidate)["passed"]
    del candidate["objects"]["Chair1"]["source_uuid"]
    del candidate["coordinate_frame"]["axes"]
    assert compare(base, candidate)["passed"]


def test_compiled_alias_collision_cannot_supply_a_measurement():
    items = [
        {"id": name, "center": [x, 0, 0], "size": [1, 1, 1]}
        for name, x in (("a", 0), ("b", 3))
    ]
    for order in (items, items[::-1]):
        candidate = from_room_layout(
            {"objects": order}, entity_map={"a": "Chair1", "b": "Chair1"}
        )
        assert "Chair1" not in candidate["objects"]
        result = compare(geometry(), candidate)
        assert not result["passed"]
        assert any(
            v["code"] == "missing_or_duplicate_candidate_identity"
            for v in result["blocking_violations"]
        )


@pytest.mark.parametrize("invalid", [None, "", "   "])
def test_missing_identity_is_not_coerced_to_a_name(invalid):
    row = {"id": invalid, "center": [0, 0, 0], "size": [1, 1, 1]}
    snapshot = from_room_layout({"objects": [row]})
    assert not snapshot["objects"]
    assert (
        snapshot["diagnostics"][0]["code"] == "missing_or_duplicate_candidate_identity"
    )


def test_unique_compiled_alias_is_still_measured():
    row = {"id": "seat", "center": [0.3, 0.5, 1], "size": [1, 1, 1]}
    snapshot = from_room_layout({"objects": [row]}, entity_map={"seat": "Chair1"})
    assert snapshot["objects"]["Chair1"]["position"] == [0.3, 0.5, 1]
    assert not snapshot["diagnostics"]
