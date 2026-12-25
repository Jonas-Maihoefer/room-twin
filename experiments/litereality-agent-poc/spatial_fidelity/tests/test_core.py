import json
import math
from pathlib import Path

import pytest

from spatial_fidelity.core import BaselineError, Policy, _canonical_hash, compare, from_room_layout, from_roomplan, from_shell, load_baseline, normalize_transform, save_baseline


def item(uid="u1", pos=(1, 2, 3), dims=(2, 1, 0), category="door", parent=None):
    # ARKit column-major identity transform with the given translation.
    return {"identifier":uid,"category":{category:{}},"dimensions":list(dims),"transform":[1,0,0,0, 0,1,0,0, 0,0,1,0, *pos,1],"parentIdentifier":parent}


def source(objects=None, walls=None, doors=None):
    return {"objects":objects or [],"walls":walls or [],"doors":doors or [],"windows":[],"openings":[],"floors":[]}


def test_arkit_mapping_dimensions_and_yaw_equivalence():
    room=source(objects=[item("table",(1,2,3),(1,2,3),"table")])
    base=from_roomplan(room,source_id="s")
    base.update({"floor_elevation":0,"ceiling_elevation":2.5,"floor_polygon":[[0,0],[4,0],[4,3],[0,3]]})
    obj=base["objects"]["table"]
    assert obj["position"]==[1,-3,2]
    assert obj["dimensions"]==[1,3,2]
    candidate={"objects":{"table":{**obj,"yaw_deg":-180,"rotation_matrix":[[-1,0,0],[0,-1,0],[0,0,1]]}},"walls":{},"openings":{},"floors":{},"floor_elevation":0,"ceiling_elevation":2.5,"floor_polygon":[[0,0],[4,0],[4,3],[0,3]]}
    obj["yaw_deg"]=180; obj["rotation_matrix"]=[[-1,0,0],[0,-1,0],[0,0,1]]
    assert compare(base,candidate)["passed"]


def test_row_and_column_major_parent_transform_normalization():
    col=[1,0,0,0,0,1,0,0,0,0,1,0,1,2,3,1]
    row=[1,0,0,1,0,1,0,2,0,0,1,3,0,0,0,1]
    assert normalize_transform(col)["position"]==[1,-3,2]
    assert normalize_transform(row,matrix_order="row-major")["position"]==[1,-3,2]
    parent=[1,0,0,0,0,1,0,0,0,0,1,0,10,0,0,1]
    assert normalize_transform(col,parent_transform=parent)["position"]==[11,-3,2]


def test_yaw_wraparound_and_small_serialization_rounding_pass():
    floor={"verts":[[0,0,0],[4,0,0],[4,3,0],[0,3,0]]}
    original={"floor_z":0,"ceiling_z":2.5,"floor":floor,"walls":{},"openings":{},"objects":{"x":{"category":"chair","center":[0,0,0],"size":[1,.5,.75],"yaw":359.9}}}
    candidate=from_shell({"floor_z":.0002,"ceiling_z":2.5002,"floor":floor,"walls":{},"openings":{},"objects":{"x":{"category":"chair","center":[.0004,-.0002,.0003],"size":[1.0003,.5002,.7499],"yaw":-.1}}})
    base=from_shell(original)
    assert compare(base,candidate,Policy.strict())["passed"]


def test_strict_detects_displacement_dimensions_and_same_id():
    base=from_roomplan(source(objects=[item("Table1",(0,0,0),(1.19,.88,.76),"table")]),source_id="k")
    g=base["objects"]["Table1"]
    cand={"objects":{"Table1":{**g,"position":[-1.875,-.988,-1.1435],"dimensions":[.58,.48,.55]}},"walls":{},"openings":{},"floors":{}}
    r=compare(base,cand)
    assert not r["passed"]
    assert r["measurements"][0]["horizontal_displacement_m"] == pytest.approx(math.hypot(1.875,.988))
    assert {x["code"] for x in r["blocking_violations"]}>={"horizontal_displacement","vertical_displacement","dimension_change"}


def test_upstream_storage_boundary_and_category_dimension_threshold():
    base=from_roomplan(source(objects=[item("Storage0",(0,0,0),(1.344,.938,.7485),"storage")]),source_id="k")
    g=base["objects"]["Storage0"]
    # RoomPlan dims convert to [width, depth, height]. 0.590 horizontal and 32.1% depth pass.
    cand={"objects":{"Storage0":{**g,"position":[.398,.436,0],"dimensions":[1.2605,.5085,.938]}},"walls":{},"openings":{},"floors":{}}
    r=compare(base,cand,Policy.upstream())
    assert r["passed"]
    cand["objects"]["Storage0"]["position"][0]+=.02
    assert not compare(base,cand,Policy.upstream())["passed"]


def test_upstream_dimension_band_matches_candidate_category_semantics():
    storage = from_shell({"objects": {"x": {"category": "storage", "center": [0, 0, 0],
                                             "size": [1, 1, 1]}}, "walls": {}, "openings": {}})
    reclassified_table = from_shell({"objects": {"x": {"category": "table", "center": [0, 0, 0],
                                                       "size": [1.2, 1, 1]}}, "walls": {}, "openings": {}})
    assert not compare(storage, reclassified_table, Policy.upstream())["passed"]

    table = from_shell({"objects": {"x": {"category": "table", "center": [0, 0, 0],
                                           "size": [1, 1, 1]}}, "walls": {}, "openings": {}})
    reclassified_storage = from_shell({"objects": {"x": {"category": "storage", "center": [0, 0, 0],
                                                         "size": [1.2, 1, 1]}}, "walls": {}, "openings": {}})
    assert compare(table, reclassified_storage, Policy.upstream())["passed"]


