"""Create a synthetic demonstration. Never use as an accepted reference."""
import json
from argparse import Namespace
from copy import deepcopy
from pathlib import Path
from spatial_fidelity.core import _canonical_hash, from_shell
from diagnostics.spatial_stages.stages import record, report

out = Path(__file__).parent / 'demo'
out.mkdir(exist_ok=True)
shell = {'floor_z': 0, 'ceiling_z': 2.5, 'floor': {'verts': [[0,0,0],[4,0,0],[4,3,0],[0,3,0]]}, 'walls': {}, 'openings': {}, 'objects': {'Table1': {'category':'table','center':[1,1,.5],'size':[1,.8,1],'yaw':0}, 'Chair1': {'category':'chair','center':[2,1,.5],'size':[.5,.5,1],'yaw':0}}}
geometry = from_shell(shell)
reference = {'schema':'room-twin-spatial-baseline/v1','reference_type':'validated-reconciled-layout','geometry':geometry}
reference['baseline_fingerprint'] = _canonical_hash(reference)
(out/'reference.json').write_text(json.dumps(reference), encoding='utf-8')
for name, geom, previous in [('accepted', geometry, None), ('moved', deepcopy(geometry), 'accepted')]:
    if previous:
        geom['objects']['Table1']['position'][0] += .15
    source = out/(name+'-input.json'); source.write_text(json.dumps(geom), encoding='utf-8')
    target = out/(name+'.json')
    if target.exists(): target.unlink()
    record(Namespace(reference=str(out/'reference.json'), input=str(source), format='canonical', stage=name, output=str(target), previous=str(out/(previous+'.json')) if previous else None, candidate_id=name, manifest=None, entity_map=None))
report([out/'accepted.json',out/'moved.json'],out/'report.html')
print(out/'report.html')
