"""Apply one deterministic geometry/provenance fault to a fixture .blend."""
import sys

import bpy

mode = sys.argv[sys.argv.index("--") + 1]
table = bpy.data.objects.get("Table1")
table_mesh = bpy.data.objects.get("Table1Mesh")
door = bpy.data.objects.get("Door0")
if mode == "move_table":
    table.location.x += 0.1
elif mode == "dimensions_table":
    table_mesh.dimensions.x += 0.2
elif mode == "orientation_table":
    table.rotation_euler.z += 1.57079632679
elif mode == "missing_table":
    bpy.data.objects.remove(table_mesh, do_unlink=True)
    bpy.data.objects.remove(table, do_unlink=True)
elif mode == "dimensions_door":
    door.dimensions.x += 0.2
elif mode == "position_door":
    door.location.x += 0.1
elif mode == "orientation_door":
    door.rotation_euler.z += 1.57079632679
elif mode == "wall_association_door":
    door["attached_to"] = "Wall9"
else:
    raise SystemExit(f"unknown fixture fault {mode!r}")
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath)
