"""Read-only Blender inspection of RoomPlan mesh geometry in a USDZ archive."""

import json
import math
import re
import sys
import zipfile

import bpy
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:]
usdz_path, room_json_path, output_path = args
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.wm.usd_import(filepath=usdz_path)
room = json.load(open(room_json_path, encoding="utf-8"))
wall_by_id = {wall["identifier"]: {"index": i, **wall} for i, wall in enumerate(room["walls"])}
elements = {"Wall0", "Wall6", "Door0", "Door1", "Window0", "Table1", "Storage0", "Floor0", "room"}


def matrix_rows(matrix):
    return [[round(float(matrix[r][c]), 8) for c in range(4)] for r in range(4)]


def bounds(points):
    if not points:
        return None
    axes = list(zip(*points))
    minimum = [min(v) for v in axes]
    maximum = [max(v) for v in axes]
    return {"min": minimum, "max": maximum, "dimensions": [maximum[i] - minimum[i] for i in range(3)],
            "center": [(minimum[i] + maximum[i]) / 2 for i in range(3)]}


objects = {}
for obj in bpy.data.objects:
    if obj.name not in elements or (obj.type != "MESH" and obj.name != "room"):
        continue
    record = {
        "type": obj.type,
        "origin_world": [round(float(v), 8) for v in obj.matrix_world.translation],
        "matrix_local": matrix_rows(obj.matrix_local),
        "matrix_world": matrix_rows(obj.matrix_world),
        "parent": obj.parent.name if obj.parent else None,
        "parent_matrix_world": matrix_rows(obj.parent.matrix_world) if obj.parent else None,
    }
    if obj.type == "MESH":
        local_vertices = [[round(float(v), 8) for v in vertex.co] for vertex in obj.data.vertices]
        local_bounds = bounds(local_vertices)
        center = Vector(local_bounds["center"])
        world_vertices = [[round(float(v), 8) for v in (obj.matrix_world @ vertex.co)]
                          for vertex in obj.data.vertices]
        axes = [obj.matrix_world.to_3x3().col[i] for i in range(3)]
        record.update({
            "vertex_count": len(local_vertices),
            "local_vertices": local_vertices,
            "local_bounds": local_bounds,
            "world_bounds": bounds(world_vertices),
            "geometric_center_world": [round(float(v), 8) for v in (obj.matrix_world @ center)],
            "matrix_column_lengths": [round(float(axis.length), 8) for axis in axes],
            "orientation_columns_world": [[round(float(v), 8) for v in axis] for axis in axes],
            "yaw_deg": round(math.degrees(math.atan2(axes[0].y, axes[0].x)), 5),
        })
    objects[obj.name] = record

doors = {door["identifier"]: door for door in room.get("doors", [])}
windows = {window["identifier"]: window for window in room.get("windows", [])}
wall_uuid_to_name = {value["identifier"]: f"Wall{value['index']}" for value in wall_by_id.values()}
semantic = {}
named_openings = {f"Door{i}": source for i, source in enumerate(room.get("doors", []))}
named_openings.update({f"Window{i}": source for i, source in enumerate(room.get("windows", []))})
with zipfile.ZipFile(usdz_path) as archive:
    archive_paths_all = archive.namelist()
for name, source in named_openings.items():
    parent = source.get("parentIdentifier")
    parent_name = wall_uuid_to_name.get(parent)
    semantic[name] = {
        "parent_identifier": parent,
        "parent_wall_name": parent_name,
        "roomplan_dimensions_m": source.get("dimensions"),
        "roomplan_transform_column_major": source.get("transform"),
        "archive_mesh_path": next((path for path in archive_paths_all
                                    if path.endswith(f"/{parent_name}/{name}.usda")), None),
    }

archive_paths = []
with zipfile.ZipFile(usdz_path) as archive:
    archive_paths = [path for path in archive.namelist()
                     if any(f"/{name}/" in path for name in ("Wall0", "Wall6"))]

output = {
    "coordinate_convention": "RoomPlan ARKit Y-up; Blender Z-up via (x,y,z)->(x,-z,y); units metres",
    "usdz_path": usdz_path,
    "archive_structure_relevant_paths": archive_paths,
    "objects": objects,
    "roomplan_openings": semantic,
    "roomplan_parent_walls": wall_by_id,
}
with open(output_path, "w", encoding="utf-8") as handle:
    json.dump(output, handle, indent=2)
print(f"wrote {output_path}: {len(objects)} Blender objects inspected")
