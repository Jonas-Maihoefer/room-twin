"""Trusted Blender desktop entry point. All bpy operations stay on the main thread."""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import bpy
import gpu

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_bridge import check_dependencies
from native_render import validate, publish

root = Path(sys.argv[-1])
platform = gpu.platform
info = dict(pid=os.getpid(), blender=bpy.app.version_string, backend="native",
            vendor=platform.vendor_get(), renderer=platform.renderer_get(),
            version=platform.version_get(), graphics=platform.backend_type_get(),
            device=platform.device_type_get())
publish(root / "ready", info)
revision = None


def render(job):
    global revision
    spec = json.loads((job / "request").read_text())
    validate(spec)
    path = job / "scene.blend"
    with path.open("rb") as file:
        digest = hashlib.file_digest(file, "sha256").hexdigest()
    reload = revision != digest
    if reload:
        revision = None
        if "FINISHED" not in bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False):
            raise RuntimeError("Scene load cancelled")
        check_dependencies()
        revision = digest
    scene = bpy.context.scene
    r = scene.render
    has_strips = scene.sequence_editor and scene.sequence_editor.sequences
    if r.engine != "BLENDER_EEVEE_NEXT" or scene.use_nodes or has_strips:
        raise ValueError("Expected plain EEVEE camera scene without compositor or sequencer")
    if scene.view_settings.view_transform != "Standard" or scene.view_settings.exposure != 0:
        raise ValueError("Missing upstream camera color setup")
    r.resolution_x, r.resolution_y = spec["width"], spec["height"]
    r.resolution_percentage = 100
    r.image_settings.file_format = "PNG"
    r.use_compositing = r.use_sequencer = r.use_multiview = r.use_border = False
    r.use_stamp = False
    scene.eevee.taa_render_samples = 4
    scene.eevee.use_raytracing = scene.eevee.use_shadows = False
    timings = []
    for frame in spec["frames"]:
        camera = scene.objects[f"cam_{frame:05d}"]
        if camera.type != "CAMERA" or camera.data.type != "PERSP":
            raise ValueError("Expected capture perspective camera")
        scene.camera = camera
        r.filepath = str(job / f"{frame}.png")
        start = time.monotonic()
        Path(r.filepath).unlink(missing_ok=True)
        if "FINISHED" not in bpy.ops.render.render(write_still=True):
            raise RuntimeError("Frame render cancelled")
        timings.append(round(time.monotonic() - start, 3))
    return dict(info, revision=digest, loaded=reload, seconds=timings, **spec)


def poll():
    ready = root / "ready"
    if (root / "stop").exists() or not ready.exists() or time.time() - ready.stat().st_mtime > 600:
        bpy.ops.wm.quit_blender()
        return None
    for request in root.glob("job-*/request"):
        job = request.parent
        if not (job / "result").exists():
            try:
                result = render(job)
            except Exception as exc:
                result = {"error": repr(exc)}
            if job.exists():
                try:
                    publish(job / "result", result)
                except FileNotFoundError:
                    # The submitting helper abandoned this job during publication.
                    continue
    return 0.05


bpy.context.preferences.filepaths.save_version = 0
bpy.context.preferences.filepaths.use_auto_save_temporary_files = False
bpy.context.preferences.view.use_save_prompt = False
bpy.app.timers.register(poll, persistent=True)