def test_walls_reversed_endpoints_and_opening_moves_with_parent_still_fails():
    room=source(walls=[{"identifier":"w","category":{"wall":{}},"dimensions":[4,2.4,.1],"transform":[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]}],doors=[item("d",(1,1,1),(1,2,0),"door","w")])
    base=from_roomplan(room,source_id="s")
    wall=base["walls"]["w"]; opening=base["openings"]["d"]
    cand={"objects":{},"openings":{"d":{**opening,"position":[2,-1,1]}},"walls":{"w":{**wall,"start":wall["end"],"end":wall["start"]}},"floors":{}}
    r=compare(base,cand)
    assert any(v["code"]=="horizontal_displacement" for v in r["blocking_violations"])
    assert not any(v["code"]=="wall_endpoint_displacement" for v in r["blocking_violations"])
    moved_wall={**wall,"start":[wall["start"][0]+2,wall["start"][1]],"end":[wall["end"][0]+2,wall["end"][1]]}
    moved_opening={**opening,"position":[opening["position"][0]+2,opening["position"][1],opening["position"][2]]}
    together=compare(base,{"objects":{},"openings":{"d":moved_opening},"walls":{"w":moved_wall},"floors":{}})
    assert {v["code"] for v in together["blocking_violations"]}>={"horizontal_displacement","wall_endpoint_displacement"}


def test_zero_thickness_roomplan_wall_is_valid_baseline_geometry():
    wall={"identifier":"w","category":{"wall":{}},"dimensions":[4,2.4,0],
          "transform":[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]}
    baseline=from_roomplan(source(walls=[wall]),source_id="zero-thickness-wall")
    report=compare(baseline,baseline,Policy.diagnostic())
    assert not any(v["code"]=="invalid_baseline_invalid_dimensions" for v in report["blocking_violations"])


def test_missing_identity_invalid_numbers_and_duplicate_ids():
    base=from_roomplan(source(objects=[item("x"),item("y")]),source_id="s")
    cand={"objects":{"x":{**base["objects"]["x"],"position":[float("nan"),0,0]}},"walls":{},"openings":{},"floors":{}}
    r=compare(base,cand)
    assert {v["code"] for v in r["blocking_violations"]}>={"missing_identity","missing_or_invalid_position"}
    invalid=from_roomplan(source(objects=[{"identifier":"bad","dimensions":[1,1,1],"transform":[0]}]),source_id="s")
    assert any(v["code"]=="invalid_baseline_invalid_geometry" for v in compare(invalid,{"objects":{},"walls":{},"openings":{},"floors":{}})["blocking_violations"])
    layout={"objects":[{"id":"a","center":[0,0,0],"size":[1,1,1]},{"id":"a","center":[0,0,0],"size":[1,1,1]}]}
    assert from_room_layout(layout)["diagnostics"][0]["code"]=="missing_or_duplicate_candidate_identity"


def test_source_export_omission_keeps_identity_and_is_incomplete_not_a_pass():
    base=from_roomplan(source(objects=[item("x")]),source_id="s")
    base["source_fingerprints"]={"room.usdz":"sha256:abc"}
    candidate={"objects":{},"walls":{},"openings":{},"floors":{},
        "source_export_omissions":[{"source_identity":"x","artifact_fingerprint":"sha256:abc","reason":"source USDZ has no matching asset","evidence_ref":"investigation://export-check"}]}
    result=compare(base,candidate)
    assert not result["passed"]
    assert not any(v["code"]=="missing_identity" for v in result["blocking_violations"])
    assert any("source-export omission" in x["limitation"] for x in result["insufficient_evidence"])
    assert len(result["known_source_export_omissions"])==1
    stale={**candidate,"source_export_omissions":[{**candidate["source_export_omissions"][0],"artifact_fingerprint":"sha256:wrong"}]}
    assert any(v["code"]=="invalid_source_export_omission" for v in compare(base,stale)["blocking_violations"])


def test_merge_additional_entity_and_compiled_aabb_limitations():
    base=from_roomplan(source(objects=[item("chair1",category="chair"),item("chair2",category="chair")]),source_id="s")
    cand={"objects":{"cluster":{"id":"cluster","merged_members":{"chair1":{},"chair2":{}},"position":[0,-0,0],"world_aabb_size":[2,1,1],"geometry_quality":"world_aabb"},"photo":{"id":"photo","position":[0,0,0],"world_aabb_size":[1,1,1],"geometry_quality":"world_aabb"}},"walls":{},"openings":{},"floors":{}}
    r=compare(base,cand)
    assert any(x["entity_id"]=="chair1" for x in r["unresolved_mappings"])
    assert any(x["code"]=="additional_candidate_entity" and x["entity_id"]=="photo" for x in r["warnings"])


def test_compiled_mesh_can_disagree_with_unchanged_recipe():
    base=from_roomplan(source(objects=[item("table",(0,0,0),(1,.8,.75),"table")]),source_id="s")
    base.update({"floor_elevation":0,"ceiling_elevation":2.5,"floor_polygon":[[0,0],[4,0],[4,3],[0,3]]})
    recipe=from_shell({"floor_z":0,"ceiling_z":2.5,"floor":{"verts":[[0,0,0],[4,0,0],[4,3,0],[0,3,0]]},"walls":{},"openings":{},"objects":{"table":{"category":"table","center":[0,0,0],"size":[1,.75,.8],"yaw":0}}})
    assert compare(base,recipe)["passed"]
    # Compiled artifact is independently extracted and reports a moved mesh despite unchanged SHELL.
    compiled=from_room_layout({"objects":[{"id":"table","category":"table","center":[3,0,0],"size":[1.4,1.4,.75]}]})
    result=compare(base,compiled)
    assert not result["passed"]
    assert next(x for x in result["measurements"] if x["entity_id"]=="table")["horizontal_displacement_m"]==pytest.approx(3)
    assert result["insufficient_evidence"]


