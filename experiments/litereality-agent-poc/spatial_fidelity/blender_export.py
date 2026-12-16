"""Blender-side exporter for measured, evaluated compiled-scene geometry.

Run with ``blender -b Room.blend --python blender_export.py -- ROOM.blend room_layout.json evidence.json``.
Only semantic IDs and relationships are read from room_layout.json; every spatial value is
measured from evaluated mesh vertices and evaluated world matrices in the saved .blend.
"""
from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path


def _jsonable(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if hasattr(value, "to_list"):
        return value.to_list()
    return str(value)


def _sha(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return "sha256:" + digest.hexdigest()


def _convex_hull(points):
    points = sorted(set((float(p[0]), float(p[1])) for p in points))
    if len(points) < 3:
        return []
    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower = []
    for point in points:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], point) <= 0:
            lower.pop()
        lower.append(point)
    upper = []
    for point in reversed(points):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], point) <= 0:
            upper.pop()
        upper.append(point)
    return [list(point) for point in lower[:-1] + upper[:-1]]


def _wall_visual_measurement(source_points, visual_points):
    """Compare a visible wall shell in a frame inferred from its measured world mesh.

    Room authoring may bake an object's rotation into its vertices and reset its object
    matrix. The world geometry is unchanged, but the object matrix no longer carries
    the wall's tangent/normal axes. Infer the horizontal tangent from the source mesh
    itself so equivalent baked and unbaked representations get the same measurement.
    """
    source = [tuple(float(value) for value in point[:3]) for point in source_points]
    visual = [tuple(float(value) for value in point[:3]) for point in visual_points]
    if len(source) < 3 or len(visual) < 3:
        return None

    mean_x = sum(point[0] for point in source) / len(source)
    mean_y = sum(point[1] for point in source) / len(source)
    xx = sum((point[0] - mean_x) ** 2 for point in source)
    yy = sum((point[1] - mean_y) ** 2 for point in source)
    xy = sum((point[0] - mean_x) * (point[1] - mean_y) for point in source)
    if xx + yy < 1e-12:
        return None

    angle = 0.5 * math.atan2(2.0 * xy, xx - yy)
    tangent = (math.cos(angle), math.sin(angle), 0.0)
    normal = (-tangent[1], tangent[0], 0.0)
    axes = (tangent, normal, (0.0, 0.0, 1.0))

    def bounds(points):
        projected = [
            [point[0] * axis[0] + point[1] * axis[1] + point[2] * axis[2] for point in points]
            for axis in axes
        ]
        return [(min(values), max(values)) for values in projected]

    source_bounds = bounds(source)
    visual_bounds = bounds(visual)
    tangent_change = max(
        abs(visual_bounds[axis][side] - source_bounds[axis][side])
        for axis in (0, 2)
        for side in (0, 1)
    )
    normal_deltas = (
        visual_bounds[1][0] - source_bounds[1][0],
        visual_bounds[1][1] - source_bounds[1][1],
    )
    retained_face = min(abs(value) for value in normal_deltas)
    outward_extension = max(abs(value) for value in normal_deltas)
    source_thickness = source_bounds[1][1] - source_bounds[1][0]
    visual_thickness = visual_bounds[1][1] - visual_bounds[1][0]
    unchanged = abs(visual_thickness - source_thickness) <= 0.005
    thickened_outward = retained_face <= 0.005 and 0.09 <= outward_extension <= 0.105
    return {
        "passed": tangent_change <= 0.005 and (unchanged or thickened_outward),
        "tangent_change": tangent_change,
        "source_thickness": source_thickness,
        "visual_thickness": visual_thickness,
        "retained_face": retained_face,
        "outward_extension": outward_extension,
    }


