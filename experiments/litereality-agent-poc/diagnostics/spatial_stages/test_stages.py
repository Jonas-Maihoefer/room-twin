import json
from argparse import Namespace
from copy import deepcopy

import pytest
from spatial_fidelity.core import _canonical_hash, from_shell
from diagnostics.spatial_stages.stages import load_stage, record, report


def scene():
    return from_shell({'floor_z': 0, 'ceiling_z': 2.5, 'floor': {'verts': [[0,0,0],[4,0,0],[4,3,0],[0,3,0]]}, 'walls': {}, 'openings': {}, 'objects': {'Table1': {'category': 'table', 'center': [1,1,0.5], 'size': [1,1,1], 'yaw': 0}}})


def test_chain_and_immutable_observations(tmp_path):
    geom = scene()
    reference = {'schema': 'room-twin-spatial-baseline/v1', 'reference_type': 'validated-reconciled-layout', 'geometry': geom}
    reference['baseline_fingerprint'] = _canonical_hash(reference)
    ref = tmp_path / 'reference.json'; ref.write_text(json.dumps(reference))
    source = tmp_path / 'scene.json'; source.write_text(json.dumps(geom))
    first = tmp_path / 'first.json'; second = tmp_path / 'second.json'
    args = Namespace(reference=str(ref), input=str(source), format='canonical', stage='accepted', output=str(first), previous=None, candidate_id='a', manifest=None, entity_map=None)
    a = record(args)
    assert a['against_state_b']['passed']
    changed = deepcopy(geom); changed['objects']['Table1']['position'][0] += .02
    source.write_text(json.dumps(changed))
    args.output = str(second); args.previous = str(first); args.stage = 'refined'; args.candidate_id = 'b'
    b = record(args)
    assert any(x['code'] == 'horizontal_displacement' for x in b['blocker_changes']['new'])
    assert b['against_previous']['measurements'][0]['horizontal_displacement_m'] == pytest.approx(.02)
    assert b['previous_snapshot_sha256'] == a['snapshot_sha256']
    with pytest.raises(FileExistsError): record(args)
    out = tmp_path / 'report.html'; report([first, second], out)
    assert 'Spatial stage observations' in out.read_text(encoding='utf-8')
    contents = json.loads(first.read_text()); contents['stage'] = 'tampered'; first.write_text(json.dumps(contents))
    with pytest.raises(ValueError): load_stage(first)
