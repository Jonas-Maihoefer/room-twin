"""Private Blender entry point. Never run scene scripts or save over the input."""

import json
import struct
import sys
from collections import Counter
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from spatial_fidelity.blender_export import export

root = Path(sys.argv[sys.argv.index("--") + 1])
request = json.loads((root / "request.json").read_text(encoding="utf8"))
source = Path(request["source"])
ref = request["reference"]
issues = []
nodes = []
ambiguous = set()


def import_glb():
    # Tag every node before import so generated names or .001 suffixes cannot
    # accidentally match a reference. Keep BIN bytes and accessor offsets intact.
    import numpy as np

    from diagnostics.spatial_stages.glb import decode

    doc, tail, observed = decode(source.read_bytes(), issues)
    nodes.extend(observed.values())
    names = Counter(n.get("name") for n in doc["nodes"])
    for i, n in enumerate(doc["nodes"]):
        name = n.get("name")
        token = f"__spatial_node_{i}"
        if token in names or token in expected:
            raise ValueError("reserved node name collision")

        n["name"] = token
        if name and (names[name] > 1 or len(name.encode()) > 63 or "\0" in name):
            ambiguous.add(name)
    chunk = json.dumps(doc).encode()
    chunk += b" " * (-len(chunk) % 4)

    path = root / "scene.glb"
    with path.open("wb") as stream:
        stream.write(
            struct.pack(
                "<4sIII4s", b"glTF", 2, 20 + len(chunk) + len(tail), len(chunk), b"JSON"
            )
        )
        stream.write(chunk)
        stream.write(tail)
    del tail
    bpy.ops.wm.read_factory_settings(use_empty=True)
    if "FINISHED" not in bpy.ops.import_scene.gltf(
        filepath=str(path), merge_vertices=False
    ):
        raise ValueError("glTF import failed")
    bpy.context.view_layer.update()
    for n in nodes:
        obj = bpy.data.objects.get(f"__spatial_node_{n['index']}")
        name = n["name"]
        if obj is None:
            issues.append(f"Node {n['index']} missing after import")
            continue
        direct = np.asarray(n["world_transform"])
        actual = np.asarray(obj.matrix_world)
        n["import_origin_delta_m"] = float(
            np.linalg.norm(direct[:3, 3] - actual[:3, 3])
        )
        n["import_linear_max_delta"] = float(
            np.max(np.abs(direct[:3, :3] - actual[:3, :3]))
        )
        if n["primitives"] and obj.type == "MESH" and obj.data.vertices:
            vertices = np.empty(3 * len(obj.data.vertices), dtype=np.float32)
            obj.data.vertices.foreach_get("co", vertices)
            xyz = vertices.reshape(-1, 3) @ actual[:3, :3].T + actual[:3, 3]
            n["import_bounds_max_delta_m"] = max(
                float(
                    np.max(
                        np.abs(
                            fn(xyz, axis=0)
                            - fn([p[side] for p in n["primitives"]], axis=0)
                        )
                    )
                )
                for side, fn in (("min", np.min), ("max", np.max))
            )
        elif n["primitives"]:
            issues.append(f"Node {n['index']} has no imported mesh")
        if name and name not in ambiguous:
            obj.name = name
            if obj.name != name:
                raise ValueError("import name collision")
        elif obj.type == "MESH":
            issues.append(f"Unnamed or ambiguous mesh node {n['index']}")
    path = root / "import.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    return path


expected = Counter(
    key
    for group in ("objects", "walls", "openings", "floors")
    for key in ref.get(group, {})
)
ambiguous.update(key for key, count in expected.items() if count > 1)
if request["format"] == "glb":
    blend = import_glb()
else:
    bpy.ops.wm.open_mainfile(filepath=str(source), load_ui=False, use_scripts=False)
    blend = source

scene = bpy.context.scene
objects = {o.name: o for o in scene.objects}
if len(objects) != len(scene.objects) or len(bpy.data.objects) != len(objects):
    raise ValueError(
        "multiple scenes, linked duplicate names or orphan objects require isolated scene"
    )
for inst in bpy.context.evaluated_depsgraph_get().object_instances:
    if inst.is_instance:
        issues.append("Unrealized instance: " + inst.object.name)
        if inst.parent:
            ambiguous.add(inst.parent.name)


def parents(obj):
    while obj.parent:
        obj = obj.parent
        yield obj


