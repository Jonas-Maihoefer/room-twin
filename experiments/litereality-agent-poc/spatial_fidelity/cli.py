"""Offline CLI. Room.py is parsed with ast.literal_eval; it is never executed."""
from __future__ import annotations
import argparse, ast, hashlib, json, sys
from pathlib import Path
from .core import Policy, compare, from_room_layout, from_roomplan, from_shell, load_baseline, save_baseline


def _read(path): return json.loads(Path(path).read_text(encoding="utf-8"))
def _sha(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def _shell_from_recipe(path):
    tree=ast.parse(Path(path).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node,(ast.Assign,ast.AnnAssign)):
            targets=node.targets if isinstance(node,ast.Assign) else [node.target]
            if any(isinstance(x,ast.Name) and x.id=="SHELL" for x in targets):
                try: value=ast.literal_eval(node.value)
                except (ValueError,TypeError) as e: raise ValueError("SHELL must be a static Python literal") from e
                if not isinstance(value,dict): raise ValueError("SHELL literal must be a dictionary")
                return value
    raise ValueError("no top-level SHELL literal found")

def _markdown(r):
    lines=[f"# Spatial fidelity: {'PASS' if r['passed'] else 'FAIL / INCOMPLETE'}", "",f"- Policy: `{r['policy']['name']}`",f"- Scope: {r.get('comparison_scope','')}",f"- Verification coverage: **{r.get('verification_coverage','unknown')}**",f"- Thresholds: `{json.dumps(r['policy']['thresholds'],sort_keys=True)}`",f"- Checkpoint: `{r['checkpoint']}`",f"- Baseline SHA-256: `{r['baseline_fingerprint']}`",f"- Candidate SHA-256: `{r['candidate_fingerprint']}`",f"- Checked: {r['checked_counts']}","", "## Measurements", "", "| Entity | Type | Horizontal (m) | Vertical (m) | Total (m) | Rotation (°) |", "|---|---|---:|---:|---:|---:|"]
    for x in r["measurements"]:
        if "horizontal_displacement_m" in x:
            lines.append(f"| {x['entity_id']} | {x.get('kind','')} | {x['horizontal_displacement_m']:.4f} | {x['vertical_displacement_m']:.4f} | {x['total_displacement_m']:.4f} | {x.get('rotation_difference_deg') if x.get('rotation_difference_deg') is not None else 'unavailable'} |")
        elif "endpoint_displacement_m" in x:
            lines.append(f"| {x['entity_id']} | wall | endpoints {x['endpoint_displacement_m']:.4f} | — | — | {x['orientation_change_deg']:.3f} |")
    if not any("horizontal_displacement_m" in x or "endpoint_displacement_m" in x for x in r["measurements"]): lines.append("| — | — | — | — | — | — |")
    lines += ["", "## Blocking violations", ""]
    lines += [f"- **{x['code']}** `{x.get('entity_id')}`: {x['detail']}" for x in r["blocking_violations"]] or ["- None"]
    lines += ["", "## Warnings", ""]
    lines += [f"- **{x['code']}** `{x.get('entity_id')}`: {x['detail']}" for x in r["warnings"]] or ["- None"]
    lines += ["", "## Informational findings", ""]
    lines += [f"- **{x['code']}** `{x.get('entity_id')}`: {x['detail']}" for x in r["informational_findings"]] or ["- None"]
    lines += ["", "## Evidence coverage gaps", ""]
    evidence_gaps=r.get("evidence_gaps",{})
    for side in ("baseline","candidate"):
        for x in evidence_gaps.get(side,[]): lines.append(f"- {side}: `{x.get('entity_id',x.get('entity'))}`: {x['limitation']}")
    if not any(evidence_gaps.get(side) for side in ("baseline","candidate")): lines.append("- None")
    lines += ["", "## Unresolved evidence", ""]
    lines += [f"- `{x['entity_id']}`: {x['limitation']}" for x in r["unresolved_mappings"]] or ["- None"]
    return "\n".join(lines)+"\n"

def main(argv=None):
    p=argparse.ArgumentParser(description="Compare immutable RoomPlan geometry with a pipeline checkpoint")
    p.add_argument("--baseline", help="existing spatial-baseline.json")
    p.add_argument("--roomplan", help="original room.json; used to create baseline if --baseline is absent")
    p.add_argument("--metadata"); p.add_argument("--identity-map", help="JSON mapping RoomPlan UUID -> pipeline instance ID")
    p.add_argument("--attachments", help="JSON mapping stable instance ID -> explicit wall attachment metadata")
    p.add_argument("--source-evidence",action="append",default=[],help="additional source files to fingerprint (repeatable)")
    p.add_argument("--source-id"); p.add_argument("--create-baseline", help="write immutable baseline here; refuses replacement")
    g=p.add_mutually_exclusive_group(required=True); g.add_argument("--candidate-layout"); g.add_argument("--candidate-recipe"); g.add_argument("--candidate-shell-json")
    p.add_argument("--entity-map", help="JSON mapping candidate IDs to baseline IDs")
    p.add_argument("--manifest",help="optional asset manifest used to cross-check asset-to-instance mapping")
    p.add_argument("--corrections", help="explicit approved correction records JSON")
    p.add_argument("--policy",choices=("strict","upstream-layout","diagnostic"),default="strict")
    p.add_argument("--horizontal-m",type=float,default=.005); p.add_argument("--vertical-m",type=float,default=.005)
    p.add_argument("--dimension-relative",type=float,default=.005); p.add_argument("--rotation-deg",type=float,default=.25)
    p.add_argument("--checkpoint",default="candidate"); p.add_argument("--json-out"); p.add_argument("--report-out")
    a=p.parse_args(argv)
    try:
        if a.baseline:
            baseline=load_baseline(a.baseline)
        else:
            if not a.roomplan or not a.create_baseline: p.error("provide --baseline, or both --roomplan and --create-baseline")
            source=Path(a.roomplan); room=_read(source); meta=_read(a.metadata) if a.metadata else {}
            mapping=_read(a.identity_map) if a.identity_map else {}
            attachments=_read(a.attachments) if a.attachments else {}
            hashes={"room.json":_sha(source),**({"metadata.json":_sha(a.metadata)} if a.metadata else {})}
            hashes.update({Path(x).name:_sha(x) for x in a.source_evidence})
            snap=from_roomplan(room,source_id=a.source_id or meta.get("scanID",source.stem),metadata=meta,identity_map=mapping,source_fingerprints=hashes,attachments=attachments)
            save_baseline(a.create_baseline,snap,provenance={"method":"RoomPlan JSON + explicit UUID mapping","source_files":[str(source)]})
            baseline=load_baseline(a.create_baseline)
        if a.candidate_layout:
            data=_read(a.candidate_layout); emap=_read(a.entity_map) if a.entity_map else {}; manifest=_read(a.manifest) if a.manifest else None; candidate=from_room_layout(data,entity_map=emap,manifest=manifest)
            candidate["source_fingerprints"]={"candidate":_sha(a.candidate_layout)}
        elif a.candidate_recipe:
            recipe=Path(a.candidate_recipe); candidate=from_shell(_shell_from_recipe(recipe)); candidate["source_fingerprints"]={"recipe":_sha(recipe)}
        else:
            path=Path(a.candidate_shell_json); candidate=from_shell(_read(path)); candidate["source_fingerprints"]={"shell":_sha(path)}
        if a.policy=="upstream-layout": policy=Policy.upstream()
        elif a.policy=="diagnostic": policy=Policy.diagnostic(horizontal_m=a.horizontal_m,vertical_m=a.vertical_m,dimension_relative=a.dimension_relative,rotation_deg=a.rotation_deg)
        else: policy=Policy.strict(horizontal_m=a.horizontal_m,vertical_m=a.vertical_m,dimension_relative=a.dimension_relative,rotation_deg=a.rotation_deg)
        corrections=_read(a.corrections) if a.corrections else []
        result=compare(baseline,candidate,policy,checkpoint=a.checkpoint,corrections=corrections)
        text=json.dumps(result,indent=2,sort_keys=True,allow_nan=False)
        if a.json_out: Path(a.json_out).write_text(text+"\n",encoding="utf-8")
        else: print(text)
        if a.report_out: Path(a.report_out).write_text(_markdown(result),encoding="utf-8")
        return 0 if result["passed"] else 2
    except Exception as e:
        print(f"spatial-fidelity: {type(e).__name__}: {e}",file=sys.stderr); return 2

if __name__=="__main__": raise SystemExit(main())
