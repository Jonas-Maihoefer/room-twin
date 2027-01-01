"""Geometry-level GLB checks without launching Blender."""

import math
import struct

import numpy as np
import pytest

from .glb import matrix, observe


def test_interleaved_indexed_primitives_and_shared_geometry():
    raw = b"".join(
        struct.pack("<4f", *v, 0)
        for v in [(0, 0, 0), (1, 0, 0), (0, 1, 0), (999, 999, 999)]
    )
    raw += struct.pack("<3H", 0, 1, 2) + b"\0\0"
    tail = struct.pack("<I4s", len(raw), b"BIN\0") + raw
    doc = {
        "scenes": [{"nodes": [0, 2]}],
        "nodes": [
            {
                "translation": [2, 1, -1],
                "rotation": [0, math.sqrt(0.5), 0, math.sqrt(0.5)],
                "children": [1],
            },
            {"scale": [2, 3, 4], "mesh": 0},
            {"mesh": 0},
        ],
        "bufferViews": [
            {"buffer": 0, "byteLength": 64, "byteStride": 16},
            {"buffer": 0, "byteOffset": 64, "byteLength": 6},
        ],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "type": "VEC3", "count": 4},
            {"bufferView": 1, "componentType": 5123, "type": "SCALAR", "count": 3},
        ],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1}] * 2}],
    }
    rows = observe(doc, tail, [])
    assert len(rows[1]["primitives"]) == 2
    assert rows[1]["primitives"][0]["max"] == pytest.approx([2, 3, 4])
    assert rows[2]["primitives"][0]["max"] == [1, 0, 1]
    doc["nodes"][0]["children"].append(2)
    with pytest.raises(ValueError, match="tree"):
        observe(doc, tail, [])


def test_column_major_matrix():
    assert np.allclose(
        matrix({"matrix": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 2, 3, 4, 1]}),
        matrix({"translation": [2, 3, 4]}),
    )
    with pytest.raises(ValueError, match="both"):
        matrix({"matrix": [], "translation": [0, 0, 0]})