def _order_boundary_edges(edges):
    """Return a measured mesh perimeter ring; reject open or branching boundaries."""
    adjacency = {}
    point_by_key = {}
    def key(point):
        return tuple(round(float(value), 7) for value in point[:2])
    for left, right in edges:
        a, b = key(left), key(right)
        if a == b:
            continue
        point_by_key[a], point_by_key[b] = [float(left[0]), float(left[1])], [float(right[0]), float(right[1])]
        adjacency.setdefault(a, []).append(b)
        adjacency.setdefault(b, []).append(a)
    if len(adjacency) < 3 or any(len(neighbors) != 2 for neighbors in adjacency.values()):
        return []
    start = min(adjacency)
    ring = [start]
    previous = None
    current = start
    while True:
        choices = [item for item in adjacency[current] if item != previous]
        if not choices:
            return []
        next_point = choices[0]
        if next_point == start:
            break
        if next_point in ring:
            return []
        ring.append(next_point)
        previous, current = current, next_point
        if len(ring) > len(adjacency):
            return []
    return [point_by_key[item] for item in ring] if len(ring) == len(adjacency) else []


def export(blend_path, layout_path, manifest_path, output_path):
    import bpy
    from mathutils import Vector

    blend_path, layout_path, manifest_path, output_path = map(Path, (blend_path, layout_path, manifest_path, output_path))
    if not blend_path.is_file() or not layout_path.is_file() or not manifest_path.is_file():
        raise RuntimeError("compiled blend, room_layout.json and manifest.json are all required")
    if Path(bpy.data.filepath).resolve() != blend_path.resolve():
        raise RuntimeError("Blender loaded a different .blend file than the requested evidence artifact")
    layout = json.loads(layout_path.read_text(encoding="utf-8"))
    frame = layout.get("coordinate_frame") or {}
    if frame.get("units") != "meters" or frame.get("up") != "Z":
        raise RuntimeError("compiled scene must use the declared Blender Z-up meter coordinate frame")
    if abs(float(bpy.context.scene.unit_settings.scale_length) - 1.0) > 1e-9:
        raise RuntimeError("compiled Blender scene unit scale is not 1.0 meter per scene unit")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assets = {Path(row.get("glb", "")).name: row for row in manifest.get("assets", []) if isinstance(row, dict)}
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = {obj.name: obj.evaluated_get(depsgraph) for obj in bpy.data.objects}
    mapping = {}
    for row in layout.get("objects", []):
        if not isinstance(row, dict) or not row.get("id"):
            raise RuntimeError("room_layout.json contains an object without a stable id")
        mapping[str(row["id"])] = row

    snapshot = {"schema": "room-twin-spatial-snapshot/v1",
                "coordinate_frame": {"units": "meters", "up": "Z", "axes": "blender"},
                "source_id": layout.get("scene", "compiled"), "objects": {}, "walls": {},
                "openings": {}, "floors": {}, "diagnostics": [], "evidence": "evaluated_blender_meshes"}

    def measured(root_name, entity_id, category, semantic):
        root_source = bpy.data.objects.get(root_name)
        if root_source is None or root_name not in evaluated:
            snapshot["diagnostics"].append({"severity": "blocking", "code": "compiled_object_missing", "entity": entity_id,
                                            "detail": f"no Blender object or hierarchy root named {root_name!r}"})
            return None
        declared_parent = semantic.get("attached_to")
        measured_parent = root_source.get("attached_to")
        if not measured_parent and root_source.parent:
            measured_parent = root_source.parent.get("room_id") or root_source.parent.name
        if declared_parent is not None and str(declared_parent) != str(measured_parent):
            snapshot["diagnostics"].append({"severity": "blocking", "code": "compiled_relationship_mismatch", "entity": entity_id,
                                            "detail": f"layout associates with {declared_parent!r}, compiled object metadata associates with {measured_parent!r}"})
        if root_source.get("semantic_role") == "opening_aperture" and root_source.parent:
            handle_parent = root_source.parent.get("attached_to")
            if declared_parent is not None and str(handle_parent) != str(declared_parent):
                snapshot["diagnostics"].append({"severity": "blocking", "code": "compiled_relationship_mismatch", "entity": entity_id,
                                                "detail": f"opening handle associates with {handle_parent!r}, expected parent wall {declared_parent!r}"})
        descendants = [root_source]
        pending_children = list(root_source.children)
        while pending_children:
            child = pending_children.pop()
            if child.get("semantic_role") == "opening_aperture":
                continue
            # Opening and fixture handles can be parented to a wall to preserve their
            # attachment. Their mesh geometry is measured under their own identity, not
            # folded into the structural wall thickness or endpoints.
            if category == "wall" and child.get("room_id"):
                continue
            descendants.append(child)
            pending_children.extend(child.children)
        world_points = []
        floor_boundary_edges = []
        horizontal_floor_faces = []
        mesh_records = []
        for source in descendants:
            obj = evaluated.get(source.name, source)
            if obj.type != "MESH":
                continue
            mesh = obj.to_mesh()
            if mesh is None:
                continue
            try:
                mesh.calc_loop_triangles()
                matrix = obj.matrix_world
                for vertex in mesh.vertices:
                    world = matrix @ vertex.co
                    world_points.append((float(world.x), float(world.y), float(world.z)))
                if category == "floor":
                    normal_matrix = matrix.to_3x3().inverted().transposed()
                    for polygon in mesh.polygons:
                        world_normal = normal_matrix @ polygon.normal
                        if world_normal.length and abs(world_normal.normalized().z) > 0.999:
                            horizontal_floor_faces.append([
                                tuple(matrix @ mesh.vertices[index].co) for index in polygon.vertices
                            ])
                        if world_normal.length and world_normal.normalized().z > 0.999:
                            for index, left in enumerate(polygon.vertices):
                                right = polygon.vertices[(index + 1) % len(polygon.vertices)]
                                a = matrix @ mesh.vertices[left].co
                                b = matrix @ mesh.vertices[right].co
                                floor_boundary_edges.append(((float(a.x), float(a.y), float(a.z)),
                                                             (float(b.x), float(b.y), float(b.z))))
                mesh_records.append({"object": source.name, "vertices": len(mesh.vertices),
                                     "triangles": len(mesh.loop_triangles),
                                     "evaluated_matrix_world": [[float(matrix[r][c]) for c in range(4)] for r in range(4)]})
            finally:
                obj.to_mesh_clear()
        if not world_points:
            snapshot["diagnostics"].append({"severity": "blocking", "code": "compiled_mesh_missing", "entity": entity_id,
                                            "detail": "compiled hierarchy contains no evaluated mesh vertices"})
            return None
        matrix = evaluated[root_name].matrix_world
        axes = [Vector((matrix[0][i], matrix[1][i], matrix[2][i])) for i in range(3)]
        scales = [axis.length for axis in axes]
        if min(scales) < 1e-10:
            raise RuntimeError(f"{entity_id}: singular world transform")
        axes = [axis.normalized() for axis in axes]
        # Reject shear: a single oriented box cannot faithfully describe such a transform.
        if any(abs(axes[i].dot(axes[j])) > 1e-4 for i in range(3) for j in range(i + 1, 3)):
            snapshot["diagnostics"].append({"severity": "blocking", "code": "compiled_transform_shear", "entity": entity_id,
                                            "detail": "evaluated world transform contains shear"})
            return None
        origin = matrix.translation
        projections = [[(Vector(p) - origin).dot(axes[i]) for p in world_points] for i in range(3)]
        mins, maxs = [min(v) for v in projections], [max(v) for v in projections]
        local_center = [(mins[i] + maxs[i]) / 2 for i in range(3)]
        center = origin + sum((axes[i] * local_center[i] for i in range(3)), Vector())
        dimensions = [maxs[i] - mins[i] for i in range(3)]
        world_min = [min(p[i] for p in world_points) for i in range(3)]
        world_max = [max(p[i] for p in world_points) for i in range(3)]
        rotation = [[float(axes[c][r]) for c in range(3)] for r in range(3)]
        record = {"id": entity_id, "category": category, "position": [float(center.x), float(center.y), float(center.z)],
                  "dimensions": dimensions, "rotation_matrix": rotation, "geometry_quality": "oriented_local",
                  "world_transform": [[float(matrix[r][c]) for c in range(4)] for r in range(4)],
                  "local_bounds_center": local_center, "mesh_hierarchy": mesh_records,
                  "measured_world_bounds": {"min": world_min, "max": world_max},
                  "_world_points": world_points,
                  "attached_to": semantic.get("attached_to"), "rests_on": semantic.get("rests_on"),
                  "source_glb": semantic.get("source_glb")}
        if category == "floor":
            # Retain only top-surface mesh boundary edges, so concave floor plans are not
            # replaced by a convex hull or by an intended recipe polygon.
            from collections import Counter
            counts = Counter(tuple(sorted((tuple(edge[0]), tuple(edge[1])))) for edge in floor_boundary_edges)
            record["_floor_boundary_edges"] = [edge for edge in floor_boundary_edges
                                                if counts[tuple(sorted((tuple(edge[0]), tuple(edge[1]))))] == 1]
            if horizontal_floor_faces:
                highest = max(point[2] for face in horizontal_floor_faces for point in face)
                record["_floor_surface"] = [[list(point[:2]) for point in face] for face in horizontal_floor_faces
                                             if max(point[2] for point in face) >= highest - 0.001]
                record["_floor_surface_elevation"] = highest
        return record

    def check_opening_cutout(opening_id, marker_name, wall_name, aperture):
        """Ray-test evaluated wall geometry across the measured aperture interior."""
        from mathutils.bvhtree import BVHTree

        marker = evaluated.get(marker_name)
        wall_names = [wall_name] if wall_name else []
        visual_wall_name = str(wall_name) + "_Visual" if wall_name else None
        if visual_wall_name and bpy.data.objects.get(visual_wall_name) is not None:
            wall_names.append(visual_wall_name)
        if not wall_names or any(bpy.data.objects.get(name) is None for name in wall_names) or marker is None:
            snapshot["diagnostics"].append({
                "severity": "blocking", "code": "opening_cutout_evidence_missing", "entity": opening_id,
                "detail": "opening aperture or its declared parent wall is missing from the compiled scene",
            })
            return
        wall_trees = []
        for check_wall_name in wall_names:
            wall = bpy.data.objects[check_wall_name]
            try:
                wall_eval = evaluated.get(check_wall_name, wall)
                tree = BVHTree.FromObject(wall_eval, depsgraph, epsilon=1e-6)
            except Exception as exc:
                snapshot["diagnostics"].append({
                    "severity": "blocking", "code": "opening_cutout_evidence_invalid", "entity": opening_id,
                    "detail": f"could not build evaluated wall ray index for {check_wall_name!r}: {exc}",
                })
                return
            if tree is None:
                snapshot["diagnostics"].append({
                    "severity": "blocking", "code": "opening_cutout_evidence_invalid", "entity": opening_id,
                    "detail": f"wall {check_wall_name!r} has no evaluated surface for the opening cutout check",
                })
                return
            wall_trees.append((check_wall_name, wall_eval, tree, wall_eval.matrix_world.inverted()))
        matrix = marker.matrix_world
        center = matrix.translation
        width_axis = matrix.to_3x3().col[0].normalized()
        depth_axis = matrix.to_3x3().col[1].normalized()
        up_axis = matrix.to_3x3().col[2].normalized()
        width, _, height = aperture["dimensions"]
        samples = []
        observations = []
        # Sample near both jambs so a moved marker cannot remain falsely clear while
        # every ray still happens to fit inside the original opening.
        for across in (-0.45, 0.0, 0.45):
            for vertical in (-0.25, 0.0, 0.25):
                point = center + width_axis * (width * across) + up_axis * (height * vertical)
                origin = point + depth_axis * 1.0
                for check_wall_name, wall_eval, tree, wall_inverse in wall_trees:
                    local_origin = wall_inverse @ origin
                    local_direction = wall_inverse.to_3x3() @ -depth_axis
                    direction_scale = local_direction.length
                    if direction_scale < 1e-10:
                        snapshot["diagnostics"].append({
                            "severity": "blocking", "code": "opening_cutout_evidence_invalid", "entity": opening_id,
                            "detail": "parent wall transform collapses the aperture ray direction",
                        })
                        return
                    hit, _normal, _face, _local_distance = tree.ray_cast(
                        local_origin, local_direction.normalized(), 2.0 * direction_scale
                    )
                    distance = ((wall_eval.matrix_world @ hit) - origin).length if hit is not None else None
                    observations.append({"wall": check_wall_name, "offset_width": across,
                                         "offset_height": vertical, "hit": hit is not None,
                                         "hit_distance_m": float(distance) if distance is not None else None})
                    if hit is not None and distance is not None:
                        samples.append({"wall": check_wall_name, "offset_width": across,
                                        "offset_height": vertical, "hit_distance_m": float(distance)})
        aperture["cutout_validation"] = {"passed": not samples, "ray_samples_per_wall": 9,
                                          "wall_meshes": wall_names,
                                          "observations": observations}
        if samples:
            snapshot["diagnostics"].append({
                "severity": "blocking", "code": "opening_cutout_blocked", "entity": opening_id,
                "detail": f"evaluated parent wall {wall_name!r} intersects {len(samples)}/9 interior aperture rays",
            })

    def check_wall_visual(name, source_wall_name):
        """Permit the visible 100 mm shell only when it extends away from State B."""
        source_wall = snapshot["walls"].get(source_wall_name)
        semantic = bpy.data.objects.get(source_wall_name)
        visual_obj = bpy.data.objects.get(name)
        if source_wall is None or semantic is None or visual_obj is None or not source_wall.get("_world_points"):
            snapshot["diagnostics"].append({"severity": "blocking", "code": "wall_visual_evidence_missing",
                                            "entity": source_wall_name,
                                            "detail": f"visible wall shell {name!r} has no matched measured State B wall"})
            return
        visual = measured(name, name + "__visual", "wall_visual", visual_obj)
        if visual is None:
            return
        visual_points = visual.get("_world_points", [])
        source_points = source_wall["_world_points"]
        if not visual_points:
            snapshot["diagnostics"].append({"severity": "blocking", "code": "wall_visual_evidence_missing",
                                            "entity": source_wall_name,
                                            "detail": "visible wall shell contains no evaluated mesh points"})
            return
        measurement = _wall_visual_measurement(source_points, visual_points)
        if measurement is None:
            snapshot["diagnostics"].append({"severity": "blocking", "code": "wall_visual_evidence_missing",
                                            "entity": source_wall_name,
                                            "detail": "visible wall shell has degenerate measured world geometry"})
            return
        if not measurement["passed"]:
            snapshot["diagnostics"].append({"severity": "blocking", "code": "wall_visual_deviation",
                                            "entity": source_wall_name,
                                            "detail": "visible wall shell changes State B endpoints or adds thickness toward the room",
                                            "measurement": measurement})
        visual_obj_source = bpy.data.objects.get(name)
        if visual_obj_source.hide_render:
            snapshot["diagnostics"].append({"severity": "blocking", "code": "wall_visual_hidden",
                                            "entity": source_wall_name,
                                            "detail": "visible wall shell is marked hidden from rendering"})

    def add_floor(row, identity):
        snapshot["floors"][identity] = row
        bounds = row["measured_world_bounds"]
        previous = snapshot.get("floor_bounds_xy")
        current = [bounds["min"][0], bounds["max"][0], bounds["min"][1], bounds["max"][1]]
        if previous is not None:
            current = [min(previous[0], current[0]), max(previous[1], current[1]),
                       min(previous[2], current[2]), max(previous[3], current[3])]
        snapshot["floor_bounds_xy"] = current
        snapshot["floor_polygon"] = _order_boundary_edges(row.get("_floor_boundary_edges", []))
        elevation = row.get("_floor_surface_elevation", row["position"][2])
        snapshot["floor_elevation"] = max(elevation, snapshot.get("floor_elevation", elevation))
        if row.get("_floor_surface"):
            snapshot.setdefault("floor_surface", []).extend(row["_floor_surface"])

    for identity, semantic in sorted(mapping.items()):
        category = semantic.get("category", "unknown")
        is_opening = category in {"door", "window", "opening"}
        geometry_root = identity + "_Aperture" if is_opening else identity
        if is_opening and bpy.data.objects.get(geometry_root) is None:
            snapshot["diagnostics"].append({"severity": "blocking", "code": "compiled_aperture_missing",
                                            "entity": identity,
                                            "detail": f"semantic opening geometry {geometry_root!r} is missing"})
            continue
        row = measured(geometry_root, identity, category, semantic)
        if row:
            asset = assets.get(Path(str(semantic.get("source_glb", f"{identity}.glb"))).name)
            if asset:
                targets = asset.get("represents_prims") or ([asset["maps_to_prim"]] if asset.get("maps_to_prim") else [])
                row["source_glb"] = asset.get("glb")
                row["asset_identity"] = asset.get("object")
                row["merged_members"] = {str(target): True for target in targets if str(target) != identity}
            if category == "wall":
                width, thickness, height = row["dimensions"]
                axis = [row["rotation_matrix"][i][0] for i in range(3)]
                row.update({"height": height, "thickness": thickness,
                            "start": [row["position"][i] - axis[i] * width / 2 for i in range(3)],
                            "end": [row["position"][i] + axis[i] * width / 2 for i in range(3)]})
                snapshot["walls"][identity] = row
            elif category in {"door", "window", "opening"}:
                row.update({"width": row["dimensions"][0], "height": row["dimensions"][2],
                            "sill": row["measured_world_bounds"]["min"][2],
                            "parent_wall": semantic.get("attached_to") or _jsonable(bpy.data.objects[geometry_root].get("attached_to"))})
                snapshot["openings"][identity] = row
                check_opening_cutout(identity, geometry_root, row.get("parent_wall"), row)
                visual = measured(identity, identity + "__visual", "object", semantic)
                if visual:
                    # Door/window GLBs intentionally cover the cut rim by 10%. Keep that
                    # documented visual allowance while anchoring the actual aperture marker
                    # to the same semantic handle and protecting its center and sill.
                    axes = [Vector([row["rotation_matrix"][r][c] for r in range(3)]) for c in range(3)]
                    delta = Vector(visual["position"]) - Vector(row["position"])
                    across = abs(delta.dot(axes[0]))
                    through = abs(delta.dot(axes[1]))
                    visual_bounds = visual["measured_world_bounds"]
                    aperture_bounds = row["measured_world_bounds"]
                    bottom_delta = abs(visual_bounds["min"][2] - aperture_bounds["min"][2])
                    width_ratio = visual["dimensions"][0] / max(row["width"], 1e-9)
                    height_ratio = visual["dimensions"][2] / max(row["height"], 1e-9)
                    valid_visual = across <= 0.005 and through <= 0.05 and 0.8 <= width_ratio <= 1.12 and 0.8 <= height_ratio <= 1.12
                    if category == "door":
                        valid_visual = valid_visual and bottom_delta <= 0.005
                    else:
                        valid_visual = valid_visual and abs(delta.z) <= 0.005
                    if not valid_visual:
                        snapshot["diagnostics"].append({"severity": "blocking", "code": "opening_visual_alignment",
                                                        "entity": identity,
                                                        "detail": "opening visual model is detached from its aperture or exceeds the documented 10% rim-cover allowance"})
            elif category == "floor":
                add_floor(row, identity)
            elif category == "ceiling":
                bounds = row["measured_world_bounds"]
                snapshot["ceiling_elevation"] = bounds["min"][2]
            else:
                snapshot["objects"][identity] = row
    # Export every named architectural mesh, including opening cutters/assemblies. The source
    # names establish identity and associations; their geometry still comes solely from Blender.
    floor_z = None
    for name in sorted(evaluated):
        obj = evaluated[name]
        if obj.get("semantic_role") == "opening_aperture":
            continue
        parent = obj.parent
        while parent is not None:
            if parent.name in mapping and parent.get("room_id"):
                # This mesh is already included in the measured geometry of its stable
                # mapped handle. Do not report GLB subparts as duplicate candidate entities.
                break
            parent = parent.parent
        if parent is not None:
            continue
        category = str(obj.get("category", ""))
        if obj.get("semantic_role") == "wall_visual":
            check_wall_visual(name, str(obj.get("source_wall", "")))
            continue
        if name in mapping or not (name.startswith(("Wall", "Floor", "Ceiling", "Door", "Window", "Opening"))
                                  or category in {"wall", "floor", "door", "window", "opening"}):
            continue
        category = category or next((p for p in ("wall", "floor", "door", "window", "opening")
                                     if name.lower().startswith(p)), "unknown")
        row = measured(name, name, category, obj)
        if not row:
            continue
        row["source_uuid"] = _jsonable(obj.get("source_uuid"))
        if category == "wall":
            width, thickness, height = row["dimensions"]
            axis = [row["rotation_matrix"][i][0] for i in range(3)]
            row.update({"height": height, "thickness": thickness,
                        "start": [row["position"][i] - axis[i] * width / 2 for i in range(3)],
                        "end": [row["position"][i] + axis[i] * width / 2 for i in range(3)]})
            snapshot["walls"][name] = row
        elif category in {"door", "window", "opening"}:
            row.update({"width": row["dimensions"][0], "height": row["dimensions"][2],
                        "sill": row["position"][2] - row["dimensions"][2] / 2,
                        "parent_wall": _jsonable(obj.get("attached_to") or obj.parent.get("room_id") if obj.parent else obj.get("attached_to"))})
            snapshot["openings"][name] = row
        elif category == "floor":
            add_floor(row, name)
        elif category == "ceiling":
            snapshot["ceiling_elevation"] = row["position"][2] - row["dimensions"][2] / 2

    floor_z = snapshot.get("floor_elevation", floor_z)
    if floor_z is not None:
        for opening in snapshot["openings"].values():
            opening["sill"] -= floor_z
    for opening in snapshot["openings"].values():
        parent = snapshot["walls"].get(opening.get("parent_wall"))
        if parent:
            start, end = parent["start"], parent["end"]
            axis = [end[i] - start[i] for i in range(3)]
            length = math.sqrt(sum(v * v for v in axis))
            if length > 1e-10:
                opening["wall_offset"] = sum((opening["position"][i] - start[i]) * axis[i] / length for i in range(3))
    for collection in ("objects", "walls", "openings", "floors"):
        for row in snapshot[collection].values():
            row.pop("_world_points", None)
            row.pop("_floor_boundary_edges", None)
            row.pop("_floor_surface", None)
            row.pop("_floor_surface_elevation", None)

    payload = {"schema": "room-twin-compiled-spatial-evidence/v1",
               "artifact": {"path": blend_path.name, "sha256": _sha(blend_path)},
               "layout_sha256": _sha(layout_path), "manifest_sha256": _sha(manifest_path), "snapshot": snapshot}
    output_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = output_path.with_suffix(output_path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(output_path)
    return payload


if __name__ == "__main__":
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[-3:]
    if len(args) != 4:
        raise SystemExit("expected Room.blend room_layout.json manifest.json output.json")
    export(*args)
