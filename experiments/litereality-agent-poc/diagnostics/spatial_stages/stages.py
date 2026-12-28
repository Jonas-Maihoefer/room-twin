"""Read-only stage observations using the production spatial fidelity validator."""
import argparse
import datetime
import hashlib
import html
import json
from pathlib import Path

from spatial_fidelity.core import Policy, compare, from_room_layout, from_shell, load_baseline, _canonical_hash
from spatial_fidelity.cli import _shell_from_recipe


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_stage(path):
    stage = read(path)
    digest = stage.pop('snapshot_sha256', None)
    if stage.get('schema') != 'room-twin-spatial-stage/v1' or digest != _canonical_hash(stage):
        raise ValueError('invalid or modified stage snapshot')
    stage['snapshot_sha256'] = digest
    return stage


def candidate(path, kind, manifest=None, entity_map=None):
    if kind == 'canonical':
        return read(path)
    if kind == 'shell':
        return from_shell(read(path))
    if kind == 'recipe':
        return from_shell(_shell_from_recipe(path))
    if kind == 'layout':
        return from_room_layout(read(path), manifest=read(manifest) if manifest else None,
                                entity_map=read(entity_map) if entity_map else {})
    raise ValueError('unsupported input format')


def keys(result):
    return {(x.get('entity_id'), x['code']) for x in result['blocking_violations']}


def record(args):
    reference = load_baseline(args.reference)
    if reference.get('reference_type') != 'validated-reconciled-layout':
        raise ValueError('reference must be a validated reconciled State B')
    geometry = candidate(args.input, args.format, args.manifest, args.entity_map)
    current = compare(reference, geometry, Policy.strict(), checkpoint=args.stage)
    previous = load_stage(args.previous) if args.previous else None
    if previous and previous['reference_fingerprint'] != reference['baseline_fingerprint']:
        raise ValueError('previous stage uses a different reference')
    prior = previous['against_state_b'] if previous else None
    step = compare(previous['geometry'], geometry, Policy.strict(), checkpoint=args.stage) if previous else None
    now, before = keys(current), keys(prior) if prior else set()
    def entries(items):
        return [{'entity_id': entity, 'code': code} for entity, code in sorted(items, key=lambda x: (str(x[0]), x[1]))]
    sources = {'input': {'path': str(Path(args.input).resolve()), 'sha256': sha(args.input)},
               'reference': {'path': str(Path(args.reference).resolve()), 'sha256': sha(args.reference)}}
    for name in ('manifest', 'entity_map'):
        p = getattr(args, name)
        if p:
            sources[name] = {'path': str(Path(p).resolve()), 'sha256': sha(p)}
    body = {'schema': 'room-twin-spatial-stage/v1', 'stage': args.stage,
            'observed_at_utc': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'candidate_id': args.candidate_id, 'previous_candidate_id': previous.get('candidate_id') if previous else None,
            'reference_fingerprint': reference['baseline_fingerprint'], 'sources': sources,
            'previous_snapshot_sha256': previous['snapshot_sha256'] if previous else None,
            'geometry': geometry, 'reference_geometry': reference['geometry'], 'against_state_b': current, 'against_previous': step,
            'blocker_changes': {'new': entries(now - before) if prior else None,
                                'existing': entries(now & before) if prior else None,
                                'resolved': entries(before - now) if prior else None},
            'notice': 'Observational only; this record does not authorize acceptance or publication.'}
    body['snapshot_sha256'] = _canonical_hash(body)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('x', encoding='utf-8', newline='\n') as f:
        json.dump(body, f, indent=2, sort_keys=True, allow_nan=False)
        f.write('\n')
    return body


