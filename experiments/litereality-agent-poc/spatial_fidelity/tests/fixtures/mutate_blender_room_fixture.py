"""Apply one deterministic geometry/provenance fault to a fixture .blend."""
import sys

import bpy

mode = sys.argv[sys.argv.index("--") + 1]
table = bpy.data.objects.get("Table1")
table_mesh = bpy.data.objects.get("Table1Mesh")
door = bpy.data.objects.get("Door0")
door_visual = bpy.data.objects.get("Door0Visual")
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
    door_visual.dimensions.x += 0.2
elif mode == "position_door":
    door.location.x += 0.1
elif mode == "orientation_door":
    door.rotation_euler.z += 1.57079632679
elif mode == "wall_association_door":
    door["attached_to"] = "Wall9"
elif mode == "fill_door_cutout":
    for wall_name in ("Wall0", "Wall0_Visual"):
        bpy.ops.mesh.primitive_cube_add(size=1, location=(1, 0, 1.05))
        filler = bpy.context.object
        filler.name = wall_name + "CutoutFiller"
        filler.dimensions = (0.9, 0.1, 2.1)
        filler["category"] = "wall"
        wall = bpy.data.objects.get(wall_name)
        bpy.ops.object.select_all(action="DESELECT")
        wall.select_set(True)
        filler.select_set(True)
        bpy.context.view_layer.objects.active = wall
        bpy.ops.object.join()
elif mode == "move_aperture":
    aperture = bpy.data.objects.get("Door0_Aperture")
    aperture.location.x += 0.1
else:
    raise SystemExit(f"unknown fixture fault {mode!r}")
bpy.ops.wm.save_as_mainfile(filepath=bpy.data.filepath)
