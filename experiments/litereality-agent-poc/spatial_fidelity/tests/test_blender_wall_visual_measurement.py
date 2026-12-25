import math

import pytest

from spatial_fidelity.blender_export import _wall_visual_measurement


def wall_points(angle_degrees, normal_min=-0.0005, normal_max=0.0005, tangent_offset=0.0, height=2.7):
    angle = math.radians(angle_degrees)
    tangent = (math.cos(angle), math.sin(angle))
    normal = (-tangent[1], tangent[0])
    points = []
    for along in (-2.0, 2.0):
        along += tangent_offset
        for across in (normal_min, normal_max):
            for z in (0.0, height):
                points.append((
                    tangent[0] * along + normal[0] * across,
                    tangent[1] * along + normal[1] * across,
                    z,
                ))
    return points


@pytest.mark.parametrize("angle", [22.0, -37.0, 83.0])
def test_wall_visual_measurement_is_invariant_to_baked_object_rotation(angle):
    source = wall_points(angle)
    visual = wall_points(angle)

    measurement = _wall_visual_measurement(source, visual)

    assert measurement["passed"]
    assert measurement["tangent_change"] == pytest.approx(0.0, abs=1e-9)
    assert measurement["source_thickness"] == pytest.approx(0.001, abs=1e-9)


def test_rotated_wall_accepts_only_the_existing_outward_shell_allowance():
    source = wall_points(22.0)
    visual = wall_points(22.0, normal_min=-0.0005, normal_max=0.1005)

    measurement = _wall_visual_measurement(source, visual)

    assert measurement["passed"]
    assert measurement["outward_extension"] == pytest.approx(0.1, abs=1e-9)


@pytest.mark.parametrize("extension", [0.08, 0.11])
def test_rotated_wall_still_rejects_shells_outside_existing_thickness_bounds(extension):
    source = wall_points(22.0)
    visual = wall_points(22.0, normal_min=-0.0005, normal_max=0.0005 + extension)

    measurement = _wall_visual_measurement(source, visual)

    assert not measurement["passed"]


def test_rotated_wall_still_rejects_endpoint_changes_over_five_millimeters():
    source = wall_points(-37.0)
    visual = wall_points(-37.0, tangent_offset=0.006)

    measurement = _wall_visual_measurement(source, visual)

    assert not measurement["passed"]
    assert measurement["tangent_change"] == pytest.approx(0.006, abs=1e-9)


def test_wall_visual_measurement_requires_non_degenerate_world_geometry():
    assert _wall_visual_measurement([(0.0, 0.0, 0.0)] * 4, [(0.0, 0.0, 0.0)] * 4) is None
