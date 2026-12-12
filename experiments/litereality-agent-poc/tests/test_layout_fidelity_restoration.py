import math

import pytest

from install_upstream import _install_shell_geometry_fix, _remove_layout_fidelity_clamp


def _legacy_clamp_source():
    return '''import math
def _room_twin_clamp_fidelity(shell, baseline, max_horizontal=0.59):
    """Keep deterministic repairs inside the existing 0.6 m scan-fidelity gate."""
    originals = dict(baseline["objects"])
    for obj in baseline["objects"].values():
        originals.update(obj.get("merged_members", {}))
    for object_id, obj in shell["objects"].items():
        original = originals.get(object_id)
        if original is None:
            continue
        dx = obj["center"][0] - original["center"][0]
        dy = obj["center"][1] - original["center"][1]
        distance = math.hypot(dx, dy)
        if distance > max_horizontal:
            scale = max_horizontal / distance
            obj["center"][0] = round(original["center"][0] + dx * scale, 4)
            obj["center"][1] = round(original["center"][1] + dy * scale, 4)
    return shell


def solve(shell, baseline, *, use_agent, max_rounds=6):
    from .repair import repair
    current, moves, log = repair(shell)
    current = _room_twin_clamp_fidelity(current, baseline)
    return current, moves, log, {}
'''


def test_installer_migrates_existing_clamp_idempotently():
    source = _legacy_clamp_source()

    migrated = _remove_layout_fidelity_clamp(source, "converge.py")
    assert "_room_twin_clamp_fidelity" not in migrated
    assert "current, moves, log = repair(shell)\n" in migrated
    assert _remove_layout_fidelity_clamp(migrated, "converge.py") == migrated


def test_excessive_deterministic_candidate_is_not_clamped():
    baseline = [0.0, 0.0]
    proposed = [0.6008, 0.0]
    migrated = _remove_layout_fidelity_clamp(_legacy_clamp_source(), "converge.py")
    assert "max_horizontal" not in migrated
    assert math.dist(baseline, proposed) > 0.6
    # The upstream fidelity gate retains its pinned 0.6 m limit and will reject this
    # candidate; the Room Twin installer no longer rewrites it to 0.59 m.


