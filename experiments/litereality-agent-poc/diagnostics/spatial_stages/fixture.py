"""Extend the spatial fidelity fixture. Run with Blender only."""

import json
import math
import runpy
from pathlib import Path

import bpy

ctx = runpy.run_path(
    str(
        Path(__file__).resolve().parents[2]
        / "spatial_fidelity/tests/fixtures/build_blender_room_fixture.py"
    )
)
root, shell, cube = map(ctx.get, ("root", "shell", "cube"))


# Copy the cut wall plus aperture and visual children, preserving local transforms.
def duplicate(obj, parent=None):
    copy = obj.copy()
    copy.name = obj.name.replace("0", "1")
    bpy.context.scene.collection.objects.link(copy)
    copy.parent = parent
    if "attached_to" in copy:
        copy["attached_to"] = "Wall1"
    if "room_id" in copy:
        copy["room_id"] = "Door1"
    for child in list(obj.children):
        duplicate(child, copy)
    return copy


duplicate(ctx["wall"]).location.y = -1.85
shell["walls"]["Wall1"] = {
    **shell["walls"]["Wall0"],
    "start": [-2, -1.85, 1.25],
    "end": [2, -1.85, 1.25],
}
shell["openings"]["Door1"] = {**shell["openings"]["Door0"], "wall": "Wall1"}
collection = bpy.data.collections.new("Furniture")
bpy.context.scene.collection.children.link(collection)
nested = bpy.data.collections.new("Shared chairs")
collection.children.link(nested)
pivot = bpy.data.objects.new("Pivot", None)
nested.objects.link(pivot)
pivot.location = (-1, 0.8, 0)
pivot.rotation_euler.z = math.pi / 6
for i in range(2):
    key = "Chair" + str(i)
    obj = bpy.data.objects.new(key, None)
    nested.objects.link(obj)
    obj.parent = pivot
    obj.location = (0, 0.7 * i, 0)
    obj.scale = (0.5, 0.4, 1)
    for j in range(2):
        part = cube(key + "Part" + str(j), (0, 0, 0), (1, 1, 0.5), "component")
        if i == 0 and j == 0:
            shared = part.data
        part.data = shared
        part.parent = obj
        part.location = (0.2, 0, 0.25 + 0.5 * j)
    shell["objects"][key] = {
        "category": "chair",
        "center": [
            -1 + 0.1 * math.cos(math.pi / 6) - 0.35 * i,
            0.85 + 0.7 * i * math.cos(math.pi / 6),
            0.5,
        ],
        "size": [0.5, 0.4, 1],
        "yaw": 30,
    }
(root / "shell.json").write_text(json.dumps(shell))
sentinel = bpy.data.texts.new("autoexec_sentinel.py")
sentinel.write(
    "from pathlib import Path\nPath(" + repr(str(root / "executed")) + ").touch()"
)
sentinel.use_module = True
bpy.ops.wm.save_as_mainfile(filepath=str(root / "fixture.blend"))
bpy.ops.export_scene.gltf(
    filepath=str(root / "fixture.glb"),
    export_format="GLB",
    export_extras=True,
    export_apply=True,
)


bpy.ops.export_scene.gltf(
    filepath=str(root / "production.glb"),
    export_format="GLB",
    export_apply=True,
    export_animations=True,
    export_cameras=False,
    export_lights=False,
)
