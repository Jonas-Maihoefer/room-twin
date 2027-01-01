"""Canonical geometry, immutable baselines, and deterministic comparisons (stdlib only)."""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

SCHEMA = "room-twin-spatial-baseline/v1"
EPS = 1e-9


class BaselineError(ValueError):
    pass


def _finite(values: Any) -> bool:
    return isinstance(values, (list, tuple)) and all(isinstance(v, (int, float)) and not isinstance(v,bool) and math.isfinite(v) for v in values)


def _vec(values, n, label):
    if not _finite(values) or len(values) != n:
        raise ValueError(f"{label} must contain {n} finite numbers")
    return [float(v) for v in values]


def _matmul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _transpose(a):
    return [list(row) for row in zip(*a)]


def _orientation(transform, convention="column-major", axes="arkit_y_up"):
    if convention not in {"column-major","row-major"}: raise ValueError(f"unsupported matrix order {convention!r}")
    if axes not in {"arkit_y_up","blender_z_up"}: raise ValueError(f"unsupported coordinate axes {axes!r}")
    if not _finite(transform) or len(transform) != 16:
        raise ValueError("transform must be a finite 4x4 matrix")
    # RoomPlan/ARKit serializes SIMD matrices column-major. Matrices in canonical
    # snapshots are explicitly row-major. Convert the rotation basis ARKit->Blender.
    raw = [list(map(float, transform[i:i + 4])) for i in range(0, 16, 4)]
    m = _transpose(raw) if convention == "column-major" else raw
    r = [row[:3] for row in m[:3]]
    position=[m[i][3] for i in range(3)]
    if any(abs(m[3][i]) > 1e-6 for i in range(3)) or abs(m[3][3]-1)>1e-6:
        raise ValueError("transform must be affine with final row [0, 0, 0, 1]")
    # Reject singular and materially sheared bases. Scale is represented separately;
    # silently treating shear as a rotation would invent orientation evidence.
    cols=[[r[i][j] for i in range(3)] for j in range(3)]
    lengths=[math.sqrt(sum(x*x for x in col)) for col in cols]
    if any(x <= EPS for x in lengths): raise ValueError("transform rotation basis is singular")
    unit=[[r[i][j]/lengths[j] for j in range(3)] for i in range(3)]
    if any(abs(sum(unit[i][a]*unit[i][b] for i in range(3))) > 1e-3 for a in range(3) for b in range(a+1,3)):
        raise ValueError("transform rotation basis contains shear")
    if axes == "arkit_y_up":
        c = [[1, 0, 0], [0, 0, -1], [0, 1, 0]]  # (x,y,z)->(x,-z,y)
        r = _matmul(_matmul(c, r), _transpose(c))
        position=[position[0],-position[2],position[1]]
    return r, position


def normalize_transform(transform, *, matrix_order="column-major", axes="arkit_y_up", parent_transform=None):
    """Normalize a world 4x4 transform to Blender Z-up position/orientation.

    Use `matrix_order="row-major"` for row-major inputs. `axes` accepts `arkit_y_up`
    or `blender_z_up`. The returned position is a geometric origin; callers must
    translate object-origin transforms to geometric centers using their local bounds.
    """
    if axes not in {"arkit_y_up","blender_z_up"}: raise ValueError(f"unsupported coordinate axes {axes!r}")
    if matrix_order not in {"column-major","row-major"}: raise ValueError(f"unsupported matrix order {matrix_order!r}")
    if parent_transform is not None:
        def as_rows(v):
            if not _finite(v) or len(v)!=16: raise ValueError("parent/local transforms must contain 16 finite values")
            rows=[list(map(float,v[i:i+4])) for i in range(0,16,4)]
            return _transpose(rows) if matrix_order=="column-major" else rows
        world=_matmul4(as_rows(parent_transform),as_rows(transform))
        rows=_transpose(world) if matrix_order=="column-major" else world
        transform=[x for row in rows for x in row]
    rotation, position = _orientation(transform,convention=matrix_order,axes=axes)
    lengths=[math.sqrt(sum(rotation[i][j]*rotation[i][j] for i in range(3))) for j in range(3)]
    normalized=[[rotation[i][j]/(lengths[j] or 1.0) for j in range(3)] for i in range(3)]
    return {"position":position,"rotation_matrix":normalized,"scale":lengths}


