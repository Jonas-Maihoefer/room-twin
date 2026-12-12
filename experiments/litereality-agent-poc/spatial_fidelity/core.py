"""Canonical geometry, immutable baselines, and deterministic comparisons (stdlib only)."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

SCHEMA = "room-twin-spatial-baseline/v1"
EPS = 1e-9


class BaselineError(ValueError):
    pass


def _finite(values: Any) -> bool:
    return isinstance(values, (list, tuple)) and all(isinstance(v, (int, float)) and math.isfinite(v) for v in values)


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
    identity_map = identity_map or {}
    attachments = attachments or {}
    snap = _clean_snapshot({"source_id": source_id, "source_fingerprints": source_fingerprints or {},
                            "coordinate_frame": {"units": "meters", "up": "Z", "axes": "blender",
                                                 "source_axes": "arkit_y_up", "matrix_order": matrix_order},
                            "objects": {}, "walls": {}, "openings": {}, "floors": {}, "diagnostics": []})
    def elements(key):
        val = room.get(key, [])
        if not isinstance(val, list):
            snap["diagnostics"].append({"severity": "blocking", "code": "invalid_collection", "entity": key})
            return []
        return val
    def common(item):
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
        snap["walls"][g["id"]] = g
    for item in elements("floors"):
        uid, g = common(item)
        if g:
            snap["floors"][g["id"]] = g
            snap["floor_elevation"] = g["position"][2]
            xaxis=[g["rotation_matrix"][i][0] for i in range(3)]; yaxis=[g["rotation_matrix"][i][1] for i in range(3)]
            corners=[]
            for sx in (-.5,.5):
                for sy in (-.5,.5):
                    corners.append([g["position"][i]+sx*g["dimensions"][0]*xaxis[i]+sy*g["dimensions"][1]*yaxis[i] for i in range(3)])
            snap["floor_bounds_xy"]=[min(v[0] for v in corners),max(v[0] for v in corners),min(v[1] for v in corners),max(v[1] for v in corners)]
    for group in ("doors", "windows", "openings"):
        for item in elements(group):
            uid, g = common(item)
            if not g: continue
            w, d, h = g["dimensions"]
            sill = g["position"][2] - h / 2 - snap.get("floor_elevation", 0.0)
            g.update({"width": w, "height": h, "sill": sill,
                      "wall_offset": None, "parent_wall_uuid": item.get("parentIdentifier")})
            parent = g.get("parent_wall")
            wall = next((v for v in snap["walls"].values() if v.get("source_uuid") == parent or v["id"] == parent), None)
            if wall:
                ax = [wall["end"][i] - wall["start"][i] for i in range(3)]
                length = math.sqrt(sum(x*x for x in ax))
                if length > EPS: g["wall_offset"] = sum((g["position"][i]-wall["start"][i])*ax[i]/length for i in range(3))
            snap["openings"][g["id"]] = g
    snap["source_metadata"] = metadata or {}
    return snap


def from_room_layout(layout: dict, *, entity_map: dict[str, str] | None = None, manifest: dict | None = None) -> dict:
    """Adapt pipeline room_layout.json. Its `size` is a world AABB, never local size."""
    entity_map = entity_map or {}
    snap = _clean_snapshot({"source_id": layout.get("scene", "candidate"), "objects": {}, "walls": {}, "openings": {},
                            "floors": {}, "coordinate_frame": layout.get("coordinate_frame", {}), "diagnostics": [],
                            "evidence": "compiled world AABBs; oriented local geometry unavailable"})
    items = layout.get("objects", [])
    seen = set()
    manifest_by_glb={Path(a.get("glb","")).name:a for a in (manifest or {}).get("assets",[]) if a.get("glb")}
    for item in items if isinstance(items, list) else []:
        oid = str(entity_map.get(str(item.get("id", "")), item.get("id", "")))
        if not oid or oid in seen:
            snap["diagnostics"].append({"severity":"blocking","code":"missing_or_duplicate_candidate_identity","entity":oid or None})
            continue
        seen.add(oid)
        try:
            center = _vec(item.get("center"), 3, f"{oid}.center")
            size = _vec(item.get("size"), 3, f"{oid}.size")
            category=item.get("category", "unknown")
            entity={"id": oid, "category": category,
                "position": center, "world_aabb_size": size, "geometry_quality": "world_aabb",
                "attached_to": item.get("attached_to"), "rests_on": item.get("rests_on"),
                "source_glb": item.get("source_glb")}
            glb=item.get("source_glb")
            if glb:
                asset=manifest_by_glb.get(Path(str(glb)).name)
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
    for oid, obj in (shell.get("objects") or {}).items():
        try:
            center = _vec(obj.get("center"),3,f"{oid}.center"); size = _vec(obj.get("size"),3,f"{oid}.size")
            yaw = float(obj.get("yaw",0)); c,s=math.cos(math.radians(yaw)),math.sin(math.radians(yaw))
            snap["objects"][oid] = {"id":oid,"category":obj.get("category","unknown"),"position":center,"dimensions":size,"rotation_matrix":[[c,-s,0],[s,c,0],[0,0,1]],"yaw_deg":yaw,"parent_wall":obj.get("parent_wall"),"attachment":obj.get("attachment"),"merged_members":obj.get("merged_members",{}),"geometry_quality":"oriented_local"}
        except (ValueError,TypeError) as e: snap["diagnostics"].append({"severity":"blocking","code":"invalid_geometry","entity":oid,"detail":str(e)})
    for wid,w in (shell.get("walls") or {}).items():
        try: snap["walls"][wid]={"id":wid,"start":_vec(w.get("start"),len(w.get("start",[])),f"{wid}.start"),"end":_vec(w.get("end"),len(w.get("end",[])),f"{wid}.end"),"thickness":float(w.get("thickness",0.0)),"geometry_quality":"oriented_local"}
        except (ValueError,TypeError) as e: snap["diagnostics"].append({"severity":"blocking","code":"invalid_geometry","entity":wid,"detail":str(e)})
    for oid,op in (shell.get("openings") or {}).items():
        try:
            wid=op.get("wall"); w=snap["walls"].get(wid)
            if w is None: raise ValueError(f"parent wall {wid!r} is missing")
            start=w["start"][:2]; end=w["end"][:2]; dx,dy=end[0]-start[0],end[1]-start[1]; length=math.hypot(dx,dy)
            if length<=EPS: raise ValueError("parent wall has zero length")
            offset=float(op["offset"]); width=float(op["width"]); height=float(op["height"]); sill=float(op.get("sill",0.0)); z=float(shell.get("floor_z",0.0))+sill+height/2
            center=[start[0]+dx/length*offset,start[1]+dy/length*offset,z]
            yaw=math.degrees(math.atan2(dy,dx)); c,s=math.cos(math.radians(yaw)),math.sin(math.radians(yaw))
            snap["openings"][oid]={"id":oid,"position":center,"dimensions":[width,0.0,height],"width":width,"height":height,"sill":sill,"parent_wall":wid,"wall_offset":offset,"yaw_deg":yaw,"rotation_matrix":[[c,-s,0],[s,c,0],[0,0,1]],"geometry_quality":"oriented_local"}
        except (KeyError,ValueError,TypeError) as e: snap["diagnostics"].append({"severity":"blocking","code":"invalid_opening_geometry","entity":oid,"detail":str(e)})
    snap["floor_elevation"] = shell.get("floor_z")
    verts=(shell.get("floor") or {}).get("verts") or []
    if verts:
        try:
            points=[_vec(v,3,"floor vertex") for v in verts]
            snap["floor_bounds_xy"]=[min(v[0] for v in points),max(v[0] for v in points),min(v[1] for v in points),max(v[1] for v in points)]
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


def compare(baseline: dict, candidate: dict, policy: Policy | None = None, *, checkpoint="candidate", corrections: list[dict] | None=None) -> dict:
    """Compare a canonical snapshot against original baseline; never uses prior checkpoints."""
    policy=policy or Policy.strict(); base=baseline.get("geometry",baseline); fp=baseline.get("baseline_fingerprint") or _canonical_hash(base)
    violations=[]; warnings=[]; unresolved=[]; rows=[]; approved=[]
    def finding(code,entity,detail,severity="blocking"):
        item={"code":code,"entity_id":entity,"detail":detail}
        (violations if severity=="blocking" else warnings).append(item)
    for d in candidate.get("diagnostics",[]): finding(d.get("code","candidate_diagnostic"),d.get("entity"),d.get("detail","invalid candidate"),d.get("severity","blocking"))
    for d in base.get("diagnostics",[]): finding("invalid_baseline_"+d.get("code","measurement"),d.get("entity"),d.get("detail","original source measurement invalid"),"blocking")
    correction_map={}
    for corr in corrections or []:
        if not isinstance(corr,dict) or not corr.get("source_identity"):
            finding("invalid_correction_record",None,"correction record must be a mapping with source_identity")
        else: correction_map[corr["source_identity"]]=corr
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
                if rep is None: finding("missing_identity",oid,f"baseline {coll[:-1]} has no candidate geometry")
                else: unresolved.append({"entity_id":oid,"limitation":"merged representation lacks per-member geometry; identity retained but spatial fidelity cannot be independently checked"})
                continue
            if coll in ("objects","openings","floors"):
                bp=b.get("position"); cp=c.get("position")
                if not _finite(bp) or not _finite(cp): finding("missing_or_invalid_position",oid,"position is missing, ambiguous or nonfinite"); continue
                delta=[cp[i]-bp[i] for i in range(3)]; h=math.hypot(delta[0],delta[1]); v=abs(delta[2]); total=math.sqrt(sum(x*x for x in delta))
                row={"entity_id":oid,"kind":coll[:-1],"horizontal_displacement_m":h,"vertical_displacement_m":v,"total_displacement_m":total}
                limits=policy.limits(c.get("category",b.get("category","unknown")))
                informational=[]
                if b.get("category") and c.get("category") and b.get("category")!=c.get("category"):
                    informational.append({"code":"category_refined","entity_id":oid,"detail":f"category refined {b['category']} -> {c['category']}; source identity is preserved"})
                # AABB size is world aligned; report limitation and never compare it as local dimensions.
                bd=b.get("dimensions"); cd=c.get("dimensions") if c.get("geometry_quality")!="world_aabb" else None
                if coll=="openings" and c.get("geometry_quality")!="world_aabb":
                    bd=[b.get("width"),b.get("height")]; cd=[c.get("width"),c.get("height")]
                if c.get("geometry_quality")=="world_aabb":
                    unresolved.append({"entity_id":oid,"limitation":"compiled geometry exposes only world AABB; local dimensions, orientation, origin and hierarchy transforms are not recoverable"})
                if bd and cd and len(bd)==len(cd):
                    labels=("width","height") if coll=="openings" else ("local_x","local_y","local_z")
                    row["dimension_changes"]=[{"axis":labels[i],"absolute_m":cd[i]-bd[i],"relative":(cd[i]-bd[i])/bd[i] if abs(bd[i])>EPS else None} for i in range(len(bd))]
                    if coll=="openings":
                        sill_delta=c.get("sill")-b.get("sill") if c.get("sill") is not None and b.get("sill") is not None else None
                        row["sill_change_m"]=sill_delta
                        if sill_delta is not None and abs(sill_delta)>limits["vertical_m"]+EPS: finding("opening_sill_change",oid,f"sill changed by {sill_delta:.6f} m")
                angle=_angle(b.get("rotation_matrix"),c.get("rotation_matrix"))
                if angle is None and b.get("yaw_deg") is not None and c.get("yaw_deg") is not None: angle=abs((c["yaw_deg"]-b["yaw_deg"]+180)%360-180)
                row["rotation_difference_deg"]=angle
                row["parent_wall_changed"]=(b.get("parent_wall")!=c.get("parent_wall")) if b.get("parent_wall") is not None and c.get("parent_wall") is not None else None
                if c.get("attached_to") and not b.get("attachment"):
                    warnings.append({"code":"attachment_classification_unverified","entity_id":oid,"detail":"candidate declares a wall attachment with no explicit source classification"})
                corr=correction_map.get(b.get("source_uuid") or oid)
                if corr and _approved_match(corr,b,c,fp,policy.name):
                    approved.append({"entity_id":oid,"correction_id":corr.get("correction_id"),"reason":corr.get("reason")}); rows.append(row); continue
                # explicit attachment checks independent of ordinary movement limits
                attachment=b.get("attachment") or {}
                if attachment:
                    wid=attachment.get("wall_id")
                    if c.get("parent_wall") not in (None,wid): finding("wall_attachment_changed",oid,f"expected wall {wid}, got {c.get('parent_wall')}")
                    result=_attachment_metrics(b,c,base.get("walls",{}).get(wid),candidate.get("walls",{}).get(wid)) if wid else None
                    if result is None:
                        unresolved.append({"entity_id":oid,"limitation":"explicit attachment exists but oriented object face or parent wall geometry is insufficient to measure clearance"})
                    else:
                        row["wall_attachment"]=result
                        if abs(result["face_gap_change_m"])>policy.attachment_gap_m+EPS:
                            finding("wall_attachment_gap_changed",oid,f"oriented face-to-wall gap changed by {abs(result['face_gap_change_m']):.3f} m")
                        if result["candidate_face_gap_m"]>policy.attachment_gap_m+EPS:
                            finding("wall_attachment_lost",oid,f"fixture face is {result['candidate_face_gap_m']:.3f} m from wall {wid}")
                if h>limits["horizontal_m"]+EPS: finding("horizontal_displacement",oid,f"{h:.6f} m exceeds {limits['horizontal_m']} m")
                if v>limits["vertical_m"]+EPS: finding("vertical_displacement",oid,f"{v:.6f} m exceeds {limits['vertical_m']} m")
                if bd and cd:
                    tol=limits["dimension_relative"]
                    for i,(x,y) in enumerate(zip(bd,cd)):
                        if x<=EPS or y<0: finding("invalid_dimension",oid,f"dimension axis {i} is not positive")
                        elif tol is not None and abs(y-x)/x>tol+EPS: finding("dimension_change",oid,f"axis {i}: {abs(y-x)/x:.1%} exceeds {tol:.1%}")
                elif bd and not cd: unresolved.append({"entity_id":oid,"limitation":"candidate has no oriented local dimensions"})
                if angle is not None and limits["rotation_deg"] is not None and angle>limits["rotation_deg"]+EPS: finding("rotation_change",oid,f"{angle:.4f} degrees exceeds {limits['rotation_deg']} degrees")
                elif angle is None: warnings.append({"code":"rotation_unavailable","entity_id":oid,"detail":"candidate orientation unavailable; rotation comparison not performed"})
                if b.get("parent_wall") and c.get("parent_wall") is None:
                    unresolved.append({"entity_id":oid,"limitation":"candidate object does not expose a parent wall mapping"})
                elif b.get("parent_wall") and c.get("parent_wall") != b.get("parent_wall"):
                    finding("wall_attachment_changed",oid,f"parent wall changed from {b.get('parent_wall')} to {c.get('parent_wall')}")
                rows.append(row)
                warnings.extend(informational)
        for oid in new.keys()-old.keys():
            warnings.append({"code":"additional_candidate_entity","entity_id":oid,"detail":"candidate-only geometry is permitted; identity/provenance may require review"})
    _compare_walls(base.get("walls",{}),candidate.get("walls",{}),policy,violations,rows)
    _compare_opening_wall_offsets(base.get("openings",{}),candidate.get("openings",{}),policy,violations,rows)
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
    informational=[w for w in warnings if w["code"] in {"additional_candidate_entity","category_refined"}]
    return {"passed":not violations and not unresolved,"policy":{"name":policy.name,"thresholds":{"horizontal_m":policy.horizontal_m,"vertical_m":policy.vertical_m,"dimension_relative":({"furniture":0.15,"other":0.35} if policy.name=="upstream-layout" else policy.dimension_relative),"rotation_deg":policy.rotation_deg,"wall_endpoint_m":policy.wall_endpoint_m,"attachment_gap_m":policy.attachment_gap_m}},"checkpoint":checkpoint,"source_id":base.get("source_id"),"source_fingerprints":baseline.get("source_fingerprints",base.get("source_fingerprints",{})),"candidate_source_fingerprints":candidate.get("source_fingerprints",{}),"baseline_fingerprint":fp,"candidate_fingerprint":_canonical_hash(candidate),"checked_counts":{k:len(base.get(k,{}) or {}) for k in ("objects","walls","openings","floors")},"measurements":rows,"blocking_violations":violations,"warnings":warnings,"informational_findings":informational,"unresolved_mappings":unresolved,"approved_corrections":approved,"asset_mapping_discrepancies":[x for x in violations if x["code"].startswith("asset_")],"insufficient_evidence":unresolved}


def _approved_match(corr,b,c,fp,policy):
    provenance=corr.get("approval_provenance") or {}
    if corr.get("approved") is not True or not all(provenance.get(k) for k in ("approver_id","approval_id","approved_at")) or not corr.get("reason") or not corr.get("evidence_ref"): return False
    if corr.get("baseline_fingerprint")!=fp or corr.get("policy") not in (policy,"any"): return False
    proposed=corr.get("proposed_geometry")
    previous=corr.get("previous_geometry") or {}
    fields=("position","dimensions","rotation_matrix","parent_wall","attachment")
    old_matches=all(b.get(k)==previous.get(k) for k in fields if k in previous)
    new_matches=isinstance(proposed,dict) and all(c.get(k)==proposed.get(k) for k in fields if k in proposed)
    return old_matches and new_matches and bool(corr.get("correction_id"))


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
            face=abs(signed)-radius-float(w.get("thickness",0))/2
            align=max(abs(xaxis[0]*tangent[0]+xaxis[1]*tangent[1]),abs(yaxis[0]*tangent[0]+yaxis[1]*tangent[1]))
            return face,math.degrees(math.acos(max(-1,min(1,align))))
        except (KeyError,TypeError,ValueError,IndexError): return None
    bg=gap(obj,base_wall); cg=gap(candidate,candidate_wall)
    if bg is None or cg is None: return None
    return {"baseline_face_gap_m":bg[0],"candidate_face_gap_m":cg[0],"face_gap_change_m":cg[0]-bg[0],"baseline_axis_to_wall_angle_deg":bg[1],"candidate_axis_to_wall_angle_deg":cg[1],"axis_to_wall_angle_change_deg":abs(cg[1]-bg[1])}


def _compare_walls(old,new,policy,violations,rows):
    for wid,b in old.items():
        c=new.get(wid)
        if not c: violations.append({"code":"missing_wall","entity_id":wid,"detail":"baseline wall is absent"}); continue
        if c.get("geometry_quality")=="world_aabb":
            rows.append({"kind":"wall","entity_id":wid,"geometry_quality":"world_aabb"})
            continue
        try:
            a0=_vec(b["start"],len(b["start"]),"wall.start")[:2]; a1=_vec(b["end"],len(b["end"]),"wall.end")[:2]; z0=_vec(c["start"],len(c["start"]),"wall.start")[:2]; z1=_vec(c["end"],len(c["end"]),"wall.end")[:2]
            direct=max(math.dist(a0,z0),math.dist(a1,z1)); reverse=max(math.dist(a0,z1),math.dist(a1,z0)); d=min(direct,reverse)
            l0=math.dist(a0,a1); l1=math.dist(z0,z1); angle=abs(math.degrees(math.atan2(a1[1]-a0[1],a1[0]-a0[0])-math.atan2(z1[1]-z0[1],z1[0]-z0[0])))%180; angle=min(angle,180-angle)
            rows.append({"kind":"wall","entity_id":wid,"endpoint_displacement_m":d,"length_change_m":l1-l0,"orientation_change_deg":angle,"thickness_change_m":c.get("thickness",0)-b.get("thickness",0)})
            if d>policy.wall_endpoint_m+EPS: violations.append({"code":"wall_endpoint_displacement","entity_id":wid,"detail":f"endpoint displacement {d:.6f} m"})
            if abs(c.get("thickness",0)-b.get("thickness",0))>policy.wall_endpoint_m+EPS: violations.append({"code":"wall_thickness_change","entity_id":wid,"detail":"wall thickness changed"})
        except (KeyError,ValueError,TypeError): violations.append({"code":"invalid_wall_geometry","entity_id":wid,"detail":"wall endpoints are unavailable or invalid"})
    for wid in new.keys()-old.keys(): pass


def _compare_opening_wall_offsets(old,new,policy,violations,rows):
    for oid,b in old.items():
        c=new.get(oid)
        if not c: continue
        if b.get("parent_wall") is not None and c.get("parent_wall") is None:
            rows.append({"kind":"opening","entity_id":oid,"parent_wall":"candidate parent unavailable"})
        elif b.get("parent_wall")!=c.get("parent_wall") and b.get("parent_wall") is not None: violations.append({"code":"opening_parent_wall_changed","entity_id":oid,"detail":"opening parent wall changed"})
        if b.get("wall_offset") is not None and c.get("wall_offset") is not None:
            d=abs(c["wall_offset"]-b["wall_offset"]); rows.append({"kind":"opening","entity_id":oid,"wall_relative_offset_change_m":d})
            # absolute opening position is separately checked; relative check catches edits hidden by wall motion.
            if d>policy.horizontal_m+EPS: violations.append({"code":"opening_wall_offset_changed","entity_id":oid,"detail":f"wall-relative offset changed {d:.6f} m"})