def test_manifest_asset_instance_mismatch_is_blocking():
    layout={"objects":[{"id":"Chair0","category":"chair","center":[0,0,0],"size":[1,1,1],"source_glb":"chair.glb"}]}
    snapshot=from_room_layout(layout,manifest={"assets":[{"glb":"Object/chair.glb","maps_to_prim":"Chair1"}]})
    result=compare({"objects":{},"walls":{},"openings":{},"floors":{}},snapshot)
    assert any(v["code"]=="asset_instance_mapping_mismatch" for v in result["blocking_violations"])


def test_explicit_wall_attachment_loss_is_independent_of_position_threshold():
    wall={"identifier":"wall","category":{"wall":{}},"dimensions":[4,2.4,.1],"transform":[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]}
    src=source(objects=[item("fixture",(0,0,0),(1,.8,.7),"storage")],walls=[wall])
    base=from_roomplan(src,source_id="s",attachments={"fixture":{"wall_id":"wall"}})
    # Preserve the ID, size and plausible room placement while backing the cabinet away from its wall.
    cand=from_shell({"floor_z":0,"walls":{"wall":{"start":[-2,0],"end":[2,0],"thickness":.1}},"openings":{},"objects":{"fixture":{"category":"storage","center":[0,1,0],"size":[1,.8,.7],"yaw":0}}})
    r=compare(base,cand)
    assert any(x["code"] in {"wall_attachment_lost","wall_attachment_gap_changed"} for x in r["blocking_violations"])


def test_baseline_is_versioned_fingerprinted_and_immutable(tmp_path):
    snap=from_roomplan(source(objects=[item("x")]),source_id="s")
    path=tmp_path/"baseline.json"; save_baseline(path,snap); load_baseline(path)
    changed=from_roomplan(source(objects=[item("x",(1,0,0))]),source_id="s")
    with pytest.raises(BaselineError): save_baseline(path,changed)
    data=json.loads(path.read_text()); data["geometry"]["source_id"]="edited"; path.write_text(json.dumps(data))
    with pytest.raises(BaselineError): load_baseline(path)


def test_correction_requires_approval_baseline_evidence_and_exact_geometry():
    base=from_roomplan(source(objects=[item("x")]),source_id="s")
    base.update({"floor_elevation":0,"ceiling_elevation":2.5,"floor_polygon":[[0,0],[4,0],[4,3],[0,3]]})
    fp=_canonical_hash(base); base["baseline_fingerprint"]=fp
    old=base["objects"]["x"]; new={**old,"position":[.1,-0,0]}; candidate={"objects":{"x":new},"walls":{},"openings":{},"floors":{}}
    candidate.update({"floor_elevation":0,"ceiling_elevation":2.5,"floor_polygon":[[0,0],[4,0],[4,3],[0,3]]})
    correction={"correction_id":"c1","source_identity":"x","authorized_fields":["position"],"approved":True,"previous_geometry":{"position":old["position"]},"proposed_geometry":{"position":new["position"]},"reason":"measured again","evidence_ref":"scan://rescan","approval_provenance":{"approver_id":"human-17","approval_id":"ticket-88","approved_at":"2026-12-12T10:00:00Z"},"baseline_fingerprint":fp,"policy":"strict"}
    accepted=compare(base,candidate,corrections=[correction])
    assert accepted["passed"] and accepted["approved_corrections"][0]["correction_id"]=="c1"
    rejected={**correction,"approval_provenance":{"agent_explanation":"looks safe"}}
    assert not compare(base,candidate,corrections=[rejected])["passed"]


def _approval(base, old, new, fields=("position",), **changes):
    return {"correction_id":"approval-1","source_identity":old.get("id"),"authorized_fields":list(fields),"approved":True,
        "previous_geometry":{k:old[k] for k in fields},"proposed_geometry":{k:new[k] for k in fields},
        "reason":"verified resurvey","evidence_ref":"evidence://survey-4",
        "approval_provenance":{"approver_id":"supervisor-1","approval_id":"ticket-3","approved_at":"2026-12-12T10:00:00Z"},
        "baseline_fingerprint":base.get("baseline_fingerprint"),"policy":"strict",**changes}


