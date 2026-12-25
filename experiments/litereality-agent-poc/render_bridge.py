"""Blender-side bridge, executed only in the isolated Docker compiler."""
import base64
import json
import sys
import tempfile
from pathlib import Path

import bpy


def check_dependencies():
    data = bpy.data
    if data.libraries or data.movieclips or data.cache_files or data.volumes or data.sounds:
        raise ValueError("Linked libraries, media and external caches require LR_RENDER_BACKEND=docker")
    for image in data.images:
        if image.source in {"GENERATED", "VIEWER"}:
            continue
        if image.source != "FILE" or not image.packed_file:
            raise ValueError(f"Unpacked or unsupported image {image.name}")
    for font in data.fonts:
        if font.filepath != "<builtin>" and not font.packed_file:
            raise ValueError("External font requires Docker")


def render(frames, width, height, output):
    # Snapshot after upstream setup_render, never the earlier Room.blend export.
    bpy.ops.file.pack_all()
    check_dependencies()
    with tempfile.TemporaryDirectory() as tmp:
        scene = Path(tmp) / "scene.blend"
        bpy.ops.wm.save_as_mainfile(filepath=str(scene), copy=True, compress=True, relative_remap=False)
        request = dict(frames=frames, width=width, height=height, size=scene.stat().st_size)
        print("\nLR_BATCH " + json.dumps(request), flush=True)
        with scene.open("rb") as stream:
            while chunk := stream.read(49152):
                print(base64.b64encode(chunk).decode("ascii"))
        sys.stdout.flush()
        for frame in frames:
            png = base64.b64decode(sys.stdin.buffer.readline().strip(), validate=True)
            if not png.startswith(b"\x89PNG\r\n\x1a\n"):
                raise RuntimeError("Missing native frame")
            target = Path(output) / f"frame_{frame:05d}.png"
            with tempfile.NamedTemporaryFile(dir=output, delete=False) as file:
                file.write(png)
            try:
                Path(file.name).replace(target)
            finally:
                Path(file.name).unlink(missing_ok=True)