hierarchy = {
    o.name: {
        "parent": o.parent.name if o.parent else None,
        "collections": [c.name for c in o.users_collection],
        "mesh": o.data.name if o.type == "MESH" else None,
    }
    for o in objects.values()
}
conventions = []
if request["format"] == "glb":
    # Room Twin GLB exports omit extras by default. Reconstruct only roles with
    # exact structural evidence. Never copy wall membership from the baseline.
    for key in ref.get("openings", {}):
        handle, marker = objects.get(key), objects.get(key + "_Aperture")
        if handle and marker and marker.parent == handle:
            if not marker.get("semantic_role"):
                marker["semantic_role"] = "opening_aperture"
                conventions.append(key + " aperture identified by parent and suffix")
            if not handle.get("category") and (
                key.startswith("Door") or "_Door_" in key
            ):
                handle["category"] = "door"
                conventions.append(key + " door role identified by pipeline name")
            if (
                handle.parent
                and handle.parent.name in ref.get("walls", {})
                and not handle.get("attached_to")
            ):
                handle["attached_to"] = handle.parent.name
                conventions.append(key + " wall identified by hierarchy")
                if not marker.get("attached_to"):
                    marker["attached_to"] = handle.parent.name
    for key in ref.get("walls", {}):
        wall = objects.get(key + "_Visual")
        if wall and objects.get(key) and not wall.get("semantic_role"):
            wall["semantic_role"] = "wall_visual"
            wall["source_wall"] = key
            conventions.append(key + " visual identified by paired suffix")
    for key in sorted(expected):
        obj = objects.get(key)
        if (
            obj
            and not obj.get("room_id")
            and obj.parent
            and obj.parent.name in ref.get("walls", {})
        ):
            obj["room_id"] = key
            conventions.append(key + " wall child measured independently")
    for obj in objects.values():
        if (
            obj.name.startswith("Ceiling")
            and obj.name[7:].isdigit()
            and not obj.get("category")
        ):
            obj["category"] = "ceiling"
            conventions.append(obj.name + " ceiling identified by pipeline name")
        obj.update_tag()
    bpy.context.view_layer.update()
mapping = []
for group, category in (
    ("objects", "unknown"),
    ("walls", "wall"),
    ("openings", "opening"),
    ("floors", "floor"),
):
    for key, item in ref.get(group, {}).items():
        obj = objects.get(key)
        if not obj or key in ambiguous:
            continue
        cat = (
            category
            if group != "objects"
            else str(obj.get("category", item.get("category", "unknown")))
        )
        if group == "openings":
            cat = str(obj.get("category", "opening"))
            if cat not in ("door", "window", "opening"):
                cat = "opening"
        parent = obj.get("attached_to")
        if not parent and obj.parent and obj.parent.name in ref.get("walls", {}):
            parent = obj.parent.name
        row = {
            "id": key,
            "category": cat,
            "attached_to": parent,
            "rests_on": obj.get("rests_on"),
        }
        if obj.get("source_glb"):
            row["source_glb"] = obj["source_glb"]
        mapping.append(row)
for obj in objects.values():
    rid = obj.get("room_id")
    if rid and rid != obj.name and (str(rid) in expected or obj.name in expected):
        ambiguous.update([str(rid), obj.name])
    if obj.name in expected:
        original = next(
            (
                ref[k][obj.name]
                for k in ("objects", "walls", "openings", "floors")
                if obj.name in ref.get(k, {})
            ),
            {},
        )
        if (
            obj.get("source_uuid")
            and original.get("source_uuid")
            and obj["source_uuid"] != original["source_uuid"]
        ):
            ambiguous.add(obj.name)
# A supported, separately named object is not part of the support's bounds.
# Detach only in memory and reject any resulting evaluated transform drift.
nested = [
    obj
    for obj in objects.values()
    if obj.name in ref.get("objects", {})
    and any(p.name in ref["objects"] for p in parents(obj))
]
if nested:
    world = {o.name: o.matrix_world.copy() for o in objects.values()}
    for obj in nested:
        obj.parent = None
        obj.matrix_world = world[obj.name]
        conventions.append(obj.name + " measured independently of support")
    bpy.context.view_layer.update()
    if any(
        abs(a - b) > 1e-6
        for o in objects.values()
        for row, old in zip(o.matrix_world, world[o.name])
        for a, b in zip(row, old)
    ):
        raise ValueError("could not separate nested entities without transform drift")

layout = root / "layout.json"
layout.write_text(
    json.dumps(
        {"coordinate_frame": {"units": "meters", "up": "Z"}, "objects": mapping}
    ),
    encoding="utf8",
)
snapshot = export(blend, layout, root / "manifest.json", root / "raw.json")["snapshot"]
used = set()
for group in ("objects", "walls", "openings", "floors"):
    for key, row in list(snapshot[group].items()):
        if key in ambiguous:
            del snapshot[group][key]
            continue
        row["origin"] = [r[3] for r in row["world_transform"][:3]]
        if row.get("attached_to"):
            row["parent_wall"] = row["attached_to"]
        used.update(m["object"] for m in row["mesh_hierarchy"])
for key in sorted(ambiguous):
    snapshot["diagnostics"].append(
        {
            "severity": "blocking",
            "entity": key,
            "code": "ambiguous_identity",
            "detail": "duplicate, conflicting, nested or unsupported identity",
        }
    )
extra = sorted(
    o.name
    for o in objects.values()
    if o.type == "MESH"
    and o.name not in used
    and not o.name.startswith("Ceiling")
    and o.get("category") != "ceiling"
    and o.get("semantic_role") != "wall_visual"
    and not any(p.name in snapshot["openings"] for p in parents(o))
)
snapshot["extraction"] = {
    "method": request["format"]
    + " / Blender "
    + bpy.app.version_string
    + " / evaluated view-layer meshes",
    "limitations": issues,
    "unassigned_meshes": extra,
    "ambiguous": sorted(ambiguous),
    "nodes": nodes,
    "hierarchy": hierarchy,
    "conventions": conventions,
    "import_maxima": {
        key: max((node[key] for node in nodes if key in node), default=None)
        for key in (
            "import_origin_delta_m",
            "import_linear_max_delta",
            "import_bounds_max_delta_m",
        )
    },
}
(root / "result.json").write_text(
    json.dumps(snapshot, allow_nan=False), encoding="utf8"
)