def test_approval_is_field_scoped_and_rejects_empty_unsupported_conflicting_or_wrong_baseline():
    base=from_roomplan(source(objects=[item("x",(0,0,0),(1,1,1),"table")]),source_id="s"); old=base["objects"]["x"]
    fp=_canonical_hash(base); base["baseline_fingerprint"]=fp
    new={**old,"position":[2,0,0],"dimensions":[.5,.5,.5],"rotation_matrix":[[0,-1,0],[1,0,0],[0,0,1]]}
    candidate={"objects":{"x":new},"walls":{},"openings":{},"floors":{}}
    valid=_approval(base,old,new)
    result=compare(base,candidate,corrections=[valid])
    codes={x["code"] for x in result["blocking_violations"]}
    assert "horizontal_displacement" not in codes
    assert "dimension_change" in codes
    assert "rotation_change" in codes
    for bad in (
        {**valid,"previous_geometry":{},"proposed_geometry":{}},
        {**valid,"authorized_fields":["position","made_up"],"previous_geometry":{"position":old["position"],"made_up":1},"proposed_geometry":{"position":new["position"],"made_up":2}},
        {**valid,"baseline_fingerprint":"wrong"},
        {**valid,"source_identity":"wrong"},
        {**valid,"proposed_geometry":{"position":old["position"]}},
    ):
        assert not compare(base,candidate,corrections=[bad])["passed"]
    tampered={**base,"baseline_fingerprint":"0"*64}
    assert any(v["code"]=="invalid_baseline_fingerprint" for v in compare(tampered,candidate)["blocking_violations"])
    assert any(v["code"]=="duplicate_or_conflicting_correction" for v in compare(base,candidate,corrections=[valid,{**valid,"correction_id":"approval-2"}])["blocking_violations"])


def test_approved_position_does_not_authorize_rotation_only():
    base=from_roomplan(source(objects=[item("x",(0,0,0),(1,1,1),"chair")]),source_id="s"); old=base["objects"]["x"]
    base["baseline_fingerprint"]=_canonical_hash(base)
    new={**old,"position":[.1,0,0],"rotation_matrix":[[0,-1,0],[1,0,0],[0,0,1]]}
    approval=_approval(base,old,new)
    result=compare(base,{"objects":{"x":new},"walls":{},"openings":{},"floors":{}},corrections=[approval])
    assert any(v["code"]=="rotation_change" for v in result["blocking_violations"])


def test_approved_resize_does_not_authorize_displacement():
    base=from_roomplan(source(objects=[item("x",(0,0,0),(1,1,1),"chair")]),source_id="s"); old=base["objects"]["x"]
    base["baseline_fingerprint"]=_canonical_hash(base)
    new={**old,"position":[.2,0,0],"dimensions":[1.02,1,1]}
    approval=_approval(base,old,new,fields=("dimensions",))
    result=compare(base,{"objects":{"x":new},"walls":{},"openings":{},"floors":{}},corrections=[approval])
    assert any(v["code"]=="horizontal_displacement" for v in result["blocking_violations"])


def test_pinned_upstream_candidate_category_controls_dimension_threshold():
    base=from_roomplan(source(objects=[item("table",(0,0,0),(1,1,1),"table")]),source_id="s"); old=base["objects"]["table"]
    candidate={"objects":{"table":{**old,"category":"storage","dimensions":[.8,.8,1]}},"walls":{},"openings":{},"floors":{}}
    r=compare(base,candidate,Policy.upstream())
    assert not any(v["code"]=="dimension_change" for v in r["blocking_violations"])
    candidate["objects"]["table"]["category"] = "table"
    assert any(v["code"]=="dimension_change" for v in compare(base,candidate,Policy.upstream())["blocking_violations"])
    assert any(v["code"]=="category_refined" for v in r["warnings"])


def test_floor_polygon_order_equivalence_and_shape_change():
    base={"objects":{},"walls":{},"openings":{},"floors":{},"floor_polygon":[[0,0],[4,0],[4,3],[0,3]],"floor_elevation":0}
    equivalent={**base,"floor_polygon":[[4,3],[4,0],[0,0],[0,3]]}
    differently_tessellated={**base,"floor_polygon":[[0,0],[2,0],[4,0],[4,3],[0,3]]}
    changed={**base,"floor_polygon":[[0,0],[4,0],[3,2],[0,3]]}
    assert not any(v["code"]=="floor_boundary_change" for v in compare(base,equivalent)["blocking_violations"])
    assert not any(v["code"]=="floor_boundary_change" for v in compare(base,differently_tessellated)["blocking_violations"])
    assert any(v["code"]=="floor_boundary_change" for v in compare(base,changed)["blocking_violations"])


def test_floor_surface_supersedes_unordered_floor_vertex_bag_but_still_checks_shape():
    surface = [[[0, 0], [4, 0], [4, 3], [0, 3]]]
    vertex_bag = [[0, 0], [4, 0], [4, 3], [0, 3], [0, 0], [2, 0], [4, 0]]
    base = {"objects": {}, "walls": {}, "openings": {}, "floors": {},
            "floor_polygon": vertex_bag, "floor_surface": surface,
            "floor_elevation": 0, "ceiling_elevation": 3}
    same_surface = {**base, "floor_polygon": [[2, 0], [4, 3], [0, 3], [4, 0]],
                    "floor_surface": [[surface[0][i] for i in (0, 1, 2, 3)]]}
    assert compare(base, same_surface, Policy.strict())["passed"]

    changed = {**same_surface, "floor_surface": [[[0, 0], [3.5, 0], [3.5, 3], [0, 3]]]}
    result = compare(base, changed, Policy.strict())
    assert not result["passed"]
    assert [violation["code"] for violation in result["blocking_violations"]] == ["floor_surface_change"]


def test_missing_orientation_and_malformed_canonical_collections_fail_closed():
    base=from_roomplan(source(objects=[item("x",category="chair")]),source_id="s"); obj=base["objects"]["x"]
    candidate={"objects":{"x":{k:v for k,v in obj.items() if k!="rotation_matrix"}},"walls":{},"openings":{},"floors":{}}
    result=compare(base,candidate)
    assert not result["passed"] and result["insufficient_evidence"]
    malformed=compare({"objects":{}},{"objects":{}})
    assert not malformed["passed"] and any(v["code"]=="invalid_collection" for v in malformed["blocking_violations"])