def test_mesh_vertex_bounds_are_combined_with_transform_scale_and_center(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    extract = package / "room_ops" / "export" / "extract_shell.py"
    export = package / "room_ops" / "export" / "export_room.py"
    extract.parent.mkdir(parents=True)
    export.parent.mkdir(parents=True, exist_ok=True)
    extract.write_text('''def box_frame(o, prefer_long=True):
    cols = [o.matrix_world.to_3x3().col[i] for i in range(3)]
    L = [c.length for c in cols]
    vert = max(range(3), key=lambda i: abs(cols[i].normalized().z))
    horis = [i for i in range(3) if i != vert]
    if prefer_long:
        # walls: the long horizontal axis IS the wall direction — pick it.
        wi, di = horis if L[horis[0]] >= L[horis[1]] else horis[::-1]
    else:
        # objects: keep the object's OWN local axes (local X = wi). Picking by length
        # rotates objects whose local-Y is longer by 90° — that is the chair-orientation
        # bug. The local frame already carries the RoomPlan rotation; don't re-derive it.
        wi, di = horis[0], horis[1]
    up = cols[vert].normalized()
    if up.z < 0:
        up = -up
    wdir = Vector((cols[wi].x, cols[wi].y, 0.0))
    if wdir.length < 1e-6:
        wdir = Vector((1.0, 0.0, 0.0))
    wdir.normalize()
    return o.matrix_world.translation.copy(), up, wdir, up.cross(wdir), L[wi], L[di], L[vert]


def shell_loop(o):
    name = o.name
    c, up, wdir, ddir, W, D, H = box_frame(o)
''', encoding="utf-8")
    export.write_text('def main():\n    shell = extract_shell_json(usdz)\n', encoding="utf-8")

    _install_shell_geometry_fix(package)
    patched = extract.read_text(encoding="utf-8")
    _install_shell_geometry_fix(package)
    assert extract.read_text(encoding="utf-8") == patched
    assert '"semantic_shell.json"' in export.read_text(encoding="utf-8")

    # Keep this test independent of Blender by executing only box_frame with a tiny
    # mathutils-compatible vector and transform fixture.
    import ast

    class Vec:
        def __init__(self, values):
            self.values = tuple(float(v) for v in values)

        def __getitem__(self, index):
            return self.values[index]
        def __setitem__(self, index, value):
            values = list(self.values)
            values[index] = float(value)
            self.values = tuple(values)

        @property
        def x(self): return self.values[0]
        @property
        def y(self): return self.values[1]
        @property
        def z(self): return self.values[2]
        @property
        def length(self): return math.sqrt(sum(v * v for v in self.values))
        def normalized(self): return Vec(v / self.length for v in self.values)
        def normalize(self): self.values = self.normalized().values
        def __neg__(self): return Vec(-v for v in self.values)
        def __sub__(self, other): return Vec(a - b for a, b in zip(self.values, other.values))
        def __add__(self, other): return Vec(a + b for a, b in zip(self.values, other.values))
        def __mul__(self, scalar): return Vec(v * scalar for v in self.values)
        def cross(self, other):
            a, b, c = self.values
            d, e, f = other.values
            return Vec((b * f - c * e, c * d - a * f, a * e - b * d))
        def copy(self): return Vec(self.values)

    tree = ast.parse(patched)
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "box_frame")
    module = ast.Module(body=[function], type_ignores=[])
    namespace = {"Vector": Vec}
    exec(compile(module, str(extract), "exec"), namespace)

    class Matrix3:
        def __init__(self, columns): self.col = columns

    class Matrix4:
        def __init__(self, columns, translation): self.columns, self.translation = columns, translation
        def to_3x3(self): return Matrix3(self.columns)
        def __matmul__(self, local):
            return self.translation + sum((self.columns[i] * local[i] for i in range(3)), Vec((0, 0, 0)))

    class Mesh:
        def __init__(self, vertices): self.vertices = [type("Vertex", (), {"co": Vec(v)}) for v in vertices]

    class Obj:
        type = "MESH"
        name = "Door0"
        def __init__(self, vertices, columns, origin):
            self.data = Mesh(vertices)
            self.matrix_world = Matrix4(columns, Vec(origin))

    # Measured vertices (0.735 x 2.235 x 0.08 m), Y-up source mapped to Blender Z-up.
    mesh_vertices = [(x, y, z) for x in (-0.3675, 0.3675)
                     for y in (-1.1175, 1.1175) for z in (-0.08, 0.0)]
    columns = [Vec((1, 0, 0)), Vec((0, 0, 1)), Vec((0, -1, 0))]
    geometry = namespace["box_frame"](Obj(mesh_vertices, columns, (2, 0, 3)), prefer_long=False)
    assert geometry[0].values == pytest.approx((2.0, 0.04, 3.0))
    assert (geometry[4], geometry[5], geometry[6]) == pytest.approx((0.735, 0.08, 2.235))

    # A centered unit mesh scaled by its transform still yields the same dimensions.
    unit_vertices = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
    scaled_columns = [Vec((0.735, 0, 0)), Vec((0, 0, 2.235)), Vec((0, -0.08, 0))]
    scaled = namespace["box_frame"](Obj(unit_vertices, scaled_columns, (2, 0, 3)), prefer_long=False)
    assert (scaled[4], scaled[5], scaled[6]) == pytest.approx((0.735, 0.08, 2.235))

    # A wall's vertices can be one-sided and asymmetric in local plan coordinates.
    # Its RoomPlan transform origin remains the centerline while mesh bounds provide size.
    wall_vertices = [(x, y, z) for x in (0, 2) for y in (0, 2) for z in (-0.16, 0)]
    wall = namespace["box_frame"](
        Obj(wall_vertices, [Vec((1, 0, 0)), Vec((0, 0, 1)), Vec((0, -1, 0))], (5, 0, 6)),
        center_on_plane=True,
    )
    assert wall[0].values == pytest.approx((5, 0, 7))
    assert (wall[4], wall[5], wall[6]) == pytest.approx((2, 0.16, 2))


def test_kitchen_usdz_door_geometry_and_wall_mapping_match_roomplan():
    import json
    import re
    import zipfile
    from pathlib import Path

    scan = Path(__file__).resolve().parents[3] / "backend" / "testdata"
    room = json.loads((scan / "room.json").read_text(encoding="utf-8"))
    walls = {wall["identifier"]: f"Wall{index}" for index, wall in enumerate(room["walls"])}
    expected = {
        "Door0": ("Wall6", 0.7351, 2.2353),
        "Door1": ("Wall0", 0.9219, 2.2208),
    }
    with zipfile.ZipFile(scan / "room.usdz") as archive:
        for name, (wall_name, width, height) in expected.items():
            path = next(p for p in archive.namelist() if p.endswith(f"/{wall_name}/{name}.usda"))
            source = archive.read(path).decode("utf-8")
            points_match = re.search(r"point3f\[\] points = \[(.*?)\]", source, re.S)
            assert points_match
            coords = [tuple(map(float, item.split(","))) for item in
                      re.findall(r"\(([^()]*)\)", points_match.group(1))]
            extents = [max(p[i] for p in coords) - min(p[i] for p in coords) for i in range(3)]
            assert extents == pytest.approx((width, height, 0.08), abs=0.001)

            transform_start = source.index("matrix4d xformOp:transform =")
            transform_text = source[transform_start:].split("uniform token[] xformOpOrder", 1)[0]
            translation = [float(v) for v in re.findall(
                r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", transform_text)][-4:-1]
            door = next(item for item in room["doors"] if item["identifier"] in source)
            assert door["parentIdentifier"] in room["walls"][int(wall_name[4:])]["identifier"]
            assert walls[door["parentIdentifier"]] == wall_name
            assert translation == pytest.approx(door["transform"][12:15], abs=1e-5)
