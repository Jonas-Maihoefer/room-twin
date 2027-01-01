from copy import deepcopy
import struct

import pytest

from spatial_fidelity.core import Policy, compare, from_room_layout, from_shell


def scene(x=0, y=0, z=0, scale=1, angle=0, wall=0, sill=0):
    return from_shell(
        {
            "floor_z": 0.2,
            "ceiling_z": 3,
            "floor": {"verts": [[0, 0, 0.2], [5, 0, 0.2], [5, 4, 0.2], [0, 4, 0.2]]},
            "objects": {
                "Desk": {
                    "center": [2 + x, 2 + y, 0.7 + z],
                    "size": [2 * scale, 0.8, 1],
                    "category": "desk",
                    "yaw": 37 + angle,
                }
            },
            "walls": {
                "W": {"start": [wall, 0], "end": [5 + wall, 0], "thickness": 0.1}
            },
            "openings": {
                "Door": {
                    "wall": "W",
                    "offset": 1,
                    "width": 0.8,
                    "height": 2,
                    "sill": sill,
                }
            },
        }
    )


@pytest.mark.parametrize("factor", [0.99, 1, 1.01])
@pytest.mark.parametrize(
    "field,code",
    [
        ("horizontal_m", "horizontal_displacement"),
        ("vertical_m", "vertical_displacement"),
        ("rotation_deg", "rotation_change"),
        ("dimension_relative", "dimension_change"),
        ("wall_endpoint_m", "wall_endpoint_displacement"),
    ],
)
def test_limits(field, code, factor):
    policy = Policy.strict()
    amount = getattr(policy, field) * factor
    args = {
        "horizontal_m": dict(x=-0.6 * amount, y=0.8 * amount),
        "vertical_m": dict(z=amount),
        "rotation_deg": dict(angle=-amount),
        "dimension_relative": dict(scale=1 - amount),
        "wall_endpoint_m": dict(wall=amount),
    }[field]
    result = compare(scene(), scene(**args), policy)
    row = next(r for r in result["measurements"] if r["entity_id"] == "Desk")
    assert row["horizontal_displacement_m"] == pytest.approx(
        amount if "x" in args else 0
    )
    assert row["vertical_displacement_m"] == pytest.approx(args.get("z", 0))
    assert row["rotation_difference_deg"] == pytest.approx(
        abs(args.get("angle", 0)), abs=1e-5
    )
    assert row["dimension_changes"][0]["relative"] == pytest.approx(
        args.get("scale", 1) - 1
    )
    assert result["passed"] == (factor <= 1), result["blocking_violations"]
    if factor > 1:
        assert code in {i["code"] for i in result["blocking_violations"]}


def test_door_relative_to_floor():
    raised = scene(sill=0.04)
    assert raised["openings"]["Door"]["position"] == pytest.approx([1, 0, 1.24])
    assert not compare(scene(), raised)["passed"]


@pytest.mark.parametrize(
    "change", ["id", "source_uuid", "frame", "missing", "substitute"]
)
def test_same_shape_is_insufficient(change):
    base = scene()
    base["objects"]["Desk"]["source_uuid"] = "original"
    other = deepcopy(base)
    assert compare(base, other)["passed"]
    objects = other["objects"]
    if change == "frame":
        other["coordinate_frame"]["up"] = "Y"
    elif change == "missing":
        del objects["Desk"]["position"]
    elif change == "substitute":
        objects["Other"] = dict(
            objects.pop("Desk"), id="Other", source_uuid="different"
        )
    else:
        objects["Desk"][change] = "different"
    assert not compare(base, other)["passed"]


@pytest.mark.parametrize(
    "names", [("seat", "seat"), ("seat", "alias"), ("alias", "seat")]
)
def test_collisions(names):
    rows = [dict(id=n, center=[i, 2, 1], size=[1, 1, 1]) for i, n in enumerate(names)]
    mapping = dict.fromkeys(names, "Chair")
    assert from_room_layout({"objects": rows[:1]}, entity_map=mapping)["objects"][
        "Chair"
    ]
    result = from_room_layout({"objects": rows}, entity_map=mapping)
    assert "Chair" not in result["objects"]
    assert any(d["severity"] == "blocking" for d in result["diagnostics"])


def test_parent_translation():
    from diagnostics.spatial_stages.glb import observe

    vertices = struct.pack("<9f", 0, 0, 0, 1, 0, 0, 0, 1, 0)
    binary = struct.pack("<I4s", len(vertices), b"BIN\0") + vertices
    doc = {
        "scenes": [{"nodes": [0]}],
        "nodes": [{"children": [1]}, {"translation": [2, 0, 0], "mesh": 0}],
        "bufferViews": [{"buffer": 0, "byteLength": 36}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "type": "VEC3", "count": 3}
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
    }
    for dx in (0, 0.021):
        doc["nodes"][0]["translation"] = [dx, 1, -2]
        bounds = observe(doc, binary, [])[1]["primitives"][0]
        assert bounds["max"] == pytest.approx([3 + dx, 2, 2])


@pytest.mark.parametrize("factor", [0.99, 1, 1.01])
def test_face_clearance(factor):
    # Half depth .4 plus half wall thickness .05, with an axis-aligned desk.
    gap = Policy.strict().attachment_gap_m
    base = scene(y=0.45 + gap - 2, angle=-37)
    base["objects"]["Desk"]["attachment"] = {"wall_id": "W"}
    other = deepcopy(base)
    other["objects"]["Desk"]["position"][1] = 0.45 + gap * factor
    result = compare(base, other)
    assert result["passed"] == (factor <= 1), result["blocking_violations"]
    if factor > 1:
        assert "wall_attachment_lost" in {
            i["code"] for i in result["blocking_violations"]
        }


def test_two_distinct_objects_claim_one_source():
    base = scene()
    base["objects"]["Twin"] = dict(
        base["objects"]["Desk"], id="Twin", position=[3, 3, 0.7]
    )
    candidate = deepcopy(base)
    for name, item in candidate["objects"].items():
        item["source_uuid"] = name
    assert compare(base, candidate)["passed"]
    candidate["objects"]["Twin"]["source_uuid"] = "Desk"
    assert not compare(base, candidate)["passed"]


@pytest.mark.parametrize("reverse", [False, True])
def test_substitution_with_matching_basename(reverse):
    assets = [
        {"glb": "wrong/item.glb", "maps_to_prim": "Seat"},
        {"glb": "right/item.glb", "maps_to_prim": "Desk"},
    ]
    row = dict(id="Desk", source_glb="wrong/item.glb", center=[1, 2, 1], size=[1, 1, 1])
    layout = from_room_layout(
        {"objects": [row]}, manifest={"assets": assets[::-1] if reverse else assets}
    )
    assert any(d["severity"] == "blocking" for d in layout["diagnostics"])
