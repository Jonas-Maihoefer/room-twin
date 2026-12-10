import numpy as np
import trimesh


def test_trimesh_contains_supports_upstream_roomplan_wall_hole_check():
    mesh = trimesh.creation.box(extents=(2.0, 2.0, 2.0))
    points = np.array(((0.0, 0.0, 0.0), (3.0, 0.0, 0.0)))

    assert mesh.contains(points).tolist() == [True, False]