def test_wall_height_ceiling_and_opening_parent_motion_are_protected():
    base={"objects":{},"openings":{},"floors":{},"floor_elevation":0,"ceiling_elevation":2.5,
          "walls":{"w":{"id":"w","start":[0,0,0],"end":[4,0,0],"height":2.5,"thickness":.1}},
          "openings":{"d":{"id":"d","position":[1,0,1],"width":1,"height":2,"sill":0,"parent_wall":"w","wall_offset":1}}}
    changed={**base,"ceiling_elevation":2.7,"walls":{"w":{**base["walls"]["w"],"height":2.2}},
             "openings":{"d":{**base["openings"]["d"],"position":[3,0,1],"wall_offset":3}}}
    codes={x["code"] for x in compare(base,changed)["blocking_violations"]}
    assert {"ceiling_elevation_change","wall_height_change","horizontal_displacement","opening_wall_offset_changed"} <= codes


def test_reversed_wall_endpoints_reverse_opening_offset_without_false_alarm():
    base={"objects":{},"floors":{},"floor_elevation":0,
          "walls":{"w":{"id":"w","start":[0,0,0],"end":[4,0,0],"height":2.5,"thickness":.1}},
          "openings":{"d":{"id":"d","position":[1,0,1],"width":1,"height":2,"sill":0,"parent_wall":"w","wall_offset":1}}}
    candidate={**base,"walls":{"w":{**base["walls"]["w"],"start":[4,0,0],"end":[0,0,0]}},
               "openings":{"d":{**base["openings"]["d"],"wall_offset":3}}}
    result=compare(base,candidate)
    assert not any(v["code"] in {"opening_wall_offset_changed","wall_endpoint_displacement"} for v in result["blocking_violations"])


def _opening_fixture(order=("Door0", "Door1"), *, furniture=False):
    wall={"id":"w","start":[0,0,0],"end":[4,0,0],"height":2.5,"thickness":.1}
    openings={}
    for oid in order:
        index=0 if oid=="Door0" else 1
        openings[oid]={"id":oid,"source_uuid":f"uuid-{oid}","category":"door",
            "position":[1.0+index,0,1.0],"width":.9,"height":2.0,"sill":0.0,
            "parent_wall":"w","wall_offset":1.0+index,"yaw_deg":0.0,
            "rotation_matrix":[[1,0,0],[0,1,0],[0,0,1]],"geometry_quality":"oriented_local"}
    objects={}
    if furniture:
        objects["Table0"]={"id":"Table0","source_uuid":"uuid-Table0","category":"table",
            "position":[0,0,0],"dimensions":[1,1,1],"yaw_deg":0.0,
            "rotation_matrix":[[1,0,0],[0,1,0],[0,0,1]],"geometry_quality":"oriented_local"}
    base={"objects":objects,"walls":{"w":wall},"openings":openings,"floors":{}}
    base["baseline_fingerprint"]=_canonical_hash(base)
    return base


def _opening_candidate(base, *, changes=None, reverse=False):
    changes=changes or {}
    openings={oid:{**opening,**changes.get(oid,{})} for oid,opening in base["openings"].items()}
    if reverse:
        openings=dict(reversed(list(openings.items())))
    return {"objects":dict(base["objects"]),"walls":dict(base["walls"]),"openings":openings,"floors":{}}


def test_opening_only_unauthorized_sill_change_is_a_structured_strict_failure():
    base=_opening_fixture(("Door0",))
    candidate=_opening_candidate(base,changes={"Door0":{"sill":.2,"position":[1,0,1.2]}})
    result=compare(base,candidate,Policy.strict())
    assert not result["passed"]
    assert any(v["code"]=="opening_sill_change" and v["entity_id"]=="Door0" for v in result["blocking_violations"])


def test_opening_sill_approval_is_field_scoped_and_reported():
    base=_opening_fixture(("Door0",))
    old=base["openings"]["Door0"]
    new={**old,"sill":.2,"position":[1,0,1.2]}
    approval=_approval(base,old,new,fields=("sill","position"))
    result=compare(base,_opening_candidate(base,changes={"Door0":{"sill":.2,"position":[1,0,1.2]}}),corrections=[approval])
    assert not any(v["code"]=="opening_sill_change" for v in result["blocking_violations"])
    assert {"entity_id":"Door0","correction_id":"approval-1","authorized_fields":["position","sill"],"reason":"verified resurvey"} in result["approved_corrections"]
    unrelated={**new,"width":1.2,"parent_wall":"other","wall_offset":1.3}
    bad_scope=_approval(base,old,unrelated,fields=("sill","position"))
    candidate=_opening_candidate(base,changes={"Door0":{"sill":.2,"position":[1,0,1.2],"width":1.2,"parent_wall":"other","wall_offset":1.3}})
    rejected=compare(base,candidate,corrections=[bad_scope])
    codes={v["code"] for v in rejected["blocking_violations"]}
    assert {"dimension_change","opening_parent_wall_changed","opening_wall_offset_changed"} <= codes