def _matmul4(a,b):
    return [[sum(a[i][k]*b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _clean_snapshot(snapshot):
    out = dict(snapshot)
    out.setdefault("schema", "room-twin-spatial-snapshot/v1")
    out.setdefault("coordinate_frame", {"up": "Z", "units": "meters", "axes": "blender"})
    for collection in ("objects", "walls", "openings", "floors"):
        out.setdefault(collection, {})
    out.setdefault("diagnostics", [])
    return out


def from_roomplan(room: dict, *, source_id: str, metadata: dict | None = None,
                  identity_map: dict[str, str] | None = None, source_fingerprints: dict | None = None,
                  attachments: dict[str, dict] | None = None, matrix_order="column-major") -> dict:
    """Convert Apple RoomPlan JSON into metric Blender Z-up canonical geometry.

    identity_map maps RoomPlan UUID -> stable pipeline instance ID. Unmapped entities
    keep their UUID as ID; this preserves identity but does not guess semantic matches.
    """
    if not isinstance(room,dict): return _clean_snapshot({"source_id":source_id,"diagnostics":[{"severity":"blocking","code":"invalid_source","entity":None,"detail":"RoomPlan source must be a mapping"}]})
    identity_map = identity_map or {}
    attachments = attachments or {}
    snap = _clean_snapshot({"source_id": source_id, "source_fingerprints": source_fingerprints or {},
                            "coordinate_frame": {"units": "meters", "up": "Z", "axes": "blender",
                                                 "source_axes": "arkit_y_up", "matrix_order": matrix_order},
                            "objects": {}, "walls": {}, "openings": {}, "floors": {}, "diagnostics": []})
    def elements(key):
        val = room.get(key)
        if val is None:
            snap["diagnostics"].append({"severity": "blocking", "code": "missing_collection", "entity": key})
            return []
        if not isinstance(val, list):
            snap["diagnostics"].append({"severity": "blocking", "code": "invalid_collection", "entity": key})
            return []
        return val
    def common(item):
        if not isinstance(item,dict):
            snap["diagnostics"].append({"severity":"blocking","code":"invalid_entity","entity":None,"detail":"RoomPlan entity must be a mapping"}); return "",None
        uid = str(item.get("identifier", ""))
        if not uid:
            snap["diagnostics"].append({"severity": "blocking", "code": "missing_source_identity", "entity": None})
        try:
            rot, p = _orientation(item.get("transform"), convention=matrix_order, axes="arkit_y_up")
            dims = _vec(item.get("dimensions"), 3, "dimensions")
            size = [dims[0], dims[2], dims[1]]  # RoomPlan width,height,depth -> Blender width,depth,height
            if any(v < 0 for v in size): raise ValueError("dimensions cannot be negative")
            return uid, {"id": identity_map.get(uid, uid), "source_uuid": uid or None,
                         "position": p, "rotation_matrix": rot, "dimensions": size,
                         "category": next(iter(item.get("category", {})), "unknown"),
                         "parent_wall": identity_map.get(item.get("parentIdentifier"), item.get("parentIdentifier")),
                         "attachment": attachments.get(identity_map.get(uid, uid), attachments.get(uid)),
                         "confidence": next(iter(item.get("confidence", {})), None),
                         "geometry_quality": "oriented_local"}
        except (ValueError, TypeError, IndexError) as e:
            snap["diagnostics"].append({"severity": "blocking", "code": "invalid_geometry", "entity": uid or None, "detail": str(e)})
            return uid, None
    for item in elements("objects"):
        uid, g = common(item)
        if g:
            if g["id"] in snap["objects"]: snap["diagnostics"].append({"severity":"blocking","code":"duplicate_identity","entity":g["id"]})
            else: snap["objects"][g["id"]] = g
    for item in elements("walls"):
        uid, g = common(item)
        if not g: continue
        # RoomPlan local +X spans the measured wall width.
        xaxis = [g["rotation_matrix"][i][0] for i in range(3)]
        half = g["dimensions"][0] / 2
        g["start"] = [g["position"][i] - xaxis[i] * half for i in range(3)]
        g["end"] = [g["position"][i] + xaxis[i] * half for i in range(3)]
        g["thickness"] = g["dimensions"][1]
        g["height"] = g["dimensions"][2]
        if g["id"] in snap["walls"]: snap["diagnostics"].append({"severity":"blocking","code":"duplicate_identity","entity":g["id"]})
        else: snap["walls"][g["id"]] = g
    for item in elements("floors"):
        uid, g = common(item)
        if g:
            if g["id"] in snap["floors"]: snap["diagnostics"].append({"severity":"blocking","code":"duplicate_identity","entity":g["id"]}); continue
            snap["floors"][g["id"]] = g
            snap["floor_elevation"] = g["position"][2]
            xaxis=[g["rotation_matrix"][i][0] for i in range(3)]; yaxis=[g["rotation_matrix"][i][1] for i in range(3)]
            corners=[]
            for sx in (-.5,.5):
                for sy in (-.5,.5):
                    corners.append([g["position"][i]+sx*g["dimensions"][0]*xaxis[i]+sy*g["dimensions"][1]*yaxis[i] for i in range(3)])
            snap["floor_bounds_xy"]=[min(v[0] for v in corners),max(v[0] for v in corners),min(v[1] for v in corners),max(v[1] for v in corners)]
            # RoomPlan provides a rectangular measured floor extent here, not an arbitrary boundary.
            snap["floor_geometry_quality"] = "measured_bounds_only"
    for group in ("doors", "windows", "openings"):
        for item in elements(group):
            uid, g = common(item)
            if not g: continue
            w, d, h = g["dimensions"]
            sill = (g["position"][2] - h / 2 - snap["floor_elevation"]) if snap.get("floor_elevation") is not None else None
            g.update({"width": w, "height": h, "sill": sill,
                      "wall_offset": None, "parent_wall_uuid": item.get("parentIdentifier")})
            parent = g.get("parent_wall")
            wall = next((v for v in snap["walls"].values() if v.get("source_uuid") == parent or v["id"] == parent), None)
            if wall:
                ax = [wall["end"][i] - wall["start"][i] for i in range(3)]
                length = math.sqrt(sum(x*x for x in ax))
                if length > EPS: g["wall_offset"] = sum((g["position"][i]-wall["start"][i])*ax[i]/length for i in range(3))
            if g["id"] in snap["openings"]: snap["diagnostics"].append({"severity":"blocking","code":"duplicate_identity","entity":g["id"]})
            else: snap["openings"][g["id"]] = g
    # Optional measured architecture extensions are part of the immutable source document,
    # not inferred from Room.py. They let captures that carry an explicit surveyed ceiling
    # plane or floor outline participate in the strict policy.
    if room.get("ceiling_elevation") is not None:
        value = room["ceiling_elevation"]
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            snap["ceiling_elevation"] = float(value)
        else:
            snap["diagnostics"].append({"severity": "blocking", "code": "invalid_ceiling_elevation", "entity": "ceiling"})
    if room.get("floor_polygon") is not None:
        polygon = room["floor_polygon"]
        if isinstance(polygon, list) and len(polygon) >= 3 and all(_finite(point) and len(point) == 2 for point in polygon):
            snap["floor_polygon"] = [[float(point[0]), float(point[1])] for point in polygon]
        else:
            snap["diagnostics"].append({"severity": "blocking", "code": "invalid_floor_polygon", "entity": "floor"})
    snap["source_metadata"] = metadata or {}
    return snap


def from_room_layout(layout: dict, *, entity_map: dict[str, str] | None = None, manifest: dict | None = None) -> dict:
    """Adapt pipeline room_layout.json. Its `size` is a world AABB, never local size."""
    if not isinstance(layout,dict): return _clean_snapshot({"source_id":"candidate","diagnostics":[{"severity":"blocking","code":"invalid_source","entity":None,"detail":"room_layout source must be a mapping"}]})
    entity_map = entity_map if isinstance(entity_map,dict) else {}
    manifest = manifest if isinstance(manifest,dict) else None
    snap = _clean_snapshot({"source_id": layout.get("scene", "candidate"), "objects": {}, "walls": {}, "openings": {},
                            "floors": {}, "coordinate_frame": layout.get("coordinate_frame", {}), "diagnostics": [],
                            "evidence": "compiled world AABBs; oriented local geometry unavailable"})
    items = layout.get("objects")
    if items is None or not isinstance(items,list):
        snap["diagnostics"].append({"severity":"blocking","code":"missing_collection","entity":"objects"}); items=[]
    def mapped_id(item):
        raw = item.get("id")
        if not isinstance(raw, str) or not raw.strip():
            return None
        mapped = entity_map.get(raw, raw)
        return mapped if isinstance(mapped, str) and mapped.strip() else None

    # Resolve all aliases first. Neither input order nor a later duplicate should
    # supply a position, wall, or floor surface for an ambiguous identity.
    counts = Counter(mapped_id(item) for item in items if isinstance(item, dict))
    for identity, count in counts.items():
        if identity is None or count > 1:
            snap["diagnostics"].append({"severity": "blocking", "code": "missing_or_duplicate_candidate_identity",
                                        "entity": identity, "detail": f"{count} layout row(s) lack a unique mapped ID"})
    manifest_assets=(manifest or {}).get("assets",[])
    if not isinstance(manifest_assets,list):
        snap["diagnostics"].append({"severity":"blocking","code":"invalid_manifest","entity":"assets"}); manifest_assets=[]
    manifest_by_glb = {}
    mapped_targets = set()
    for asset in manifest_assets:
        if not isinstance(asset, dict) or not isinstance(asset.get("glb"), str) or not asset["glb"]:
            snap["diagnostics"].append({"severity":"blocking","code":"invalid_manifest","entity":"assets"})
            continue
        name = asset["glb"].replace("\\", "/").rsplit("/", 1)[-1]
        if name in manifest_by_glb:
            snap["diagnostics"].append({"severity":"blocking","code":"duplicate_asset_mapping","entity":name})
        manifest_by_glb[name] = asset
        targets = asset.get("represents_prims") or ([asset["maps_to_prim"]] if asset.get("maps_to_prim") else [])
        if not isinstance(targets, list) or not all(isinstance(t, str) and t for t in targets):
            snap["diagnostics"].append({"severity":"blocking","code":"invalid_manifest","entity":name})
            continue
        if asset.get("maps_to_prim") is not None and asset["maps_to_prim"] not in targets:
            snap["diagnostics"].append({"severity": "blocking", "code": "asset_instance_mapping_mismatch",
                                        "entity": name, "detail": "primary primitive outside represented set"})
        for target in targets:
            if target in mapped_targets:
                snap["diagnostics"].append({"severity":"blocking","code":"duplicate_asset_mapping","entity":target})
            mapped_targets.add(target)
    for item in items if isinstance(items, list) else []:
        if not isinstance(item,dict):
            snap["diagnostics"].append({"severity":"blocking","code":"invalid_entity","entity":None}); continue
        oid = mapped_id(item)
        if oid is None or counts[oid] != 1:
            continue
        try:
            center = _vec(item.get("center"), 3, f"{oid}.center")
            size = _vec(item.get("size"), 3, f"{oid}.size")
            category=item.get("category", "unknown")
            entity={"id": oid, "category": category,
                "position": center, "world_aabb_size": size, "geometry_quality": "world_aabb",
                "attached_to": item.get("attached_to"), "rests_on": item.get("rests_on"),
                "source_glb": item.get("source_glb")}
            if item.get("source_uuid") is not None:
                entity["source_uuid"] = item["source_uuid"]
            glb=item.get("source_glb")
            if glb:
                # The pinned compiler normally emits a basename. If the
                # source supplies a path it must identify that exact asset.
                source = str(glb).replace("\\", "/")
                asset = manifest_by_glb.get(source.rsplit("/", 1)[-1])
                if asset and "/" in source and source != asset["glb"].replace("\\", "/"):
                    asset = None
                if manifest and asset is None:
                    snap["diagnostics"].append({"severity":"blocking","code":"asset_manifest_mapping_missing","entity":oid,"detail":f"compiled source asset {glb!r} is absent from manifest"})
                elif asset:
                    targets=asset.get("represents_prims") or ([asset.get("maps_to_prim")] if asset.get("maps_to_prim") else [])
                    if oid not in targets:
                        snap["diagnostics"].append({"severity":"blocking","code":"asset_instance_mapping_mismatch","entity":oid,"detail":f"manifest targets {targets}, compiled geometry uses {oid}"})
            collection="openings" if category in {"door","window","opening"} else "walls" if category=="wall" else "floors" if category=="floor" else "objects"
            if collection=="openings":
                entity.update({"parent_wall":item.get("attached_to"),"aabb_width":size[0],"aabb_height":size[2]})
            if collection=="walls":
                entity["geometry_quality"]="world_aabb"
            if category=="floor":
                snap["floor_elevation"]=center[2]+size[2]/2
                snap["floor_bounds_xy"]=[center[0]-size[0]/2,center[0]+size[0]/2,center[1]-size[1]/2,center[1]+size[1]/2]
            snap[collection][oid]=entity
        except ValueError as e:
            snap["diagnostics"].append({"severity":"blocking","code":"invalid_geometry","entity":oid,"detail":str(e)})
    # Deliberately do not infer missing objects from a manifest or treat additions as errors.
    return snap


def from_shell(shell: dict) -> dict:
    """Adapt literal SHELL geometry (already expressed in Blender metric coordinates)."""
    snap = _clean_snapshot({"source_id":"recipe", "objects":{},"walls":{},"openings":{},"floors":{}, "coordinate_frame":{"units":"meters","up":"Z","axes":"blender"}, "diagnostics":[]})
    if not isinstance(shell,dict):
        snap["diagnostics"].append({"severity":"blocking","code":"invalid_source","entity":None,"detail":"SHELL must be a mapping"}); return snap
    collections={}
    for collection in ("objects","walls","openings"):
        value=shell.get(collection) or {}
        if not isinstance(value,dict):
            snap["diagnostics"].append({"severity":"blocking","code":"invalid_collection","entity":collection}); value={}
        collections[collection]=value
    for oid, obj in collections["objects"].items():
        if not isinstance(obj,dict): snap["diagnostics"].append({"severity":"blocking","code":"invalid_entity","entity":str(oid)}); continue
        try:
            center = _vec(obj.get("center"),3,f"{oid}.center"); size = _vec(obj.get("size"),3,f"{oid}.size")
            if any(x<=0 for x in size): raise ValueError("object dimensions must be positive")
            yaw = float(obj.get("yaw",0))
            if not math.isfinite(yaw): raise ValueError("yaw must be finite")
            c,s=math.cos(math.radians(yaw)),math.sin(math.radians(yaw))
            snap["objects"][oid] = {"id":oid,"category":obj.get("category","unknown"),"position":center,"dimensions":size,"rotation_matrix":[[c,-s,0],[s,c,0],[0,0,1]],"yaw_deg":yaw,"parent_wall":obj.get("parent_wall"),"attachment":obj.get("attachment"),"merged_members":obj.get("merged_members",{}),"geometry_quality":"oriented_local"}
        except (ValueError,TypeError) as e: snap["diagnostics"].append({"severity":"blocking","code":"invalid_geometry","entity":oid,"detail":str(e)})
    for wid,w in collections["walls"].items():
        if not isinstance(w,dict): snap["diagnostics"].append({"severity":"blocking","code":"invalid_entity","entity":str(wid)}); continue
        try:
            start=_vec(w.get("start"),3 if len(w.get("start",[]))==3 else 2,f"{wid}.start")
            end=_vec(w.get("end"),len(start),f"{wid}.end")
            thickness=float(w["thickness"]) if w.get("thickness") is not None else None
            if thickness is not None and thickness < 0: raise ValueError("wall thickness cannot be negative")
            yaw=math.atan2(end[1]-start[1],end[0]-start[0])
            c,s=math.cos(yaw),math.sin(yaw)
            wall={"id":wid,"start":start,"end":end,"thickness":thickness,
                  "rotation_matrix":[[c,-s,0],[s,c,0],[0,0,1]],
                  "geometry_quality":"oriented_local"}
            height = w.get("height")
            if height is None and shell.get("floor_z") is not None and shell.get("ceiling_z") is not None:
                height = float(shell["ceiling_z"]) - float(shell["floor_z"])
            if height is not None:
                height=float(height)
                if height<=0: raise ValueError("wall height must be positive")
                wall["height"]=height
            snap["walls"][wid]=wall
        except (ValueError,TypeError) as e: snap["diagnostics"].append({"severity":"blocking","code":"invalid_geometry","entity":wid,"detail":str(e)})
    for oid,op in collections["openings"].items():
        if not isinstance(op,dict): snap["diagnostics"].append({"severity":"blocking","code":"invalid_entity","entity":str(oid)}); continue
        try:
            wid=op.get("wall"); w=snap["walls"].get(wid)
            if w is None: raise ValueError(f"parent wall {wid!r} is missing")
            start=w["start"][:2]; end=w["end"][:2]; dx,dy=end[0]-start[0],end[1]-start[1]; length=math.hypot(dx,dy)
            if length<=EPS: raise ValueError("parent wall has zero length")
            if shell.get("floor_z") is None: raise ValueError("floor_z is required to locate opening vertically")
            offset=float(op["offset"]); width=float(op["width"]); height=float(op["height"]); sill=float(op["sill"]); z=float(shell["floor_z"])+sill+height/2
            center=[start[0]+dx/length*offset,start[1]+dy/length*offset,z]
            yaw=math.degrees(math.atan2(dy,dx)); c,s=math.cos(math.radians(yaw)),math.sin(math.radians(yaw))
            snap["openings"][oid]={"id":oid,"position":center,"dimensions":[width,0.0,height],"width":width,"height":height,"sill":sill,"parent_wall":wid,"wall_offset":offset,"yaw_deg":yaw,"rotation_matrix":[[c,-s,0],[s,c,0],[0,0,1]],"geometry_quality":"oriented_local"}
        except (KeyError,ValueError,TypeError) as e: snap["diagnostics"].append({"severity":"blocking","code":"invalid_opening_geometry","entity":oid,"detail":str(e)})
    snap["floor_elevation"] = shell.get("floor_z")
    snap["ceiling_elevation"] = shell.get("ceiling_z")
    floor=shell.get("floor") or {}
    if not isinstance(floor,dict):
        snap["diagnostics"].append({"severity":"blocking","code":"invalid_floor_geometry","entity":"floor","detail":"floor must be a mapping"}); floor={}
    verts=floor.get("verts") or []
    if verts:
        try:
            points=[_vec(v,3,"floor vertex") for v in verts]
            snap["floor_bounds_xy"]=[min(v[0] for v in points),max(v[0] for v in points),min(v[1] for v in points),max(v[1] for v in points)]
            snap["floor_polygon"]=[[v[0],v[1]] for v in points]
            snap["floor_geometry_quality"]="boundary_polygon"
            faces = floor.get("faces")
            if faces:
                if not isinstance(faces, list) or any(
                    not isinstance(face, list) or len(face) < 3 or
                    any(not isinstance(i, int) or isinstance(i, bool) or i < 0 or i >= len(points) for i in face)
                    for face in faces
                ):
                    raise ValueError("floor mesh contains an invalid face")
                snap["floor_surface"] = [[points[i][:2] for i in face] for face in faces]
        except ValueError as e: snap["diagnostics"].append({"severity":"blocking","code":"invalid_floor_geometry","entity":"floor","detail":str(e)})
    return snap


def _canonical_hash(value) -> str:
    def safe(v):
        if isinstance(v,float) and not math.isfinite(v): return {"nonfinite":str(v)}
        if isinstance(v,dict): return {str(k):safe(x) for k,x in v.items()}
        if isinstance(v,(list,tuple)): return [safe(x) for x in v]
        return v
    data=json.dumps(safe(value),sort_keys=True,separators=(",",":"),ensure_ascii=False,allow_nan=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def save_baseline(path: str | Path, snapshot: dict, *, provenance: dict | None = None) -> str:
    """Create versioned baseline once. Existing different bytes/geometry are never replaced."""
    p=Path(path); body={"schema":SCHEMA,"source_id":snapshot.get("source_id"),"source_fingerprints":snapshot.get("source_fingerprints",{}),"provenance":provenance or {},"geometry":snapshot}
    body["baseline_fingerprint"]=_canonical_hash(body)
    if p.exists():
        existing=load_baseline(p)
        if existing.get("baseline_fingerprint") != body["baseline_fingerprint"]: raise BaselineError("immutable baseline already exists with different source or geometry")
        return body["baseline_fingerprint"]
    p.parent.mkdir(parents=True,exist_ok=True)
    try:
        with p.open("x",encoding="utf-8",newline="\n") as handle:
            handle.write(json.dumps(body,indent=2,sort_keys=True,allow_nan=False)+"\n")
    except FileExistsError:
        existing=load_baseline(p)
        if existing.get("baseline_fingerprint") != body["baseline_fingerprint"]: raise BaselineError("immutable baseline was concurrently created with different source or geometry")
    return body["baseline_fingerprint"]


def load_baseline(path: str | Path) -> dict:
    body=json.loads(Path(path).read_text(encoding="utf-8"))
    if body.get("schema") != SCHEMA: raise BaselineError(f"unsupported baseline schema {body.get('schema')!r}")
    claimed=body.pop("baseline_fingerprint",None); actual=_canonical_hash(body); body["baseline_fingerprint"]=claimed
    if claimed != actual: raise BaselineError("baseline fingerprint mismatch; baseline may have been modified")
    return body


class Policy:
    def __init__(self, name="strict", *, horizontal_m=0.005, vertical_m=0.005, dimension_relative=0.005,
                 rotation_deg=0.25, wall_endpoint_m=0.005, attachment_gap_m=0.15):
        for label,value in (("horizontal_m",horizontal_m),("vertical_m",vertical_m),("dimension_relative",dimension_relative),("rotation_deg",rotation_deg),("wall_endpoint_m",wall_endpoint_m),("attachment_gap_m",attachment_gap_m)):
            if value is not None and (not isinstance(value,(int,float)) or not math.isfinite(value) or value<0): raise ValueError(f"{label} must be a nonnegative finite number")
        self.name=name; self.horizontal_m=horizontal_m; self.vertical_m=vertical_m
        self.dimension_relative=dimension_relative; self.rotation_deg=rotation_deg
        self.wall_endpoint_m=wall_endpoint_m; self.attachment_gap_m=attachment_gap_m
    @classmethod
    def upstream(cls): return cls("upstream-layout",horizontal_m=.60,vertical_m=.08,dimension_relative=None,rotation_deg=None)
    @classmethod
    def strict(cls, **kwargs): return cls("strict", **kwargs)
    @classmethod
    def diagnostic(cls, **kwargs): return cls("configurable-diagnostic", **kwargs)
    def limits(self, category):
        if self.name == "upstream-layout": return {"horizontal_m":.60,"vertical_m":.08,"dimension_relative":.15 if category in {"table","desk","chair","sofa","bed"} else .35,"rotation_deg":None}
        return {"horizontal_m":self.horizontal_m,"vertical_m":self.vertical_m,"dimension_relative":self.dimension_relative,"rotation_deg":self.rotation_deg}


def _angle(a,b):
    if a is None or b is None: return None
    try:
        at=_transpose(a); rel=_matmul(at,b); v=max(-1.0,min(1.0,(sum(rel[i][i] for i in range(3))-1)/2))
        return math.degrees(math.acos(v))
    except (TypeError,IndexError): return None


def _rotation_valid(value):
    if not isinstance(value,(list,tuple)) or len(value)!=3 or any(not _finite(row) or len(row)!=3 for row in value): return False
    cols=[[float(value[i][j]) for i in range(3)] for j in range(3)]
    orthogonal=all(abs(sum(cols[a][i]*cols[b][i] for i in range(3))-(1 if a==b else 0))<=1e-3 for a in range(3) for b in range(3))
    det=(value[0][0]*(value[1][1]*value[2][2]-value[1][2]*value[2][1])-value[0][1]*(value[1][0]*value[2][2]-value[1][2]*value[2][0])+value[0][2]*(value[1][0]*value[2][1]-value[1][1]*value[2][0]))
    return orthogonal and abs(det-1)<=1e-3


def _snapshot_evidence(snapshot, label):
    """Return schema faults and evidence gaps without throwing on public input."""
    faults=[]; gaps=[]
    if not isinstance(snapshot,dict): return [{"code":"invalid_snapshot","entity":label,"detail":"snapshot must be a mapping"}],gaps
    # Legacy snapshots can omit frame metadata. An explicit contradiction
    # cannot be compared numerically in the canonical Blender metre frame.
    frame = snapshot.get("coordinate_frame", {})
    canonical = {"units": "meters", "up": "Z", "axes": "blender"}
    if not isinstance(frame, dict) or any(frame.get(k, v) != v for k, v in canonical.items()):
        faults.append({"code": "incompatible_coordinate_frame", "entity": label,
                       "detail": f"expected Blender Z-up metres, got {frame!r}"})
    for collection in ("objects","walls","openings","floors"):
        value=snapshot.get(collection)
        if not isinstance(value,dict):
            faults.append({"code":"invalid_collection","entity":collection,"detail":f"{label} {collection} must be a mapping"}); continue
        identities=set()
        for key,item in value.items():
            if not isinstance(item,dict): faults.append({"code":"invalid_entity","entity":str(key),"detail":"entity must be a mapping"}); continue
            identity=item.get("id",key)
            if not isinstance(identity,str) or not identity:
                faults.append({"code":"invalid_identity","entity":str(key),"detail":"entity identity must be a nonempty string"}); continue
            if identity != key:
                faults.append({"code": "conflicting_identity", "entity": str(key),
                               "detail": f"{label} key disagrees with explicit {collection} ID {identity!r}"})
            if identity in identities: faults.append({"code":"duplicate_identity","entity":str(identity),"detail":f"duplicate {collection} source identity"})
            identities.add(identity)
            uid = item.get("source_uuid")
            if uid is not None and uid != identity:
                if not isinstance(uid, str) or not uid.strip() or uid in identities or uid in value:
                    faults.append({"code":"conflicting_source_uuid","entity":identity,
                                   "detail":f"ambiguous {collection} source UUID"})
                else:
                    identities.add(uid)
            if "position" in item and (not _finite(item["position"]) or len(item["position"])!=3): faults.append({"code":"invalid_position","entity":str(key),"detail":"position must contain 3 finite numbers"})
            if item.get("geometry_quality")=="oriented_local":
                if "rotation_matrix" not in item and item.get("yaw_deg") is None: gaps.append({"entity_id":str(key),"limitation":"orientation evidence unavailable"})
                if "rotation_matrix" in item and not _rotation_valid(item["rotation_matrix"]): faults.append({"code":"invalid_rotation","entity":str(key),"detail":"rotation_matrix must be finite orthonormal 3x3"})
            dims=item.get("dimensions")
            if dims is not None:
                if not _finite(dims) or len(dims)!=3: faults.append({"code":"invalid_dimensions","entity":str(key),"detail":"dimensions must contain three finite numbers"})
                elif collection in {"walls", "openings"} and (dims[0]<=0 or dims[2]<=0 or dims[1]<0): faults.append({"code":"invalid_dimensions","entity":str(key),"detail":f"{collection[:-1]} width and height must be positive; thickness nonnegative"})
                elif collection=="floors" and (dims[0]<=0 or dims[1]<=0 or dims[2]<0): faults.append({"code":"invalid_dimensions","entity":str(key),"detail":"floor plan dimensions must be positive; thickness nonnegative"})
                elif collection=="objects" and any(float(x)<=0 for x in dims) and not (isinstance(item.get("category"),str) and item.get("category") in {"door","window","opening"} and dims[0]>0 and dims[1]>=0 and dims[2]>0): faults.append({"code":"invalid_dimensions","entity":str(key),"detail":"object dimensions must be positive except zero-thickness architectural objects"})
            if collection=="openings" and item.get("geometry_quality")=="oriented_local":
                for field in ("width","height","sill"):
                    x=item.get(field)
                    if not isinstance(x,(int,float)) or not math.isfinite(x): gaps.append({"entity_id":str(key),"limitation":f"opening {field} evidence unavailable or invalid"})
                if item.get("parent_wall") is None: gaps.append({"entity_id":str(key),"limitation":"opening parent-wall association unavailable"})
            if collection=="walls":
                endpoints=[]
                for field in ("start","end"):
                    x=item.get(field)
                    if not _finite(x) or len(x) not in (2,3): faults.append({"code":"invalid_wall_geometry","entity":str(key),"detail":f"{field} must have 2 or 3 finite coordinates"})
                    else: endpoints.append(x)
                if len(endpoints)==2 and (len(endpoints[0])!=len(endpoints[1]) or math.dist(endpoints[0],endpoints[1])<=EPS): faults.append({"code":"invalid_wall_geometry","entity":str(key),"detail":"wall endpoints must have equal vector lengths and positive separation"})
                if item.get("height") is None: gaps.append({"entity_id":str(key),"limitation":"wall height evidence unavailable"})
                if item.get("thickness") is None: gaps.append({"entity_id":str(key),"limitation":"wall thickness evidence unavailable"})
                for field in ("height","thickness"):
                    x=item.get(field)
                    if x is not None and (not isinstance(x,(int,float)) or not math.isfinite(x) or x<0 or (field=="height" and x==0)): faults.append({"code":"invalid_architectural_measurement","entity":str(key),"detail":f"invalid {field}"})
    for field in ("floor_elevation","ceiling_elevation"):
        x=snapshot.get(field)
        if x is None: gaps.append({"entity_id":"architecture","limitation":f"{field} evidence unavailable"})
        elif not isinstance(x,(int,float)) or isinstance(x,bool) or not math.isfinite(x): faults.append({"code":"invalid_architectural_measurement","entity":field,"detail":f"{field} must be finite"})
    polygon=snapshot.get("floor_polygon")
    if polygon is not None and (not isinstance(polygon,list) or len(polygon)<3 or any(not _finite(p) or len(p)!=2 for p in polygon)):
        faults.append({"code":"invalid_floor_polygon","entity":"floor","detail":"floor polygon needs at least three finite XY vertices"})
    elif polygon is None and snapshot.get("floor_surface") is None and snapshot.get("floor_bounds_xy") is not None:
        gaps.append({"entity_id":"floor","limitation":"only floor bounds are available; boundary shape is unverified"})
    elif polygon is not None:
        area=abs(sum(polygon[i][0]*polygon[(i+1)%len(polygon)][1]-polygon[(i+1)%len(polygon)][0]*polygon[i][1] for i in range(len(polygon)))/2)
        if area<=EPS: faults.append({"code":"invalid_floor_polygon","entity":"floor","detail":"floor boundary has zero area"})
    bounds=snapshot.get("floor_bounds_xy")
    if bounds is not None and (not _finite(bounds) or len(bounds)!=4 or bounds[0]>bounds[1] or bounds[2]>bounds[3]):
        faults.append({"code":"invalid_floor_bounds","entity":"floor","detail":"floor_bounds_xy must contain ordered finite min/max values"})
    return faults,gaps


def _floor_surface_shape(surface):
    from shapely import unary_union
    from shapely.geometry import Polygon

    if not isinstance(surface, list) or not surface:
        raise ValueError("floor surface needs at least one polygon")
    polygons = []
    for face in surface:
        if not isinstance(face, list) or len(face) < 3 or any(not _finite(point) or len(point) != 2 for point in face):
            raise ValueError("floor surface faces need at least three finite XY vertices")
        polygon = Polygon(face)
        if polygon.area <= EPS:
            continue
        if not polygon.is_valid:
            raise ValueError("floor surface contains a self-intersecting face")
        polygons.append(polygon)
    if not polygons:
        raise ValueError("floor surface has no measurable area")
    return unary_union(polygons)


def _polygons_equivalent(a,b,tolerance):
    """Compare boundary rings by geometric locus, independent of vertex order/density."""
    if not isinstance(a,list) or not isinstance(b,list) or len(a)<3 or len(b)<3: return False
    def area(poly): return abs(sum(poly[i][0]*poly[(i+1)%len(poly)][1]-poly[(i+1)%len(poly)][0]*poly[i][1] for i in range(len(poly)))/2)
    def point_segment(p,x,y):
        dx=y[0]-x[0];dy=y[1]-x[1];den=dx*dx+dy*dy
        t=0 if den<=EPS else max(0,min(1,((p[0]-x[0])*dx+(p[1]-x[1])*dy)/den))
        return math.dist(p,[x[0]+t*dx,x[1]+t*dy])
    def boundary_distance(points,poly):
        return max(min(point_segment(p,poly[i],poly[(i+1)%len(poly)]) for i in range(len(poly))) for p in points)
    perimeter=max(sum(math.dist(poly[i],poly[(i+1)%len(poly)]) for i in range(len(poly))) for poly in (a,b))
    return max(boundary_distance(a,b),boundary_distance(b,a))<=tolerance+EPS and abs(area(a)-area(b))<=tolerance*max(perimeter,1)+EPS


def compare(baseline: dict, candidate: dict, policy: Policy | None = None, *, checkpoint="candidate", corrections: list[dict] | None=None) -> dict:
    """Compare a canonical snapshot against original baseline; never uses prior checkpoints."""
    policy=policy or Policy.strict()
    if not isinstance(baseline,dict) or not isinstance(candidate,dict):
        return {"passed":False,"checkpoint":checkpoint,"blocking_violations":[{"code":"invalid_snapshot","entity_id":None,"detail":"baseline and candidate must be canonical snapshot mappings"}],"warnings":[],"measurements":[],"unresolved_mappings":[],"insufficient_evidence":[]}
    wrapped="geometry" in baseline
    base=baseline.get("geometry",baseline)
    if not isinstance(base,dict):
        return {"passed":False,"checkpoint":checkpoint,"blocking_violations":[{"code":"invalid_snapshot","entity_id":None,"detail":"baseline geometry must be a mapping"}],"warnings":[],"measurements":[],"unresolved_mappings":[],"insufficient_evidence":[]}
    violations=[]; warnings=[]; unresolved=[]; rows=[]; approved=[]
    def finding(code,entity,detail,severity="blocking"):
        item={"code":code,"entity_id":entity,"detail":detail}
        (violations if severity=="blocking" else warnings).append(item)
    if wrapped:
        unsigned=dict(baseline); claimed=unsigned.pop("baseline_fingerprint",None); actual=_canonical_hash(unsigned)
        fp=claimed or actual
        if baseline.get("schema")!=SCHEMA: finding("invalid_baseline_schema",None,"baseline envelope schema is unsupported")
        if claimed is not None and claimed!=actual: finding("invalid_baseline_fingerprint",None,"baseline envelope fingerprint does not match its content")
    else:
        unsigned=dict(baseline); claimed=unsigned.pop("baseline_fingerprint",None); actual=_canonical_hash(unsigned)
        fp=claimed or actual
        if claimed is not None and claimed!=actual: finding("invalid_baseline_fingerprint",None,"canonical baseline fingerprint does not match its content")
    if not isinstance(base,dict) or not isinstance(candidate,dict):
        return {"passed":False,"checkpoint":checkpoint,"blocking_violations":[{"code":"invalid_snapshot","entity_id":None,"detail":"baseline and candidate must be canonical snapshot mappings"}],"warnings":[],"measurements":[],"unresolved_mappings":[],"insufficient_evidence":[]}
    bf,bg=_snapshot_evidence(base,"baseline"); cf,cg=_snapshot_evidence(candidate,"candidate")
    base=dict(base); candidate=dict(candidate)
    for collection in ("objects","walls","openings","floors"):
        if not isinstance(base.get(collection),dict): base[collection]={}
        else: base[collection]={k:v for k,v in base[collection].items() if isinstance(v,dict)}
        if not isinstance(candidate.get(collection),dict): candidate[collection]={}
        else: candidate[collection]={k:v for k,v in candidate[collection].items() if isinstance(v,dict)}
    for collection in ("objects", "walls", "openings", "floors"):
        for key, original in base[collection].items():
            measured = candidate[collection].get(key, {})
            uid = original.get("source_uuid")
            if uid and measured.get("source_uuid") not in (None, uid):
                finding("conflicting_source_identity", key, "explicit source UUID changed under the same entity key")
    for d in cf: finding(d["code"],d["entity"],d["detail"])
    for d in bf: finding("invalid_baseline_"+d["code"],d["entity"],d["detail"])
    for d in candidate.get("diagnostics",[]) if isinstance(candidate.get("diagnostics",[]),list) else []: finding(d.get("code","candidate_diagnostic"),d.get("entity"),d.get("detail","invalid candidate"),d.get("severity","blocking"))
    for d in base.get("diagnostics",[]) if isinstance(base.get("diagnostics",[]),list) else []: finding("invalid_baseline_"+d.get("code","measurement"),d.get("entity"),d.get("detail","original source measurement invalid"),"blocking")
    # Gaps matter to strict validation only when the trusted baseline carries this evidence.
    if policy.name=="strict":
        for gap in bg:
            unresolved.append({"entity_id":gap.get("entity_id","source"),"limitation":"trusted baseline evidence is incomplete: "+gap["limitation"]})
        for coll in ("objects","openings"):
            for oid,b in base.get(coll,{}).items():
                c=candidate.get(coll,{}).get(oid,{})
                if b.get("geometry_quality")=="oriented_local" and b.get("rotation_matrix") is None and b.get("yaw_deg") is None:
                    unresolved.append({"entity_id":oid,"limitation":"trusted baseline lacks required orientation evidence"})
                if b.get("rotation_matrix") is not None and c.get("rotation_matrix") is None and c.get("yaw_deg") is None:
                    unresolved.append({"entity_id":oid,"limitation":"candidate orientation evidence unavailable"})
                if coll=="objects" and b.get("dimensions") is not None and c.get("dimensions") is None:
                    unresolved.append({"entity_id":oid,"limitation":"candidate local dimensions unavailable"})
                if coll=="openings":
                    for field in ("width","height","sill","parent_wall"):
                        if b.get(field) is not None and c.get(field) is None: unresolved.append({"entity_id":oid,"limitation":f"candidate opening {field} evidence unavailable"})
        for wid,b in base.get("walls",{}).items():
            c=candidate.get("walls",{}).get(wid,{})
            for field in ("height",):
                if b.get(field) is not None and c.get(field) is None: unresolved.append({"entity_id":wid,"limitation":f"candidate wall {field} evidence unavailable"})
        for field in ("floor_elevation","ceiling_elevation","floor_polygon"):
            if base.get(field) is not None and candidate.get(field) is None: unresolved.append({"entity_id":"architecture","limitation":f"candidate {field} evidence unavailable"})
        if base.get("floor_bounds_xy") is not None and base.get("floor_polygon") is None and base.get("floor_surface") is None:
            unresolved.append({"entity_id":"floor","limitation":"source exposes only floor bounds; full boundary fidelity is unverified"})
    correction_map={}; correction_ids=set(); authorized_by_entity={}
    export_omissions={}; omission_ids=set()
    raw_omissions=candidate.get("source_export_omissions",[])
    if not isinstance(raw_omissions,list):
        finding("invalid_source_export_omission",None,"source_export_omissions must be a list of explicit records")
        raw_omissions=[]
    fingerprints={x for x in (base.get("source_fingerprints") or {}).values() if isinstance(x,str)} if isinstance(base.get("source_fingerprints"),dict) else set()
    known_identities={alias for collection in ("objects","walls","openings","floors") for oid,item in base.get(collection,{}).items() for alias in (oid,item.get("id"),item.get("source_uuid")) if isinstance(alias,str) and alias}
    for record in raw_omissions:
        if not isinstance(record,dict):
            finding("invalid_source_export_omission",None,"source export omission record must be a mapping"); continue
        identity=record.get("source_identity"); artifact_fp=record.get("artifact_fingerprint")
        if not all(isinstance(record.get(k),str) and record[k].strip() for k in ("source_identity","artifact_fingerprint","reason","evidence_ref")):
            finding("invalid_source_export_omission",identity,"omission requires source_identity, artifact_fingerprint, reason, and evidence_ref"); continue
        if identity not in known_identities or artifact_fp not in fingerprints:
            finding("invalid_source_export_omission",identity,"omission identity or source artifact fingerprint does not match the trusted baseline"); continue
        if identity in omission_ids:
            finding("duplicate_source_export_omission",identity,"source identity has multiple omission records"); continue
        omission_ids.add(identity); export_omissions[identity]=record
    for corr in corrections or []:
        if not isinstance(corr,dict) or not corr.get("source_identity"):
            finding("invalid_correction_record",None,"correction record must be a mapping with source_identity"); continue
        identity=corr["source_identity"]; cid=corr.get("correction_id")
        if identity in correction_map or not cid or cid in correction_ids:
            finding("duplicate_or_conflicting_correction",identity,"correction identities and correction_id values must be unique"); continue
        correction_map[identity]=corr; correction_ids.add(cid)
    resolved_approvals=set()
    for identity in correction_map:
        target=next(((coll,oid) for coll in ("objects","openings") for oid,item in base.get(coll,{}).items() if identity==oid or identity==item.get("id") or identity==item.get("source_uuid")),None)
        if target is None:
            finding("invalid_correction_record",identity,"correction source identity is not present in the trusted baseline"); continue
        if target in resolved_approvals:
            finding("duplicate_or_conflicting_correction",identity,"multiple correction records target the same source entity")
        resolved_approvals.add(target)
    for coll in ("objects","walls","openings","floors"):
        old=base.get(coll,{}) or {}; new=candidate.get(coll,{}) or {}
        if not isinstance(old,dict) or not isinstance(new,dict):
            finding("invalid_collection",coll,"entity collection is missing or malformed"); continue
        if coll=="floors": continue  # RoomPlan UUIDs do not survive into the shell; compare surface geometry below.
        for oid,b in old.items():
            c=new.get(oid)
            if c is None:
                # Merged many-to-one assets can cover members only with an explicit reverse map.
                rep=next((x for x in new.values() if oid in (x.get("merged_members") or {})),None)
                omission=next((export_omissions[k] for k in (oid,b.get("id"),b.get("source_uuid")) if k in export_omissions),None)
                if omission is not None:
                    unresolved.append({"entity_id":oid,"limitation":f"explicit source-export omission ({omission['reason']}); identity remains in the baseline, but this entity has no geometry to compare"})
                elif rep is None: finding("missing_identity",oid,f"baseline {coll[:-1]} has no candidate geometry")
                else: unresolved.append({"entity_id":oid,"limitation":"merged representation lacks per-member geometry; identity retained but spatial fidelity cannot be independently checked"})
                continue
            if coll in ("objects","openings","floors"):
                bp=b.get("position"); cp=c.get("position")
                if not _finite(bp) or not _finite(cp) or len(bp)!=3 or len(cp)!=3: finding("missing_or_invalid_position",oid,"position is missing, ambiguous or nonfinite"); continue
                delta=[cp[i]-bp[i] for i in range(3)]; h=math.hypot(delta[0],delta[1]); v=abs(delta[2]); total=math.sqrt(sum(x*x for x in delta))
                row={"entity_id":oid,"kind":coll[:-1],"horizontal_displacement_m":h,"vertical_displacement_m":v,"total_displacement_m":total}
                # The pinned layout solver selects its size band from the candidate
                # category. Strict downstream checks use the trusted reference category.
                category = (c.get("category", "unknown") if policy.name == "upstream-layout"
                            else b.get("category", "unknown"))
                limits=policy.limits(category)
                informational=[]
                if b.get("category") and c.get("category") and b.get("category")!=c.get("category"):
                    informational.append({"code":"category_refined","entity_id":oid,"detail":f"category refined {b['category']} -> {c['category']}; source identity is preserved"})
                # Authorization belongs to this baseline/candidate entity pair. Resolve it
                # before any field comparison, and never carry this local set across loop
                # iterations.
                corr=correction_map.get(b.get("source_uuid")) or correction_map.get(oid) or correction_map.get(b.get("id"))
                authorized=set()
                if corr:
                    matched=_approved_match(corr,b,c,fp,policy.name)
                    if matched:
                        authorized=matched
                        authorized_by_entity[oid]=authorized
                        approved.append({"entity_id":oid,"correction_id":corr.get("correction_id"),"authorized_fields":sorted(authorized),"reason":corr.get("reason")})
                    else: finding("invalid_correction_record",oid,"approval is incomplete, unsupported, mismatched, or authorizes no actual geometry change")
                # AABB size is world aligned; report limitation and never compare it as local dimensions.
                bd=b.get("dimensions"); cd=c.get("dimensions") if c.get("geometry_quality")!="world_aabb" else None
                if coll=="openings" and c.get("geometry_quality")!="world_aabb":
                    bd=[b.get("width"),b.get("height")]; cd=[c.get("width"),c.get("height")]
                if c.get("geometry_quality")=="world_aabb":
                    unresolved.append({"entity_id":oid,"limitation":"compiled geometry exposes only world AABB; local dimensions, orientation, origin and hierarchy transforms are not recoverable"})
                if bd and cd and len(bd)==len(cd) and all(isinstance(x,(int,float)) and math.isfinite(x) for x in bd+cd):
                    labels=("width","height") if coll=="openings" else ("local_x","local_y","local_z")
                    row["dimension_changes"]=[{"axis":labels[i],"absolute_m":cd[i]-bd[i],"relative":(cd[i]-bd[i])/bd[i] if abs(bd[i])>EPS else None} for i in range(len(bd))]
                    if coll=="openings":
                        sill_delta=c.get("sill")-b.get("sill") if c.get("sill") is not None and b.get("sill") is not None else None
                        row["sill_change_m"]=sill_delta
                        if sill_delta is not None and abs(sill_delta)>limits["vertical_m"]+EPS and "sill" not in authorized: finding("opening_sill_change",oid,f"sill changed by {sill_delta:.6f} m")
                angle=_angle(b.get("rotation_matrix"),c.get("rotation_matrix"))
                if angle is None and b.get("yaw_deg") is not None and c.get("yaw_deg") is not None: angle=abs((c["yaw_deg"]-b["yaw_deg"]+180)%360-180)
                row["rotation_difference_deg"]=angle
                row["parent_wall_changed"]=(b.get("parent_wall")!=c.get("parent_wall")) if b.get("parent_wall") is not None and c.get("parent_wall") is not None else None
                if c.get("attached_to") and not b.get("attachment"):
                    warnings.append({"code":"attachment_classification_unverified","entity_id":oid,"detail":"candidate declares a wall attachment with no explicit source classification"})
                # explicit attachment checks independent of ordinary movement limits
                attachment=b.get("attachment") or {}
                if attachment:
                    wid=attachment.get("wall_id")
                    candidate_attachment=c.get("attachment") if isinstance(c.get("attachment"),dict) else {}
                    candidate_wall_id=c.get("parent_wall") or candidate_attachment.get("wall_id")
                    if candidate_wall_id not in (None,wid): finding("wall_attachment_changed",oid,f"expected wall {wid}, got {candidate_wall_id}")
                    elif candidate_wall_id is None and policy.name=="strict": unresolved.append({"entity_id":oid,"limitation":"candidate does not preserve explicit attached wall identity"})
                    result=_attachment_metrics(b,c,base.get("walls",{}).get(wid),candidate.get("walls",{}).get(wid)) if wid else None
                    if result is None:
                        unresolved.append({"entity_id":oid,"limitation":"explicit attachment exists but oriented object face or parent wall geometry is insufficient to measure clearance"})
                    else:
                        row["wall_attachment"]=result
                        if abs(result["face_gap_change_m"])>policy.attachment_gap_m+EPS:
                            finding("wall_attachment_gap_changed",oid,f"oriented face-to-wall gap changed by {abs(result['face_gap_change_m']):.3f} m")
                        if result["candidate_face_gap_m"]>policy.attachment_gap_m+EPS:
                            finding("wall_attachment_lost",oid,f"fixture face is {result['candidate_face_gap_m']:.3f} m from wall {wid}")
                        if result["baseline_fully_within_wall_extent"] and not result["candidate_fully_within_wall_extent"]: finding("wall_attachment_outside_extent",oid,f"fixture no longer fits within finite wall segment {wid}")
                if h>limits["horizontal_m"]+EPS and "position" not in authorized: finding("horizontal_displacement",oid,f"{h:.6f} m exceeds {limits['horizontal_m']} m")
                if v>limits["vertical_m"]+EPS and "position" not in authorized: finding("vertical_displacement",oid,f"{v:.6f} m exceeds {limits['vertical_m']} m")
                if bd and cd and all(isinstance(x,(int,float)) and math.isfinite(x) for x in bd+cd):
                    tol=limits["dimension_relative"]
                    for i,(x,y) in enumerate(zip(bd,cd)):
                        opening_category=isinstance(b.get("category"),str) and b.get("category") in {"door","window","opening"}
                        if (x<=EPS or y<0) and not (opening_category and i==1 and x>=0 and y>=0): finding("invalid_dimension",oid,f"dimension axis {i} is not positive")
                        elif x<=EPS and opening_category and i==1: continue
                        elif tol is not None and abs(y-x)/x>tol+EPS and "dimensions" not in authorized and not (coll=="openings" and ((i==0 and "width" in authorized) or (i==1 and "height" in authorized))): finding("dimension_change",oid,f"axis {i}: {abs(y-x)/x:.1%} exceeds {tol:.1%}")
                elif bd and not cd: unresolved.append({"entity_id":oid,"limitation":"candidate has no oriented local dimensions"})
                if angle is not None and limits["rotation_deg"] is not None and angle>limits["rotation_deg"]+EPS and "rotation_matrix" not in authorized: finding("rotation_change",oid,f"{angle:.4f} degrees exceeds {limits['rotation_deg']} degrees")
                elif angle is None:
                    entry={"entity_id":oid,"limitation":"orientation comparison unavailable"}
                    if policy.name=="strict" and b.get("rotation_matrix") is not None: unresolved.append(entry)
                    else: warnings.append({"code":"rotation_unavailable","entity_id":oid,"detail":"candidate orientation unavailable; rotation comparison not performed"})
                if b.get("parent_wall") and c.get("parent_wall") is None and "parent_wall" not in authorized:
                    unresolved.append({"entity_id":oid,"limitation":"candidate object does not expose a parent wall mapping"})
                elif b.get("parent_wall") and c.get("parent_wall") != b.get("parent_wall") and "parent_wall" not in authorized:
                    finding("wall_attachment_changed",oid,f"parent wall changed from {b.get('parent_wall')} to {c.get('parent_wall')}")
                rows.append(row)
                warnings.extend(informational)
        for oid in new.keys()-old.keys():
            warnings.append({"code":"additional_candidate_entity","entity_id":oid,"detail":"candidate-only geometry is permitted; identity/provenance may require review"})
    _compare_walls(base.get("walls",{}),candidate.get("walls",{}),policy,violations,rows)
    _compare_opening_wall_offsets(base.get("openings",{}),candidate.get("openings",{}),base.get("walls",{}),candidate.get("walls",{}),policy,violations,rows,authorized_by_entity)
    for wid,w in (candidate.get("walls",{}) or {}).items():
        if w.get("geometry_quality")=="world_aabb": unresolved.append({"entity_id":wid,"limitation":"compiled wall is only a world AABB; oriented endpoints, thickness axis and parent transform cannot be recovered"})
    for oid,b in (base.get("openings",{}) or {}).items():
        c=(candidate.get("openings",{}) or {}).get(oid)
        if c and b.get("parent_wall") and c.get("parent_wall") is None: unresolved.append({"entity_id":oid,"limitation":"compiled opening does not expose a parent wall mapping"})
    for oid,o in (candidate.get("openings",{}) or {}).items():
        if o.get("geometry_quality")=="world_aabb": unresolved.append({"entity_id":oid,"limitation":"compiled opening is only a world AABB; declared width, height, sill and orientation are unavailable"})
    if base.get("floor_elevation") is not None and candidate.get("floor_elevation") is not None:
        diff=abs(float(candidate["floor_elevation"])-float(base["floor_elevation"]))
        rows.append({"kind":"floor","entity_id":"floor","elevation_change_m":diff})
        if diff>policy.vertical_m+EPS: finding("floor_elevation_change","floor",f"{diff:.6f} m exceeds {policy.vertical_m} m")
    if base.get("floor_bounds_xy") is not None and candidate.get("floor_bounds_xy") is not None:
        changes=[candidate["floor_bounds_xy"][i]-base["floor_bounds_xy"][i] for i in range(4)]
        maximum=max(abs(v) for v in changes); rows.append({"kind":"floor","entity_id":"floor","bounds_change_m":changes})
        if maximum>policy.wall_endpoint_m+EPS: finding("floor_geometry_change","floor",f"plan extent changed by up to {maximum:.6f} m")
        if any(o.get("geometry_quality")=="world_aabb" for o in candidate.get("floors",{}).values()): unresolved.append({"entity_id":"floor","limitation":"compiled floor boundary is represented by a world AABB only"})
    elif base.get("floor_bounds_xy") is not None:
        unresolved.append({"entity_id":"floor","limitation":"candidate floor boundary geometry is not present in this artifact"})
    if base.get("ceiling_elevation") is not None:
        if candidate.get("ceiling_elevation") is None: unresolved.append({"entity_id":"ceiling","limitation":"candidate ceiling elevation evidence unavailable"})
        else:
            delta=float(candidate["ceiling_elevation"])-float(base["ceiling_elevation"])
            rows.append({"kind":"ceiling","entity_id":"ceiling","elevation_change_m":delta})
            if abs(delta)>policy.vertical_m+EPS: finding("ceiling_elevation_change","ceiling",f"elevation changed by {delta:.6f} m")
    if base.get("floor_polygon") is not None:
        poly=candidate.get("floor_polygon")
        if poly is None: unresolved.append({"entity_id":"floor","limitation":"candidate floor boundary polygon unavailable"})
        # Some accepted RoomPlan shells store a repeated, unordered vertex bag from the
        # triangulated floor mesh in floor_polygon. When both snapshots also carry measured
        # floor surfaces, the geometric surface comparison below is the authoritative boundary
        # check and compares their full evaluated planar coverage without assuming ring order.
        elif not (base.get("floor_surface") is not None and candidate.get("floor_surface") is not None) \
                and not _polygons_equivalent(base["floor_polygon"],poly,policy.wall_endpoint_m):
            finding("floor_boundary_change","floor","floor boundary differs beyond tolerance")
    if base.get("floor_surface") is not None:
        if candidate.get("floor_surface") is None:
            unresolved.append({"entity_id": "floor", "limitation": "candidate evaluated floor surface is unavailable"})
        else:
            try:
                source_shape = _floor_surface_shape(base["floor_surface"])
                candidate_shape = _floor_surface_shape(candidate["floor_surface"])
                tolerance = policy.wall_endpoint_m + EPS
                uncovered = source_shape.difference(candidate_shape.buffer(tolerance)).area
                excess = candidate_shape.difference(source_shape.buffer(tolerance)).area
                rows.append({"kind": "floor", "entity_id": "floor",
                             "uncovered_area_m2": uncovered, "excess_area_m2": excess})
                if uncovered > EPS or excess > EPS:
                    finding("floor_surface_change", "floor",
                            f"floor has {uncovered:.6f} m² missing and {excess:.6f} m² extra beyond tolerance")
            except ValueError as exc:
                finding("invalid_floor_surface", "floor", str(exc))
    informational=[w for w in warnings if w["code"] in {"additional_candidate_entity","category_refined"}]
    passed=not violations and (policy.name!="strict" or not unresolved)
    upstream_codes={"horizontal_displacement","vertical_displacement","dimension_change","missing_identity"}
    return {"passed":passed,"verification_coverage":"incomplete" if bg or cg or unresolved else "complete","comparison_scope":"upstream object thresholds plus additional Room Twin architectural and attachment requirements" if policy.name=="upstream-layout" else "strict Room Twin spatial and architectural preservation","evidence_gaps":{"baseline":bg,"candidate":cg},"known_source_export_omissions":list(export_omissions.values()),"policy":{"name":policy.name,"thresholds":{"horizontal_m":policy.horizontal_m,"vertical_m":policy.vertical_m,"dimension_relative":({"furniture":0.15,"other":0.35} if policy.name=="upstream-layout" else policy.dimension_relative),"rotation_deg":policy.rotation_deg,"wall_endpoint_m":policy.wall_endpoint_m,"attachment_gap_m":policy.attachment_gap_m}},"checkpoint":checkpoint,"source_id":base.get("source_id"),"source_fingerprints":baseline.get("source_fingerprints",base.get("source_fingerprints",{})),"candidate_source_fingerprints":candidate.get("source_fingerprints",{}),"baseline_fingerprint":fp,"candidate_fingerprint":_canonical_hash(candidate),"checked_counts":{k:len(base.get(k,{}) or {}) for k in ("objects","walls","openings","floors")},"measurements":rows,"blocking_violations":violations,"upstream_object_findings":[x for x in violations if x["code"] in upstream_codes],"additional_room_twin_findings":[x for x in violations if x["code"] not in upstream_codes],"warnings":warnings,"informational_findings":informational,"unresolved_mappings":unresolved,"approved_corrections":approved,"asset_mapping_discrepancies":[x for x in violations if x["code"].startswith("asset_")],"insufficient_evidence":unresolved}


def _approved_match(corr,b,c,fp,policy):
    """Return explicitly authorized fields, or False. No partial/implicit approvals."""
    provenance=corr.get("approval_provenance")
    allowed={"position","dimensions","rotation_matrix","parent_wall","attachment","width","height","sill","wall_offset"}
    fields=corr.get("authorized_fields")
    previous=corr.get("previous_geometry"); proposed=corr.get("proposed_geometry")
    identity=b.get("source_uuid") or b.get("id")
    if corr.get("approved") is not True or not isinstance(provenance,dict): return False
    if not all(isinstance(provenance.get(k),str) and provenance[k].strip() for k in ("approver_id","approval_id","approved_at")): return False
    try:
        approved_at=datetime.fromisoformat(provenance["approved_at"].replace("Z","+00:00"))
        if approved_at.tzinfo is None: return False
    except ValueError: return False
    if not all(isinstance(corr.get(k),str) and corr[k].strip() for k in ("correction_id","reason","evidence_ref")): return False
    if corr.get("source_identity") not in (identity,b.get("source_uuid"),b.get("id")) or corr.get("baseline_fingerprint")!=fp or corr.get("policy")!=policy: return False
    if not isinstance(fields,list) or not fields or any(not isinstance(x,str) or x not in allowed for x in fields) or len(set(fields))!=len(fields): return False
    if not isinstance(previous,dict) or not isinstance(proposed,dict) or set(previous)!=set(fields) or set(proposed)!=set(fields): return False
    if any(k not in b or b[k]!=previous[k] for k in fields): return False
    if any(k not in c or c[k]!=proposed[k] for k in fields): return False
    if all(previous[k]==proposed[k] for k in fields): return False
    # Validate authorized values as data, and prevent an unrelated field from being used to
    # authorize hidden movement or geometry loss.
    for k in fields:
        value=proposed[k]
        if k in {"position","dimensions"} and (not _finite(value) or len(value)!=3): return False
        if k=="position" and any(not math.isfinite(float(x)) for x in value): return False
        if k=="dimensions" and any(float(x)<=0 for x in value): return False
        if k=="rotation_matrix" and not _rotation_valid(value): return False
        if k in {"width","height"} and (not isinstance(value,(int,float)) or not math.isfinite(value) or value<=0): return False
        if k in {"sill","wall_offset"} and (not isinstance(value,(int,float)) or not math.isfinite(value)): return False
    return set(fields)


def _attachment_metrics(obj, candidate, base_wall, candidate_wall):
    """Signed center-to-wall face gap from oriented rectangular local footprint."""
    def gap(o,w):
        if not o or not w or not o.get("position") or not o.get("dimensions") or not o.get("rotation_matrix"): return None
        try:
            a=w["start"][:2]; b=w["end"][:2]; dx,dy=b[0]-a[0],b[1]-a[1]; length=math.hypot(dx,dy)
            if length<=EPS: return None
            tangent=[dx/length,dy/length]; normal=[-tangent[1],tangent[0]]
            r=o["rotation_matrix"]; xaxis=[r[0][0],r[1][0]]; yaxis=[r[0][1],r[1][1]]
            width,depth=o["dimensions"][:2]
            radius=.5*(abs(xaxis[0]*normal[0]+xaxis[1]*normal[1])*width+abs(yaxis[0]*normal[0]+yaxis[1]*normal[1])*depth)
            signed=(o["position"][0]-a[0])*normal[0]+(o["position"][1]-a[1])*normal[1]
            along=(o["position"][0]-a[0])*tangent[0]+(o["position"][1]-a[1])*tangent[1]
            tangent_radius=.5*(abs(xaxis[0]*tangent[0]+xaxis[1]*tangent[1])*width+abs(yaxis[0]*tangent[0]+yaxis[1]*tangent[1])*depth)
            face=abs(signed)-radius-float(w.get("thickness",0))/2
            align=max(abs(xaxis[0]*tangent[0]+xaxis[1]*tangent[1]),abs(yaxis[0]*tangent[0]+yaxis[1]*tangent[1]))
            within=along+tangent_radius>=-EPS and along-tangent_radius<=length+EPS
            fully_within=along-tangent_radius>=-EPS and along+tangent_radius<=length+EPS
            return face,math.degrees(math.acos(max(-1,min(1,align)))),within,fully_within
        except (KeyError,TypeError,ValueError,IndexError): return None
    bg=gap(obj,base_wall); cg=gap(candidate,candidate_wall)
    if bg is None or cg is None: return None
    return {"baseline_face_gap_m":bg[0],"candidate_face_gap_m":cg[0],"face_gap_change_m":cg[0]-bg[0],"baseline_axis_to_wall_angle_deg":bg[1],"candidate_axis_to_wall_angle_deg":cg[1],"axis_to_wall_angle_change_deg":abs(cg[1]-bg[1]),"baseline_within_wall_extent":bg[2],"candidate_within_wall_extent":cg[2],"baseline_fully_within_wall_extent":bg[3],"candidate_fully_within_wall_extent":cg[3]}


def _compare_walls(old,new,policy,violations,rows):
    for wid,b in old.items():
        c=new.get(wid)
        if not c: violations.append({"code":"missing_wall","entity_id":wid,"detail":"baseline wall is absent"}); continue
        if c.get("geometry_quality")=="world_aabb":
            rows.append({"kind":"wall","entity_id":wid,"geometry_quality":"world_aabb"})
            continue
        try:
            a0=_vec(b["start"],len(b["start"]),"wall.start"); a1=_vec(b["end"],len(b["end"]),"wall.end"); z0=_vec(c["start"],len(c["start"]),"wall.start"); z1=_vec(c["end"],len(c["end"]),"wall.end")
            if len(a0)!=len(a1) or len(z0)!=len(z1): raise ValueError("wall endpoint vector lengths differ")
            # Compare common world coordinates, retaining Z when supplied.
            n=min(len(a0),len(a1),len(z0),len(z1)); a0=a0[:n];a1=a1[:n];z0=z0[:n];z1=z1[:n]
            direct=max(math.dist(a0,z0),math.dist(a1,z1)); reverse=max(math.dist(a0,z1),math.dist(a1,z0)); d=min(direct,reverse)
            l0=math.dist(a0,a1); l1=math.dist(z0,z1); angle=abs(math.degrees(math.atan2(a1[1]-a0[1],a1[0]-a0[0])-math.atan2(z1[1]-z0[1],z1[0]-z0[0])))%180; angle=min(angle,180-angle)
            height_delta=(c.get("height")-b.get("height")) if c.get("height") is not None and b.get("height") is not None else None
            thickness_delta=(c.get("thickness")-b.get("thickness")) if isinstance(c.get("thickness"),(int,float)) and isinstance(b.get("thickness"),(int,float)) else None
            rows.append({"kind":"wall","entity_id":wid,"endpoint_displacement_m":d,"length_change_m":l1-l0,"orientation_change_deg":angle,"height_change_m":height_delta,"thickness_change_m":thickness_delta})
            if d>policy.wall_endpoint_m+EPS: violations.append({"code":"wall_endpoint_displacement","entity_id":wid,"detail":f"endpoint displacement {d:.6f} m"})
            if b.get("thickness") is not None and c.get("thickness") is None: violations.append({"code":"wall_thickness_unavailable","entity_id":wid,"detail":"candidate wall thickness is unavailable"})
            elif thickness_delta is not None and abs(thickness_delta)>policy.wall_endpoint_m+EPS: violations.append({"code":"wall_thickness_change","entity_id":wid,"detail":"wall thickness changed"})
            if b.get("height") is not None and c.get("height") is None: violations.append({"code":"wall_height_unavailable","entity_id":wid,"detail":"candidate wall height is unavailable"})
            elif height_delta is not None and abs(height_delta)>policy.vertical_m+EPS: violations.append({"code":"wall_height_change","entity_id":wid,"detail":f"wall height changed by {height_delta:.6f} m"})
        except (KeyError,ValueError,TypeError): violations.append({"code":"invalid_wall_geometry","entity_id":wid,"detail":"wall endpoints are unavailable or invalid"})
    for wid in new.keys()-old.keys(): pass


def _compare_opening_wall_offsets(old,new,old_walls,new_walls,policy,violations,rows,authorized_by_entity=None):
    authorized_by_entity=authorized_by_entity or {}
    for oid,b in old.items():
        c=new.get(oid)
        if not c: continue
        authorized=authorized_by_entity.get(oid,set())
        if b.get("parent_wall") is not None and c.get("parent_wall") is None:
            if "parent_wall" not in authorized: rows.append({"kind":"opening","entity_id":oid,"parent_wall":"candidate parent unavailable"})
        elif b.get("parent_wall")!=c.get("parent_wall") and b.get("parent_wall") is not None and "parent_wall" not in authorized: violations.append({"code":"opening_parent_wall_changed","entity_id":oid,"detail":"opening parent wall changed"})
        if isinstance(b.get("wall_offset"),(int,float)) and isinstance(c.get("wall_offset"),(int,float)) and math.isfinite(b["wall_offset"]) and math.isfinite(c["wall_offset"]):
            d=abs(c["wall_offset"]-b["wall_offset"])
            bw=old_walls.get(b.get("parent_wall"),{}); cw=new_walls.get(c.get("parent_wall"),{})
            old_start=bw.get("start",[]); old_end=bw.get("end",[]); new_start=cw.get("start",[]); new_end=cw.get("end",[])
            endpoints_valid=all(_finite(v) and len(v)>=2 for v in (old_start,old_end,new_start,new_end))
            bl=math.dist(old_start[:2],old_end[:2]) if endpoints_valid else None
            cl=math.dist(new_start[:2],new_end[:2]) if endpoints_valid else None
            orientation_reversed=endpoints_valid and ((old_end[0]-old_start[0])*(new_end[0]-new_start[0])+(old_end[1]-old_start[1])*(new_end[1]-new_start[1])<0)
            reversed_equivalent=orientation_reversed and bl is not None and cl is not None and abs(c["wall_offset"]-(bl-b["wall_offset"]))<=policy.horizontal_m+EPS and abs(bl-cl)<=policy.wall_endpoint_m+EPS
            if reversed_equivalent: d=0.0
            rows.append({"kind":"opening","entity_id":oid,"wall_relative_offset_change_m":d})
            # absolute opening position is separately checked; relative check catches edits hidden by wall motion.
            if d>policy.horizontal_m+EPS and "wall_offset" not in authorized: violations.append({"code":"opening_wall_offset_changed","entity_id":oid,"detail":f"wall-relative offset changed {d:.6f} m"})
