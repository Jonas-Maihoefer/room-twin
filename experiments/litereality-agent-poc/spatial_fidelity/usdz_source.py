"""Read source geometry directly from a parametric RoomPlan USDZ."""

import math
import re
from pathlib import Path

from .core import from_roomplan


def read_roomplan_usdz(path: Path, *, source_id: str, fingerprints: dict) -> dict:
    from pxr import Gf, Usd, UsdGeom

    stage = Usd.Stage.Open(str(path))
    if not stage or UsdGeom.GetStageUpAxis(stage) != UsdGeom.Tokens.y:
        raise ValueError(f"Expected a Y-up RoomPlan USDZ: {path}")
    meters = UsdGeom.GetStageMetersPerUnit(stage)
    if not math.isfinite(meters) or meters <= 0:
        raise ValueError(f"USDZ has an invalid unit scale: {path}")
    cache = UsdGeom.XformCache()
    room = {kind: [] for kind in ("objects", "walls", "floors", "doors", "windows", "openings")}
    identity_map = {}
    walls_by_group = {}
    opening_groups = []
    floor_points = []
    floor_faces = []
    bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_])
    for prim in stage.Traverse():
        parent_names = set(str(prim.GetPath()).split("/")[:-1])
        if "Parametric_grp" not in parent_names or not prim.IsA(UsdGeom.Boundable):
            continue
        name = prim.GetName()
        identifier = str(prim.GetPath())
        if name in identity_map.values():
            raise ValueError(f"Duplicate parametric identity {name} in {path}")
        identity_map[identifier] = name
        world = cache.GetLocalToWorldTransform(prim)
        if "Floor_grp" in parent_names and prim.IsA(UsdGeom.Mesh):
            mesh = UsdGeom.Mesh(prim)
            points = [list(world.Transform(Gf.Vec3d(*p)) * meters) for p in mesh.GetPointsAttr().Get()]
            if not points:
                raise ValueError(f"Empty RoomPlan floor mesh: {identifier}")
            indices = list(mesh.GetFaceVertexIndicesAttr().Get())
            start = 0
            for count in mesh.GetFaceVertexCountsAttr().Get():
                face = indices[start:start + count]
                if len(face) < 3 or any(index < 0 or index >= len(points) for index in face):
                    raise ValueError(f"Invalid RoomPlan floor topology: {identifier}")
                floor_faces.append([len(floor_points) + index for index in face])
                start += count
            if start != len(indices):
                raise ValueError(f"Invalid RoomPlan floor index count: {identifier}")
            floor_points.extend(points)
            continue

        match = re.fullmatch(r"(Wall|Door|Window|Opening)\d+", name)
        if "Arch_grp" in parent_names and match:
            category = match[1].lower()
            collection = category + "s"
        elif "Object_grp" in parent_names:
            collection = "objects"
            category = name.rstrip("0123456789").lower()
        else:
            raise ValueError(f"Unsupported RoomPlan parametric geometry: {identifier}")
        extent = bounds.ComputeUntransformedBound(prim).ComputeAlignedRange()
        if extent.IsEmpty():
            raise ValueError(f"Empty RoomPlan bounds: {identifier}")
        center = world.Transform(extent.GetMidpoint()) * meters
        lengths = [math.hypot(*(world[i][j] for j in range(3))) for i in range(3)]
        if any(length <= 0 for length in lengths):
            raise ValueError(f"Singular RoomPlan transform: {identifier}")
        transform = [world[i][j] / lengths[i] if j < 3 else 0.0 for i in range(3) for j in range(4)]
        transform.extend([*center, 1.0])
        item = {"identifier": identifier, "transform": transform, "category": {category: {}},
                "dimensions": [lengths[i] * meters * extent.GetSize()[i] for i in range(3)]}
        room[collection].append(item)
        group = str(prim.GetParent().GetPath())
        if category == "wall":
            if group in walls_by_group:
                raise ValueError(f"Ambiguous RoomPlan wall group: {group}")
            walls_by_group[group] = identifier
        elif collection != "objects":
            opening_groups.append((item, group))
    if not room["walls"] or not floor_points or not floor_faces:
        raise ValueError(f"RoomPlan USDZ is missing walls or floor geometry: {path}")
    for opening, group in opening_groups:
        if group not in walls_by_group:
            raise ValueError(f"RoomPlan opening has no parent wall: {opening['identifier']}")
        opening["parentIdentifier"] = walls_by_group[group]

    snapshot = from_roomplan(room, source_id=source_id, identity_map=identity_map,
                             source_fingerprints=fingerprints)
    canonical_floor = [[x, -z, y] for x, y, z in floor_points]
    snapshot["floor_elevation"] = max(point[2] for point in canonical_floor)
    snapshot["floor_bounds_xy"] = [min(point[0] for point in canonical_floor),
                                   max(point[0] for point in canonical_floor),
                                   min(point[1] for point in canonical_floor),
                                   max(point[1] for point in canonical_floor)]
    snapshot["floor_geometry_quality"] = "measured_mesh_surface"
    snapshot["floor_surface"] = [[canonical_floor[index][:2] for index in face] for face in floor_faces]
    snapshot["ceiling_elevation"] = max(
        wall["position"][2] + wall["dimensions"][2] * abs(wall["rotation_matrix"][2][2]) / 2
        for wall in snapshot["walls"].values()
    )
    for opening in snapshot["openings"].values():
        opening["sill"] = opening["position"][2] - opening["height"] / 2 - snapshot["floor_elevation"]
    return snapshot