def test_opening_approvals_are_independent_of_other_openings_and_iteration_order():
    findings=[]
    pass_results=[]
    for order in (("Door0","Door1"),("Door1","Door0")):
        base=_opening_fixture(order)
        old=base["openings"]["Door0"]
        new={**old,"sill":.2,"position":[1,0,1.2]}
        approval=_approval(base,old,new,fields=("sill","position"))
        candidate=_opening_candidate(base,changes={
            "Door0":{"sill":.2,"position":[1,0,1.2]},
            "Door1":{"sill":.2,"position":[2,0,1.2]},
        })
        result=compare(base,candidate,corrections=[approval])
        findings.append({(v["code"],v["entity_id"]) for v in result["blocking_violations"]})
        pass_results.append(result["passed"])
        assert any(v["code"]=="opening_sill_change" and v["entity_id"]=="Door1" for v in result["blocking_violations"])
        assert not any(v["code"]=="opening_sill_change" and v["entity_id"]=="Door0" for v in result["blocking_violations"])
        assert result["approved_corrections"][0]["entity_id"]=="Door0"
    assert findings[0]==findings[1]
    assert pass_results==[False,False]


def test_preceding_furniture_approval_does_not_authorize_opening_sill():
    base=_opening_fixture(("Door0",),furniture=True)
    old_obj=base["objects"]["Table0"]
    new_obj={**old_obj,"position":[.2,0,0]}
    furniture_approval=_approval(base,old_obj,new_obj)
    candidate=_opening_candidate(base,changes={"Door0":{"sill":.2,"position":[1,0,1.2]}})
    candidate["objects"]["Table0"]=new_obj
    result=compare(base,candidate,corrections=[furniture_approval])
    assert any(v["code"]=="opening_sill_change" and v["entity_id"]=="Door0" for v in result["blocking_violations"])


def test_preceding_furniture_and_approved_opening_cannot_leak_sill_authority():
    base=_opening_fixture(("Door0","Door1"),furniture=True)
    old_obj=base["objects"]["Table0"]
    new_obj={**old_obj,"position":[.2,0,0]}
    furniture_approval=_approval(base,old_obj,new_obj)
    old_opening=base["openings"]["Door0"]
    new_opening={**old_opening,"sill":.2,"position":[1,0,1.2]}
    opening_approval=_approval(base,old_opening,new_opening,fields=("sill","position"),correction_id="approval-opening")
    candidate=_opening_candidate(base,changes={
        "Door0":{"sill":.2,"position":[1,0,1.2]},
        "Door1":{"sill":.2,"position":[2,0,1.2]},
    })
    candidate["objects"]["Table0"]=new_obj
    result=compare(base,candidate,corrections=[furniture_approval,opening_approval])
    sill_findings={v["entity_id"] for v in result["blocking_violations"] if v["code"]=="opening_sill_change"}
    assert sill_findings=={"Door1"}


def test_invalid_opening_approval_does_not_suppress_sill_violation():
    base=_opening_fixture(("Door0",))
    old=base["openings"]["Door0"]
    new={**old,"sill":.2,"position":[1,0,1.2]}
    invalid=_approval(base,old,new,fields=("sill","position"),baseline_fingerprint="stale")
    result=compare(base,_opening_candidate(base,changes={"Door0":{"sill":.2,"position":[1,0,1.2]}}),corrections=[invalid])
    codes={v["code"] for v in result["blocking_violations"]}
    assert {"invalid_correction_record","opening_sill_change"} <= codes


def test_opening_wall_offset_approval_is_resolved_for_the_matching_opening():
    base=_opening_fixture(("Door0","Door1"))
    old=base["openings"]["Door0"]
    new={**old,"wall_offset":1.2,"position":[1.2,0,1.0]}
    approval=_approval(base,old,new,fields=("wall_offset","position"),source_identity="uuid-Door0",correction_id="offset-approval")
    candidate=_opening_candidate(base,changes={
        "Door0":{"wall_offset":1.2,"position":[1.2,0,1.0]},
        "Door1":{"wall_offset":2.2,"position":[2.2,0,1.0]},
    })
    result=compare(base,candidate,corrections=[approval])
    offset_findings={v["entity_id"] for v in result["blocking_violations"] if v["code"]=="opening_wall_offset_changed"}
    assert offset_findings=={"Door1"}
    assert result["approved_corrections"][0]["entity_id"]=="Door0"


def test_cli_reports_opening_sill_failure_as_structured_json(tmp_path):
    from spatial_fidelity.cli import main

    base=_opening_fixture(("Door0",))
    baseline_path=tmp_path/"baseline.json"
    save_baseline(baseline_path,base)
    candidate_path=tmp_path/"candidate.json"
    candidate_path.write_text(json.dumps({"floor_z":0,"walls":{"w":{"start":[0,0,0],"end":[4,0,0],"height":2.5,"thickness":.1}},
        "openings":{"Door0":{"wall":"w","offset":1,"width":.9,"height":2,"sill":.2}},"objects":{}}),encoding="utf-8")
    report_path=tmp_path/"report.json"
    code=main(["--baseline",str(baseline_path),"--candidate-shell-json",str(candidate_path),"--json-out",str(report_path)])
    report=json.loads(report_path.read_text(encoding="utf-8"))
    assert code!=0
    assert report["passed"] is False
    assert any(v["code"]=="opening_sill_change" and v["entity_id"]=="Door0" for v in report["blocking_violations"])


