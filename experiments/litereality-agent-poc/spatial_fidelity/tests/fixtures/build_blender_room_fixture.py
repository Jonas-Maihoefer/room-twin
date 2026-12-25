"""Build a deterministic Blender room fixture; invoke via Blender's --python option."""
import json
import sys
from pathlib import Path

import bpy
from mathutils import Matrix

root = Path(sys.argv[sys.argv.index("--") + 1])
root.mkdir(parents=True, exist_ok=True)
for obj in list(bpy.data.objects):
    bpy.data.objects.remove(obj, do_unlink=True)

def cube(name, center, size, category):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = size
    obj["category"] = category
    bpy.context.view_layer.update()
    return obj

parent = bpy.data.objects.new("TableParent", None)
bpy.context.scene.collection.objects.link(parent)
parent.location = (0.2, 0, 0)
table = bpy.data.objects.new("Table1", None)
bpy.context.scene.collection.objects.link(table)
table["category"] = "table"
table.parent = parent
table.location = (0.55, 0.8, 0.375)
table_mesh = cube("Table1Mesh", (0, 0, 0), (1, 1, 0.75), "table")
table_mesh.parent = table
table_mesh.location = (0, 0, 0)
bevel = table_mesh.modifiers.new("fixture evaluated bevel", "BEVEL")
bevel.width = 0.01
# Keep the opening physically clear in evaluated wall geometry. Separate wall blocks are
# joined into one semantic wall object, matching the builder's applied boolean result.
wall_parts = [
    cube("WallPartLeft", (-0.725, 0, 1.25), (2.55, 0.1, 2.5), "wall"),
    cube("WallPartRight", (1.725, 0, 1.25), (0.55, 0.1, 2.5), "wall"),
    cube("WallPartHeader", (1.0, 0, 2.3), (0.9, 0.1, 0.4), "wall"),
]
bpy.ops.object.select_all(action="DESELECT")
for part in wall_parts:
    part.select_set(True)
bpy.context.view_layer.objects.active = wall_parts[0]
bpy.ops.object.join()
wall = bpy.context.object
wall.name = "Wall0"
wall["category"] = "wall"
visual_wall = bpy.data.objects.new("Wall0_Visual", wall.data.copy())
bpy.context.scene.collection.objects.link(visual_wall)
visual_wall.matrix_world = wall.matrix_world.copy()
visual_wall["category"] = "wall_visual"
visual_wall["semantic_role"] = "wall_visual"
visual_wall["source_wall"] = "Wall0"
wall.hide_render = True
# RoomPlan's floor position is the walking surface; this Blender cube is centered
# on its thickness, so place its top face at z=0 to match the source plane.
cube("Floor0", (0, 0, -0.05), (4, 4, 0.1), "floor")
cube("Ceiling0", (0, 0, 2.5), (4, 4, 0.1), "ceiling")
door = bpy.data.objects.new("Door0", None)
bpy.context.scene.collection.objects.link(door)
door.matrix_world = Matrix.Translation((1, 0, 1.05))
door["room_id"] = "Door0"
door["category"] = "door"
door["attached_to"] = "Wall0"
door_world = door.matrix_world.copy()
door.parent = wall
door.matrix_world = door_world
door_visual = cube("Door0Visual", (1, 0, 1.155), (0.99, 0.15, 2.31), "opening_visual")
door_visual["semantic_role"] = "opening_visual"
door_visual_world = door_visual.matrix_world.copy()
door_visual.parent = door
door_visual.matrix_world = door_visual_world
door_leaf = cube("Door_Leaf", (1, 0, 1.05), (0.8, 0.05, 2.1), "door_component")
door_leaf_world = door_leaf.matrix_world.copy()
door_leaf.parent = door
door_leaf.matrix_world = door_leaf_world
aperture = cube("Door0_Aperture", (1, 0, 1.05), (0.9, 0.02, 2.1), "opening_aperture")
aperture["semantic_role"] = "opening_aperture"
aperture["attached_to"] = "Wall0"
aperture.hide_render = True
aperture_world = aperture.matrix_world.copy()
aperture.parent = door
aperture.matrix_world = aperture_world
bpy.ops.wm.save_as_mainfile(filepath=str(root / "Room.blend"))

layout = {"scene": "blender-fixture", "coordinate_frame": {"units": "meters", "up": "Z"},
          "objects": [{"id": "Table1", "category": "table", "center": [0.75, 0.8, 0.375], "size": [1, 1, 0.75]},
                      {"id": "Door0", "category": "door", "center": [1, 0, 1.05], "size": [0.9, 0.1, 2.1], "attached_to": "Wall0"}]}
(root / "room_layout.json").write_text(json.dumps(layout), encoding="utf-8")
(root / "manifest.json").write_text(json.dumps({"assets": []}), encoding="utf-8")

def roomplan(uid, category, dims, pos, parent=None):
    # ARKit column-major affine matrix, identity orientation.
    # Convert Blender (x,y,z) to ARKit (x,y,z) = (x,z,-y).
    transform = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, pos[0], pos[2], -pos[1], 1]
    item = {"identifier": uid, "category": {category: {}}, "dimensions": dims, "transform": transform}
    if parent:
        item["parentIdentifier"] = parent
    return item

wall_uuid = "7A1DEAB6-5EDC-42E8-AD98-A401C31632D9"
table_uuid = "F9D740F5-2A86-4F5A-9FEB-85763749ECAF"
door_uuid = "2A1094D7-57BF-4904-872A-3AC1272E2A78"
room = {"objects": [roomplan(table_uuid, "table", [1, 0.75, 1], [0.75, 0.8, 0.375])],
        "walls": [roomplan(wall_uuid, "wall", [4, 2.5, 0.1], [0, 0, 1.25])],
        "doors": [roomplan(door_uuid, "door", [0.9, 2.1, 0.1], [1, 0, 1.05], wall_uuid)],
        "windows": [], "openings": [], "floors": [roomplan("fixture-floor", "floor", [4, 0.1, 4], [0, 0, 0])],
        "ceiling_elevation": 2.45,
        "floor_polygon": [[-2,-2], [2,-2], [2,2], [-2,2]]}
(root / "source" ).mkdir(exist_ok=True)
(root / "source" / "room.json").write_text(json.dumps(room), encoding="utf-8")
(root / "room" ).mkdir(exist_ok=True)
shell = {"objects": {"Table1": {"center": [0.75, 0.8, 0.375], "size": [1, 1, 0.75], "yaw": 0, "category": "table"}},
         "walls": {"Wall0": {"start": [-2, 0, 1.25], "end": [2, 0, 1.25], "thickness": 0.1, "height": 2.5}},
         "openings": {"Door0": {"wall": "Wall0", "offset": 3, "width": 0.9, "height": 2.1, "sill": 0}},
         "floor_z": 0, "ceiling_z": 2.45,
         "floor": {"verts": [[-2,-2,0], [2,-2,0], [2,2,0], [-2,2,0]]}}
(root / "room" / "Room.py").write_text("SHELL = " + repr(shell) + "\n", encoding="utf-8")