def report(paths, output):
    stages = [load_stage(path) for path in paths]
    if not stages:
        raise ValueError('provide at least one stage')
    data = json.dumps(stages, ensure_ascii=True, allow_nan=False).replace('<', '\\u003c')
    page = '''<!doctype html><meta charset="utf-8"><title>Spatial stage observations</title>
<style>body{font:15px system-ui;margin:2em;color:#202936}select,input{font:inherit;padding:.4em}svg{background:#f6f8fa;border:1px solid #bbb;width:min(100%,800px);height:480px}table{border-collapse:collapse;width:100%}td,th{border-bottom:1px solid #ccc;padding:.4em;text-align:left}th{cursor:pointer}.bad{color:#a20}code{overflow-wrap:anywhere}</style>
<h1>Spatial stage observations</h1><p>Observational evidence only; not an acceptance or publication decision. Coordinates: Blender XY, metres. Footprints are axis-aligned approximations when dimensions are available; orientations may differ.</p>
<label>Stage <select id="stage"></select></label> <label>Filter <input id="filter"></label><p id="summary"></p>
<p>Legend: <span style="color:#1768ac">blue: State B</span>; <span style="color:#c74230">red: current</span>; lines: center displacement. Walls are shown as segments. No magnification.</p><svg id="plot" viewBox="0 0 800 480" aria-label="Top down spatial comparison"></svg><p id="coverage"></p>
<table><thead><tr><th>Entity</th><th>Kind</th><th>Horizontal mm</th><th>Vertical mm</th><th>Rotation °</th><th>Details / blockers</th></tr></thead><tbody id="rows"></tbody></table>
<script>const stages=DATA;const sel=document.querySelector('#stage'),filter=document.querySelector('#filter');stages.forEach((s,i)=>sel.add(new Option(s.stage,i)));let order=0;
function esc(s){return String(s??'unavailable').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function render(){let s=stages[+sel.value],r=s.against_state_b,g=s.geometry,b=r.blocking_violations,base=r._reference_geometry||s.reference_geometry;document.querySelector('#summary').textContent=`${s.stage} | candidate: ${s.candidate_id||'unavailable'} | previous: ${s.previous_candidate_id||'unavailable'} | objects: ${Object.keys(g.objects||{}).length}, walls: ${Object.keys(g.walls||{}).length}, openings: ${Object.keys(g.openings||{}).length} | blockers: ${b.length}`;document.querySelector('#coverage').textContent='Coverage: '+r.verification_coverage+'; evidence gaps and ambiguous correspondence are listed in the JSON. Previous-stage comparison: '+(s.against_previous?'available':'unavailable');
let rows=r.measurements.map(x=>{let v=b.filter(y=>y.entity_id===x.entity_id).map(y=>y.code+': '+y.detail).join('; ');return [x.entity_id,x.kind, x.horizontal_displacement_m==null?null:(x.horizontal_displacement_m*1000).toFixed(2),x.vertical_displacement_m==null?null:(x.vertical_displacement_m*1000).toFixed(2),x.rotation_difference_deg,v||JSON.stringify(x)]});for(let v of b)if(!rows.some(x=>x[0]===v.entity_id))rows.push([v.entity_id,'unavailable',null,null,null,v.code+': '+v.detail]); rows.sort((a,b)=>String(a[order]??'').localeCompare(String(b[order]??''),undefined,{numeric:true}));document.querySelector('#rows').innerHTML=rows.filter(x=>JSON.stringify(x).toLowerCase().includes(filter.value.toLowerCase())).map(x=>'<tr>'+x.map((v,i)=>'<td'+(i===5&&v.includes(':')?' class="bad"':'')+'>'+esc(v)+'</td>').join('')+'</tr>').join('');
let all=[];for(let h of [base,g])if(h){for(let o of Object.values(h.objects||{}))if(o.position)all.push(o.position);for(let w of Object.values(h.walls||{}))for(let p of [w.start,w.end])if(p)all.push(p)}let svg=document.querySelector('#plot');svg.innerHTML='';if(!all.length){svg.innerHTML='<text x="20" y="30">Geometry unavailable</text>';return}let xs=all.map(p=>p[0]),ys=all.map(p=>p[1]),minx=Math.min(...xs)-1,miny=Math.min(...ys)-1,scale=Math.min(740/(Math.max(...xs)-minx+1),420/(Math.max(...ys)-miny+1));function pt(p){return [30+(p[0]-minx)*scale,450-(p[1]-miny)*scale]}function line(a,b,color){let x=pt(a),y=pt(b);svg.insertAdjacentHTML('beforeend',`<line x1="${x[0]}" y1="${x[1]}" x2="${y[0]}" y2="${y[1]}" stroke="${color}"/>`)}for(let [h,c] of [[base,'#1768ac'],[g,'#c74230']])if(h){for(let w of Object.values(h.walls||{}))if(w.start&&w.end)line(w.start,w.end,c);for(let o of Object.values(h.objects||{}))if(o.position){let p=pt(o.position),d=o.dimensions||[.1,.1];svg.insertAdjacentHTML('beforeend',`<rect x="${p[0]-d[0]*scale/2}" y="${p[1]-d[1]*scale/2}" width="${d[0]*scale}" height="${d[1]*scale}" fill="none" stroke="${c}"/>`)}}if(base)for(let [id,o] of Object.entries(g.objects||{}))if(o.position&&base.objects?.[id]?.position)line(base.objects[id].position,o.position,'#333');svg.insertAdjacentHTML('beforeend','<text x="30" y="470">X → (m)</text><text x="5" y="20">Y ↑</text>')}
sel.onchange=filter.oninput=render;document.querySelectorAll('th').forEach((x,i)=>x.onclick=()=>{order=i;render()});render();</script>'''.replace('DATA', data)
    Path(output).write_text(page, encoding='utf-8')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest='command', required=True)
    r = sub.add_parser('record')
    for name in ('reference', 'input', 'stage', 'output'):
        r.add_argument('--'+name, required=True)
    r.add_argument('--format', required=True, choices=['canonical', 'shell', 'recipe', 'layout'])
    for name in ('previous', 'candidate-id', 'manifest', 'entity-map'):
        r.add_argument('--'+name)
    h = sub.add_parser('report'); h.add_argument('--stage', action='append', required=True); h.add_argument('--output', required=True)
    args = p.parse_args()
    if args.command == 'record':
        body = record(args)
        print(json.dumps({'snapshot_sha256': body['snapshot_sha256'], 'blockers': len(body['against_state_b']['blocking_violations']), 'coverage': body['against_state_b']['verification_coverage']}))
    else:
        report(args.stage, args.output)


if __name__ == '__main__':
    main()