def test_committed_kitchen_displacements_and_opening_dimensions_remain_blocking():
    measurements=json.loads((Path(__file__).resolve().parents[4]/"investigations/issue-30-spatial-fidelity/measurements.json").read_text(encoding="utf-8"))
    items={item["id"]:item for item in measurements["items"]}
    table=items["Table1"]
    table_base={"objects":{"Table1":{"id":"Table1","category":"table","position":[*table["source_xy_m"],-1.0395],
        "dimensions":[1.1897922,.88051164,.75805188],"yaw_deg":table["yaw_source_deg"],"rotation_matrix":[[1,0,0],[0,1,0],[0,0,1]]}},
        "walls":{},"openings":{},"floors":{}}
    table_candidate={"objects":{"Table1":{**table_base["objects"]["Table1"],"position":[*table["final_center_xy_m"],-1.1435],
        "dimensions":[.58,.48,.55]}},"walls":{},"openings":{},"floors":{}}
    table_codes={v["code"] for v in compare(table_base,table_candidate)["blocking_violations"]}
    assert {"horizontal_displacement","vertical_displacement","dimension_change"} <= table_codes
    storage=items["Storage0"]
    storage_base={"objects":{"Storage0":{"id":"Storage0","category":"storage","position":[*storage["source_xy_m"],-.9495],
        "dimensions":[1.3443462,.74853534,.9380443],"yaw_deg":storage["yaw_source_deg"],"rotation_matrix":[[1,0,0],[0,1,0],[0,0,1]]}},
        "walls":{},"openings":{},"floors":{}}
    storage_layout={"objects":{"Storage0":{**storage_base["objects"]["Storage0"],"position":[*storage["layout_xy_m"],-.9495],
        "dimensions":[1.2605,.5085,.938]}},"walls":{},"openings":{},"floors":{}}
    assert compare(storage_base,storage_layout,Policy.upstream())["passed"]
    storage_final={"objects":{"Storage0":{**storage_layout["objects"]["Storage0"],"position":[*storage["final_center_xy_m"],-.9495]}},
        "walls":{},"openings":{},"floors":{}}
    final_row=next(row for row in compare(storage_base,storage_final)["measurements"] if row["entity_id"]=="Storage0")
    assert final_row["horizontal_displacement_m"]==pytest.approx(storage["final_shift_m"])
    assert {"horizontal_displacement","dimension_change"} <= {v["code"] for v in compare(storage_base,storage_final)["blocking_violations"]}
    attached_obj={**storage_base["objects"]["Storage0"],"parent_wall":"Wall8","attachment":{"wall_id":"Wall8"}}
    storage_wall={"id":"Wall8","start":[storage["source_xy_m"][0]-4,storage["source_xy_m"][1]+.42426767,0],
        "end":[storage["source_xy_m"][0]+4,storage["source_xy_m"][1]+.42426767,0],"height":2.5,"thickness":.1}
    attached_base={"objects":{"Storage0":attached_obj},"walls":{"Wall8":storage_wall},"openings":{},"floors":{}}
    attached_candidate={"objects":{"Storage0":{**storage_final["objects"]["Storage0"],"parent_wall":"Wall8","attachment":{"wall_id":"Wall8"}}},
        "walls":{"Wall8":storage_wall},"openings":{},"floors":{}}
    assert any(v["code"]=="wall_attachment_lost" and v["entity_id"]=="Storage0" for v in compare(attached_base,attached_candidate)["blocking_violations"])
    for door_id,source_xy,final_xyz,source_dims in (
        ("Door0",items["Door0"]["source_xy_m"],[-2.5841,-.8664,-.3185],[.7351227,2.2353082]),
        ("Door1",items["Door1"]["source_xy_m"],[2.5472,-.6813,-.3185],[.92185014,2.2208018]),
    ):
        opening={"id":door_id,"category":"door","position":[*source_xy,-.30],"width":source_dims[0],"height":source_dims[1],
            "sill":0,"yaw_deg":0,"rotation_matrix":[[1,0,0],[0,1,0],[0,0,1]]}
        changed={**opening,"position":final_xyz,"width":.9,"height":2.0}
        result=compare({"objects":{},"walls":{},"openings":{door_id:opening},"floors":{}},
            {"objects":{},"walls":{},"openings":{door_id:changed},"floors":{}})
        assert {"horizontal_displacement","dimension_change"} <= {v["code"] for v in result["blocking_violations"]}


def test_fixture_outside_finite_wall_extent_is_reported():
    wall={"id":"w","start":[0,0],"end":[2,0],"thickness":.1,"height":2.5}
    obj={"id":"fixture","category":"storage","position":[1,0,0],"dimensions":[.5,.4,.7],
         "rotation_matrix":[[1,0,0],[0,1,0],[0,0,1]],"parent_wall":"w","geometry_quality":"oriented_local",
         "attachment":{"wall_id":"w"}}
    base={"objects":{"fixture":obj},"walls":{"w":wall},"openings":{},"floors":{}}
    moved={**obj,"position":[2.4,0,0]}
    result=compare(base,{"objects":{"fixture":moved},"walls":{"w":wall},"openings":{},"floors":{}})
    assert any(v["code"]=="wall_attachment_outside_extent" for v in result["blocking_violations"])


@pytest.mark.parametrize("bad", [
    {"position":[0,0],"dimensions":[1,1,1]},
    {"position":[0,float("nan"),0],"dimensions":[1,1,1]},
    {"position":[0,0,0],"dimensions":[1,float("inf"),1]},
    {"position":[0,0,0],"dimensions":[1,1,1],"rotation_matrix":[[1,0,0],[0,2,0],[0,0,1]]},
])
def test_malformed_canonical_geometry_fails_closed(bad):
    base={"objects":{"x":{"id":"x","category":"chair","geometry_quality":"oriented_local",**bad}},"walls":{},"openings":{},"floors":{}}
    result=compare(base,base)
    assert not result["passed"] and result["blocking_violations"]


