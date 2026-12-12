import json
import math
from pathlib import Path

import pytest

from spatial_fidelity.core import BaselineError, Policy, compare, from_room_layout, from_roomplan, from_shell, load_baseline, normalize_transform, save_baseline


def item(uid="u1", pos=(1, 2, 3), dims=(2, 1, 0), category="door", parent=None):
    # ARKit column-major identity transform with the given translation.
    return {"identifier":uid,"category":{category:{}},"dimensions":list(dims),"transform":[1,0,0,0, 0,1,0,0, 0,0,1,0, *pos,1],"parentIdentifier":parent}


def source(objects=None, walls=None, doors=None):
    return {"objects":objects or [],"walls":walls or [],"doors":doors or [],"windows":[],"openings":[],"floors":[]}


def test_arkit_mapping_dimensions_and_yaw_equivalence():
    room=source(objects=[item("table",(1,2,3),(1,2,3),"table")])
    base=from_roomplan(room,source_id="s")
    obj=base["objects"]["table"]
    assert obj["position"]==[1,-3,2]
    assert obj["dimensions"]==[1,3,2]
    candidate={"objects":{"table":{**obj,"yaw_deg":-180,"rotation_matrix":[[-1,0,0],[0,-1,0],[0,0,1]]}},"walls":{},"openings":{},"floors":{}}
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
    original={"floor_z":0,"walls":{},"openings":{},"objects":{"x":{"category":"chair","center":[0,0,0],"size":[1,.5,.75],"yaw":359.9}}}
    candidate=from_shell({"floor_z":.0002,"walls":{},"openings":{},"objects":{"x":{"category":"chair","center":[.0004,-.0002,.0003],"size":[1.0003,.5002,.7499],"yaw":-.1}}})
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


def test_missing_identity_invalid_numbers_and_duplicate_ids():
    base=from_roomplan(source(objects=[item("x"),item("y")]),source_id="s")
    cand={"objects":{"x":{**base["objects"]["x"],"position":[float("nan"),0,0]}},"walls":{},"openings":{},"floors":{}}
    r=compare(base,cand)
    assert {v["code"] for v in r["blocking_violations"]}>={"missing_identity","missing_or_invalid_position"}
    invalid=from_roomplan(source(objects=[{"identifier":"bad","dimensions":[1,1,1],"transform":[0]}]),source_id="s")
    assert any(v["code"]=="invalid_baseline_invalid_geometry" for v in compare(invalid,{"objects":{},"walls":{},"openings":{},"floors":{}})["blocking_violations"])
    layout={"objects":[{"id":"a","center":[0,0,0],"size":[1,1,1]},{"id":"a","center":[0,0,0],"size":[1,1,1]}]}
    assert from_room_layout(layout)["diagnostics"][0]["code"]=="missing_or_duplicate_candidate_identity"


def test_merge_additional_entity_and_compiled_aabb_limitations():
    base=from_roomplan(source(objects=[item("chair1",category="chair"),item("chair2",category="chair")]),source_id="s")
    cand={"objects":{"cluster":{"id":"cluster","merged_members":{"chair1":{},"chair2":{}},"position":[0,-0,0],"world_aabb_size":[2,1,1],"geometry_quality":"world_aabb"},"photo":{"id":"photo","position":[0,0,0],"world_aabb_size":[1,1,1],"geometry_quality":"world_aabb"}},"walls":{},"openings":{},"floors":{}}
    r=compare(base,cand)
    assert any(x["entity_id"]=="chair1" for x in r["unresolved_mappings"])
    assert any(x["code"]=="additional_candidate_entity" and x["entity_id"]=="photo" for x in r["warnings"])


def test_compiled_mesh_can_disagree_with_unchanged_recipe():
    base=from_roomplan(source(objects=[item("table",(0,0,0),(1,.8,.75),"table")]),source_id="s")
    recipe=from_shell({"walls":{},"openings":{},"objects":{"table":{"category":"table","center":[0,0,0],"size":[1,.75,.8],"yaw":0}}})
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
    base=from_roomplan(source(objects=[item("x")]),source_id="s"); fp="f"*64; base["baseline_fingerprint"]=fp
    old=base["objects"]["x"]; new={**old,"position":[.1,-0,0]}; candidate={"objects":{"x":new},"walls":{},"openings":{},"floors":{}}
    correction={"correction_id":"c1","source_identity":"x","approved":True,"previous_geometry":old,"proposed_geometry":{"position":new["position"]},"reason":"measured again","evidence_ref":"scan://rescan","approval_provenance":{"approver_id":"human-17","approval_id":"ticket-88","approved_at":"2026-12-12T10:00:00Z"},"baseline_fingerprint":fp,"policy":"strict"}
    accepted=compare(base,candidate,corrections=[correction])
    assert accepted["passed"] and accepted["approved_corrections"][0]["correction_id"]=="c1"
    rejected={**correction,"approval_provenance":{"agent_explanation":"looks safe"}}
    assert not compare(base,candidate,corrections=[rejected])["passed"]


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
