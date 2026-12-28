"""Read the static GLB scene independently of Blender's importer.

Uses Blender's bundled NumPy. Keep original node indices, TRS and primitive
bounds so a change during import can be distinguished from serialized drift.
"""

import json
import struct

import numpy as np

# Basis change from glTF Y-up metres to the validator's Blender Z-up metres.
BASIS = np.array([[1, 0, 0, 0], [0, 0, -1, 0], [0, 1, 0, 0], [0, 0, 0, 1]], dtype=float)


def matrix(node):
    if "matrix" in node:
        if any(k in node for k in ("rotation", "scale", "translation")):
            raise ValueError("matrix and TRS both supplied")
        local = np.array(node["matrix"], dtype=float).reshape((4, 4), order="F")
    else:
        x, y, z, w = node.get("rotation", [0, 0, 0, 1])
        if abs(x * x + y * y + z * z + w * w - 1) > 1e-5:
            raise ValueError("invalid glTF quaternion")
        local = np.eye(4)
        local[:3, :3] = np.array(
            [
                [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
                [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
                [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
            ]
        ) * node.get("scale", [1, 1, 1])
        local[:3, 3] = node.get("translation", [0, 0, 0])
    if not np.isfinite(local).all() or not np.array_equal(local[3], [0, 0, 0, 1]):
        raise ValueError("invalid glTF affine transform")
    return local


def accessor(doc, buf, index, kind):
    a = doc["accessors"][index]
    if "sparse" in a or "bufferView" not in a:
        raise NotImplementedError("sparse or implicit accessor")
    if a["type"] != kind:
        raise ValueError("unexpected accessor type")
    view = doc["bufferViews"][a["bufferView"]]
    if view.get("extensions", {}).get("EXT_meshopt_compression"):
        raise NotImplementedError("meshopt compression")
    if view["buffer"] != 0:
        raise ValueError("expected embedded geometry")
    dtype = np.dtype(
        {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}[
            a["componentType"]
        ]
    )
    width = 3 if kind == "VEC3" else 1
    stride = view.get("byteStride", dtype.itemsize * width)
    start = view.get("byteOffset", 0)
    offset = a.get("byteOffset", 0)
    size = view["byteLength"]
    count = a["count"]
    if (
        min(start, offset, size) < 0
        or count < 1
        or start + size > len(buf)
        or stride < dtype.itemsize * width
        or offset + (count - 1) * stride + dtype.itemsize * width > size
    ):
        raise ValueError("invalid geometry buffer range")
    values = np.ndarray(
        (count, width),
        dtype=dtype,
        buffer=buf,
        offset=start + offset,
        strides=(stride, dtype.itemsize),
    )
    if kind == "SCALAR":
        if dtype.kind != "u" or a.get("normalized"):
            raise ValueError("invalid glTF indices")
        return values[:, 0]
    if a.get("normalized"):
        return np.maximum(-1, values.astype(float) / np.iinfo(dtype).max)
    return values


def observe(doc, tail, issues):
    size, tag = struct.unpack_from("<I4s", tail)
    if tag != b"BIN\0" or size > len(tail) - 8:
        raise ValueError("missing embedded BIN")
    buf = memoryview(tail)[8 : 8 + size]
    nodes = doc["nodes"]
    stack = [(i, np.eye(4)) for i in doc["scenes"][0].get("nodes", [])]
    seen = {}
    while stack:
        i, parent = stack.pop()
        if i in seen or not 0 <= i < len(nodes):
            raise ValueError("invalid node tree")
        n = nodes[i]
        world = parent @ matrix(n)
        stack.extend((child, world) for child in n.get("children", []))
        row = {
            "index": i,
            "name": n.get("name"),
            "children": n.get("children", []),
            "mesh": n.get("mesh"),
            "world_transform": (BASIS @ world @ BASIS.T).tolist(),
            "primitives": [],
        }
        seen[i] = row
        if "mesh" not in n:
            continue
        transform = BASIS @ world
        for primitive in doc["meshes"][n["mesh"]]["primitives"]:
            try:
                if "KHR_draco_mesh_compression" in primitive.get("extensions", {}):
                    raise NotImplementedError("Draco")
                points = accessor(doc, buf, primitive["attributes"]["POSITION"], "VEC3")
                if "indices" in primitive:
                    indices = accessor(doc, buf, primitive["indices"], "SCALAR")
                    points = points[np.unique(indices)]
                xyz = points @ transform[:3, :3].T + transform[:3, 3]
                if not np.isfinite(xyz).all():
                    raise ValueError("nonfinite GLB geometry")
                row["primitives"].append(
                    {"min": xyz.min(axis=0).tolist(), "max": xyz.max(axis=0).tolist()}
                )
            except NotImplementedError as exc:
                issues.append(f"Node {i}: {exc}, importer-only bounds")
                row["primitives"] = []
                break
    return seen


def decode(raw, issues):
    magic, version, length, size, tag = struct.unpack_from("<4sIII4s", raw)
    if (magic, version, length, tag) != (b"glTF", 2, len(raw), b"JSON") or size % 4:
        raise ValueError("invalid GLB 2.0")
    doc = json.loads(raw[20 : 20 + size])
    if len(doc.get("scenes", [])) != 1 or doc.get("scene", 0) != 0 or doc.get("skins"):
        raise ValueError("requires one GLB scene without skins")
    if any(
        "uri" in entry for key in ("buffers", "images") for entry in doc.get(key, [])
    ):
        raise ValueError("external resources unsupported")
    unsupported = set(doc.get("extensionsUsed", [])) - {
        "KHR_mesh_quantization",
        "KHR_materials_unlit",
    }
    if unsupported:
        issues.append("Check importer extension support: " + str(sorted(unsupported)))
    if any(
        m.get("weights")
        or any(p.get("targets") or p.get("mode", 4) != 4 for p in m["primitives"])
        for m in doc.get("meshes", [])
    ):
        raise ValueError("requires static triangle primitives")
    if doc.pop("animations", None):
        issues.append("Animation channels omitted; GLB default node pose only")
    tail = memoryview(raw)[20 + size :]
    return doc, tail, observe(doc, tail, issues)