def test_missing_required_floor_elevation_and_opening_parent_are_insufficient():
    base={"objects":{},"walls":{"w":{"id":"w","start":[0,0],"end":[4,0],"height":2.5,"thickness":.1}},
          "openings":{"d":{"id":"d","position":[1,0,1],"width":1,"height":2,"sill":0,"parent_wall":"w","wall_offset":1}},
          "floors":{},"floor_elevation":0,"floor_polygon":[[0,0],[4,0],[4,3],[0,3]]}
    candidate={k:v for k,v in base.items() if k!="floor_elevation"}
    candidate={**candidate,"openings":{"d":{k:v for k,v in base["openings"]["d"].items() if k not in {"width","parent_wall"}}}}
    result=compare(base,candidate)
    assert not result["passed"]
    assert any("floor_elevation" in x["limitation"] or "parent_wall" in x["limitation"] for x in result["insufficient_evidence"])


def test_duplicate_architectural_source_ids_are_reported():
    duplicate_wall={"identifier":"w","category":{"wall":{}},"dimensions":[4,2.4,.1],"transform":[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]}
    duplicate_floor={"identifier":"f","category":{"floor":{}},"dimensions":[4,.1,3],"transform":[1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1]}
    room=source(walls=[duplicate_wall,duplicate_wall],doors=[item("d"),item("d")])
    room["floors"]=[duplicate_floor,duplicate_floor]
    snap=from_roomplan(room,source_id="s")
    codes=[x["code"] for x in snap["diagnostics"]]
    assert codes.count("duplicate_identity")>=3


def test_malformed_transform_matrix_is_rejected():
    with pytest.raises(ValueError): normalize_transform([1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,2],axes="blender_z_up")


def test_cumulative_changes_are_always_compared_to_original_baseline():
    base=from_roomplan(source(objects=[item("storage",(0,0,0),(1,.8,.7),"storage")]),source_id="s")
    g=base["objects"]["storage"]
    seed={"objects":{"storage":{**g,"position":[.59,0,0]}},"walls":{},"openings":{},"floors":{}}
    final={"objects":{"storage":{**g,"position":[1.448,0,0]}},"walls":{},"openings":{},"floors":{}}
    assert compare(base,seed,Policy.upstream())["passed"]
    assert not compare(base,final,Policy.upstream())["passed"]


def test_investigation_measurements_reproduce_key_deltas():
    root=Path(__file__).parents[4]
    data_path=root/"investigations"/"issue-30-spatial-fidelity"/"measurements.json"
    if not data_path.exists(): pytest.skip("sibling read-only investigation is not present")
    data=json.loads(data_path.read_text(encoding="utf-8")); by={x["id"]:x for x in data["items"]}
    assert by["Table1"]["final_shift_m"]==pytest.approx(3.24754,abs=1e-4)
    assert by["Storage0"]["layout_shift_m"]==pytest.approx(.5899707,abs=1e-6)
    assert by["Storage0"]["final_shift_m"]==pytest.approx(1.4482063,abs=1e-6)
    assert by["Door0"]["seed_shift_m"]==pytest.approx(.3545798,abs=1e-6)
    assert by["Door1"]["final_shift_m"]==pytest.approx(1.9940158,abs=1e-6)
    # Feed the observed measurements through the public comparison API, not only scalar math.
    table=by["Table1"]
    tb={"objects":{"Table1":{"id":"Table1","category":"table","position":[*table["source_xy_m"],-1.0395],"dimensions":[1.1897922,.88051164,.75805188],"geometry_quality":"oriented_local"}},"walls":{},"openings":{},"floors":{}}
    tc={"objects":{"Table1":{"id":"Table1","category":"table","position":[table["source_xy_m"][0]-2.9724,table["source_xy_m"][1]-1.3078,-1.1435],"dimensions":[.58,.48,.55],"geometry_quality":"oriented_local"}},"walls":{},"openings":{},"floors":{}}
    tr=compare(tb,tc,Policy.strict())
    assert next(x for x in tr["measurements"] if x["entity_id"]=="Table1")["horizontal_displacement_m"]==pytest.approx(3.248,abs=.001)
    storage=by["Storage0"]
    sb={"objects":{"Storage0":{"id":"Storage0","category":"storage","position":[*storage["source_xy_m"],-.9495],"dimensions":storage["source_dims"],"geometry_quality":"oriented_local"}},"walls":{},"openings":{},"floors":{}}
    sc={"objects":{"Storage0":{"id":"Storage0","category":"storage","position":[*storage["final_center_xy_m"],-.9495],"dimensions":storage["layout_dims"],"geometry_quality":"oriented_local"}},"walls":{},"openings":{},"floors":{}}
    sr=compare(sb,sc,Policy.strict())
    assert next(x for x in sr["measurements"] if x["entity_id"]=="Storage0")["horizontal_displacement_m"]==pytest.approx(1.4482063,abs=1e-6)
    for door_id in ("Door0","Door1"):
        d=by[door_id]
        db={"objects":{},"walls":{},"openings":{door_id:{"id":door_id,"category":"door","position":[*d["source_xy_m"],0],"width":d["source_dims_m"][0],"height":d["source_dims_m"][1],"sill":0}},"floors":{}}
        dc={"objects":{},"walls":{},"openings":{door_id:{"id":door_id,"category":"door","position":[*d["final_xy_m"],0],"width":1.0,"height":1.0,"sill":0}},"floors":{}}
        dr=compare(db,dc,Policy.strict())
        assert not dr["passed"]
        assert next(x for x in dr["measurements"] if x["entity_id"]==door_id)["horizontal_displacement_m"]==pytest.approx(d["final_shift_m"],abs=1e-6)
