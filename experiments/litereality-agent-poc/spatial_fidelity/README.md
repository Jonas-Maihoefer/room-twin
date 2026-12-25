# Spatial fidelity validator and pipeline gate

This package is a deterministic, provider-independent numerical check. The repeatable upstream installer wires it into the pinned LiteReality-Agent runner at ingest, reconstruction, seed, authoring, and publish boundaries. Accepted stage results require a current spatial attestation; a missing or stale report makes the checkpoint non-reusable. The gate never edits supplied geometry and never runs a model.

The supported custom-scan entry point is `run_pipeline.ps1`. It sets `LR_SPATIAL_FIDELITY_ROOT` and `LR_SPATIAL_SOURCE_DIR`; the pinned runner fails closed when these are absent. The normal invocation stops at seed. Authoring/publish require a separate `-ContinueAfterSeedApproval` invocation after manual seed review.

For a RoomPlan scan, State A is the immutable create-once baseline at `<scene>/.litereality/spatial_baseline.json`. State B, the accepted reconciled layout, is a separate immutable `<scene>/.litereality/reconciled_layout.json`. Stage evidence is stored under `<scene>/.litereality/spatial_fidelity/`. Reports bind both reference fingerprints, the exact layout/compiled input and output hashes, validator version, effective policies and pinned upstream revision. State A uses the original RoomPlan source, all RGB-D frame artifacts, and explicit UUID/attachment mappings. State B is created only after the actual upstream layout checkpoint and geometric validation pass, and the candidate passes the upstream cumulative correction policy plus Room-Twin architectural checks. A recipe, authored room or downstream output can never establish or replace State B. Rejected seed/author recipes are archived and the previous recipe is restored.

## Geometry states and effective policies

The upstream layout solver keeps its pinned correction limits: horizontal displacement up to `0.60 m`, vertical displacement up to `0.08 m`, per-axis dimension changes up to `15%` for tables, desks, chairs, sofas and beds or `35%` for other categories, and no separate rotation bound in upstream `fidelity_errors()`. These are maximum corrections, and the upstream collision/layout validator must also pass. Room-Twin retains its additional architectural integrity checks during layout acceptance.

After acceptance, State B records its source baseline fingerprint, exact accepted geometry fingerprint, input/output layout artifact fingerprints, effective layout policy, geometric validation result and per-entity corrections from State A. Each correction includes the original and accepted positions, dimensions and orientations, measured deltas, source identity and available solver evidence. These records are automatic layout provenance, not human approvals. The source baseline remains unchanged.

Reconstruction, seed assembly, authoring, refinement and publish compare against the same immutable State B with the strict Room-Twin policy: `5 mm` horizontal and vertical displacement, `0.5%` dimension changes, `0.25°` rotation, and `5 mm` wall endpoint tolerance. Each stage also reports cumulative State A-to-actual deviations under the upstream source policy; exceeding that source envelope blocks the stage. Comparisons always use State B, not the previous stage, so small movements cannot accumulate across seed, authoring and refinement. Compiled Blender checks measure evaluated geometry independently and use the same State B reference.

The State B fingerprint is bound to the accepted geometry and its geometry-bearing layout artifacts. A resume may reserialize the diagnostic `layout_report.json`; it reuses the existing State B only when the source, canonical accepted geometry, policy and all geometry-bearing artifact hashes still match, and the current upstream validation passes. The original report hash remains in immutable provenance. Changed or missing source/layout evidence, malformed provenance, or a stale State B makes downstream validation fail closed. State B is never regenerated from downstream geometry. A newly validated upstream rerun must use a versioned migration that invalidates dependent attestations first.

## Public interface

```python
from spatial_fidelity import Policy, compare, from_roomplan, load_baseline, save_baseline

source = from_roomplan(room_json, source_id="scan-123", metadata=scan_metadata,
                       identity_map={"ROOMPLAN-UUID": "Table1"},
                       source_fingerprints={"room.json": "sha256:..."})
fingerprint = save_baseline("spatial-baseline.json", source,
                            provenance={"extractor": "RoomPlan JSON v1", "operator": "ingest"})
baseline = load_baseline("spatial-baseline.json")
result = compare(baseline, candidate_snapshot, Policy.strict(), checkpoint="author")
```

`from_roomplan` maps column-major ARKit Y-up transforms to Blender Z-up `(x, -z, y)`, including orientation basis, and converts RoomPlan `[width, height, depth]` to local Blender `[width, depth, height]`. `normalize_transform` also accepts row-major matrices, optional parent transforms (composed before coordinate conversion), and explicit ARKit/Blender axes. It returns world position, orientation and scale; callers must account for local mesh bounds when an object's origin differs from its geometric center. `from_shell` adapts a parsed (never executed) `SHELL` literal. `from_room_layout` adapts actual compiled centers and world AABBs and deliberately does not pretend AABBs are local oriented dimensions. A caller can supply a canonical snapshot directly for other extractors and official example scans.

Candidate identity is keyed by stable pipeline instance ID. Use `identity_map` / `entity_map` explicitly; unmapped source UUIDs remain UUIDs and therefore fail closed as missing candidate identities. One asset can list `merged_members`; members without per-member geometry are reported as unresolved. Candidate-only entities are warnings, so photo-evidenced additions are allowed. Category refinements should retain the source ID and may put the refined category in candidate metadata; identity is never inferred from category.

## Immutable baseline and corrections

Baseline schema is `room-twin-spatial-baseline/v1`. It stores canonical original geometry, source UUIDs, identity mapping (IDs in the canonical maps), coordinate metadata, source fingerprints, provenance, and a SHA-256 integrity fingerprint. `save_baseline` is create-once: an identical re-save is idempotent and any different geometry/provenance is refused. Pipeline revalidation across validator upgrades reuses the saved fingerprint only when the source ID, raw source fingerprints, and complete canonical geometry still match; it never rewrites baseline provenance. Changed source or geometry fails closed, and a new measurement requires a separately named baseline version. `load_baseline` verifies the digest.

RoomPlan JSON is the primary source for custom iOS scans. Pass fingerprints for `room.json`, metadata and any separately inspected USDZ/mesh evidence. For an upstream RGB-D example without RoomPlan JSON, an independently versioned extractor must emit the same canonical snapshot contract from USDZ and RGB-D: world-space metric positions, oriented local geometry and transforms, object UUID/instance mapping, parent wall/opening links, floor and wall geometry, coordinate convention, extractor version, source hashes and per-entity evidence quality. Save that result with `save_baseline`; do not derive it from a repaired layout, seed, or author recipe.

An approval record must include `correction_id`, exact `source_identity`, nonempty `authorized_fields`, `previous_geometry`, `proposed_geometry`, `reason`, `evidence_ref`, `approval_provenance` (`approver_id`, `approval_id`, `approved_at`), the exact `baseline_fingerprint`, the applicable exact `policy`, and `approved: true`. Both geometry mappings must contain exactly the authorized fields. Supported fields are position, dimensions, rotation, parent wall, attachment, and opening width/height/sill/wall offset. Empty, unchanged, malformed, unsupported, duplicate, contradictory, stale-fingerprint, wrong-identity, or wrong-policy records are rejected. Only the matching field comparison is exempted: a position approval does not exempt dimensions, rotation, identity, architecture, attachment, or evidence checks. Approval records must come from a trusted supervisor-controlled source; this library checks their shape and provenance fields but does not authenticate a person or system. An authoring agent's assertion is not authorization. The immutable original baseline remains unchanged.

## Policies and measurements

* `Policy.upstream()` preserves the pinned upstream object thresholds: horizontal center displacement `>0.60 m`, vertical `>0.08 m`, and per-axis size changes `>15%` for table/desk/chair/sofa/bed or `>35%` for other categories. As in pinned `fidelity_errors()`, the candidate category selects the dimension band during initial reconciliation. Candidate refinements remain informational in the report. The report partitions upstream object findings from the additional Room Twin wall, opening, floor, ceiling, and attachment requirements.

  The thresholds and measured center/size fields were checked against [`converge.py` at pinned upstream commit `28ffe1fd`](https://github.com/LiteReality/LiteReality-Agent/blob/28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1/src/litereality_agent/pipeline/scene_init/layout/converge.py). That routine compares source/candidate object centers, horizontal and vertical displacement, per-axis size, and identity presence; it does not compare architectural boundaries, wall attachments, or object rotation.
* `Policy.strict()` uses configurable serialization/compile tolerances (defaults 5 mm position/dimensions, 0.25 degrees rotation; wall endpoints 5 mm). Confirmed differences and required missing evidence both prevent passing. Missing orientation, local size, opening dimensions/parent, required floor/ceiling measurements, or floor boundary data is not treated as zero or as a successful comparison. Diagnostic policy results may have no measured violations while still reporting incomplete evidence; inspect `verification_coverage` and `evidence_gaps`. AABB-only or merged-member inputs remain incomplete.
* `Policy.diagnostic(...)` accepts caller tolerances.

Object/opening rows include horizontal, vertical and total displacement, per-axis absolute/relative dimension deltas when local dimensions exist, orientation difference when recoverable, and parent-wall change. Architecture comparisons match wall endpoints independent of reversed order and report endpoint, length, orientation, thickness and height changes. Ceiling elevation and wall vertical extent are protected when supplied. Opening center, width, height, sill, parent-wall identity and wall-relative offset are checked; a reversed wall endpoint order transforms offset `d` to `length-d`, while absolute opening position remains checked independently. Floor polygons are compared as numeric boundary rings independent of start vertex and winding; RoomPlan measurements that expose only rectangular bounds are explicitly incomplete and never promoted to polygon evidence. Missing, duplicate, nonfinite and unavailable geometry becomes a blocking diagnostic or an explicit unresolved-evidence entry.

Attachment classification is only meaningful when the source explicitly declares the fixture-to-wall relationship. Freestanding objects are never classified as fixtures from proximity. When that relationship, oriented local dimensions, transforms and finite wall endpoints are available, the validator computes the oriented face gap, wall-axis alignment, clearance change, and whether the fixture remains within the actual finite segment. It checks wall identity and reports loss independently of the object center threshold. With only AABBs or insufficient explicit relationship evidence it reports unresolved evidence. The configurable 0.15 m default attachment gap allows measured wall thickness and scan uncertainty; integration can supply a tighter or looser policy. The fixture relationship itself is never inferred from proximity.

## CLI

Run offline from repository root (PowerShell):

```powershell
$env:PYTHONPATH = (Resolve-Path .\experiments\litereality-agent-poc).Path
python -m spatial_fidelity.cli `
  --roomplan .\backend\testdata\room.json `
  --metadata .\backend\testdata\metadata.json `
  --identity-map .\experiments\litereality-agent-poc\spatial_fidelity\tests\fixtures\kitchen-identity-map.json `
  --attachments .\experiments\litereality-agent-poc\spatial_fidelity\tests\fixtures\kitchen-attachments.json `
  --create-baseline .\spatial-baseline.json `
  --candidate-recipe <saved-Room.py> --checkpoint author --policy strict `
  --json-out .\spatial-report.json --report-out .\spatial-report.md
```

Or use an already persisted baseline with `--baseline spatial-baseline.json`, and replace `--candidate-recipe` by `--candidate-layout <room_layout.json>` to inspect compiled geometry. Recipe parsing uses Python AST and `ast.literal_eval` for a top-level `SHELL` assignment; arbitrary Room.py code is not run. The process returns 0 for no blocking violations and 2 for failures/invalid evidence. All input paths are read-only.

For compiled checks, add `--manifest <manifest.json>` when present so source GLB to instance mappings can be cross-checked. A JSON `--candidate-shell-json` option accepts a saved layout shell directly.

The compiled kitchen `room_layout.json` contains centers and world AABBs but not oriented local bounds, instance origins, or the complete parent transform chain. This can prove large center changes and can expose a compiled mesh moved independently of an unchanged SHELL, but cannot certify compiled local dimensions or rotation. For strict compiled verification provide per-instance mesh-local bounds, object and mesh transforms, full parent transform chain, units, rotation, scale, wall/opening/floor/ceiling metadata, parent-wall mapping, finite wall endpoints and dimensions, opening sill/offset, explicit source attachment mappings, stable manifest identity (including merged members), floor boundary vertices, extractor version, source fingerprints, and per-field evidence quality. Do not claim full scene fidelity from AABBs alone.

## Regression and integration guidance

Offline suite (PowerShell from repository root):

```powershell
$env:PYTHONPATH = (Resolve-Path .\experiments\litereality-agent-poc).Path
python -m pytest experiments\litereality-agent-poc\spatial_fidelity\tests -q
python -m py_compile experiments\litereality-agent-poc\spatial_fidelity\core.py experiments\litereality-agent-poc\spatial_fidelity\cli.py
git diff --check
```

Seed, author and publish recipes and independently evaluated compiled checkpoints are compared directly to State B. Each also reports cumulative deviation from State A. Compiled output is required for seed, author and publish. Evaluated geometry is bound to the exact `Room.blend`, `room_layout.json`, `manifest.json` and evidence files; recipe declarations do not stand in for measured geometry. An AABB-only or stale compiled export remains incomplete and cannot pass strict validation. Do not approve corrections in recipe or agent-controlled files; automatic State B acceptance is authorized by the pinned layout policy and its validation evidence, not by a fabricated approval record.

The compact RoomPlan scene builder keeps shell and asset root transforms intact so evaluated mesh points can be projected into their semantic local frames. It retains each exact State B wall as a hidden semantic mesh and creates a separate visible wall mesh that thickens only outward; the compiled gate checks their alignment, extent and retained faces. It builds the ceiling from the accepted floor boundary and preserves each aperture as a hidden-render mesh parented to the corresponding door or window handle. The compiled gate measures that aperture mesh, verifies its declared parent wall, and ray-tests a 3×3 grid through the evaluated semantic and visible wall meshes. The visual door/window asset may cover the aperture rim by the builder's documented 10%; its center, sill and bounded dimensions are checked separately. Missing aperture geometry, a filled wall cutout, a detached visual model, or a stale Blender export blocks the stage.

## Checkpoint migration and experiment resume

`migrate_layout_checkpoint.py` advances legacy layout checkpoints to policy `room-twin-layout-v3`. It preserves the immutable original layout baseline and verified pre-layout geometry, archives the previous accepted `objects.pkl`, stale layout reports, reconciled references and stage attestations, and invalidates ingest through simulation state plus seed/author room assemblies. Earlier `.layout-migrations` archives and quarantined previews remain in place. Standalone reconstructed furniture assets, reference images and compatible procedural assets remain reusable; room placement is reassembled from the newly accepted layout. Migration is journaled, atomic at artifact boundaries, recoverable after interruption and idempotent. A prior v2 journal proves history only; it cannot authorize reuse under v3.

The normal resume script runs this migration before `PipelineRunner`. For the existing office-room experiment, continue on `codex/office-room-supervised`, synchronize the pinned runtime by rerunning `install_upstream.py`, then resume with `run_pipeline.ps1`. The expected approximately `145 mm` table/chair correction is now eligible for upstream review because it is within the `600 mm` horizontal bound; accept it only if the deterministic solver's bounded output passes upstream geometric validation, source identity checks and Room-Twin architecture checks. Its accepted geometry becomes State B. Seed and later stages must stay within `5 mm` of that same State B, while reports continue showing the cumulative deviation from original RoomPlan measurements. Do not run migration manually against a valuable experiment directory outside the supported resume command.

Agent A's corrected seed extraction should expose original UUID -> stable instance mapping, source category and confidence, local dimensions, source coordinate frame and matrix ordering, full world transform including parent transforms, wall/opening UUID and offset, floor elevation, merged-member mapping, and whether values came from RoomPlan JSON or USDZ/RGB-D extraction. Persist the original source fingerprint and never use the repair result as the immutable baseline.

Known limitations: merged entities without individual geometry cannot prove member placement; photo-derived additions are warnings pending provenance review; compiled AABB input lacks oriented geometry; arbitrary floor rings are compared only when supplied; attachment checks require an explicit trusted source relationship and oriented geometry; USDA/USDZ is not parsed by this package. The standalone contract reports these gaps rather than treating them as passed measurements. Official upstream scans require an independently extracted immutable baseline with the same metadata and provenance; do not generate the reference from a repaired layout, seed, or author recipe.

## Kitchen investigation run

The standalone CLI was run against the original `backend/testdata/room.json`, its metadata/USDZ/mesh fingerprints, the saved layout shell, seed and authored recipes, and both saved `room_layout.json` compiled checkpoints. The existing run artifacts were read only. The regression identity map is an explicit UUID-to-instance mapping based on the saved manifest/investigation; Storage0's wall attachment is separately declared from the investigation.

* Repaired layout: Storage0 is measured at `0.590 m` horizontal displacement and `−32.1%` on its local depth axis. Its object-only upstream rule permits those values (`0.60 m`, storage category `35%`); the complete report still fails because architecture, openings, source omissions, and other constraints are independently checked.
* Compiled seed: Table1 is within rounding of source. Storage0 is `0.583 m`; Door0 and Door1 are `0.355 m` and `0.878 m` from RoomPlan. Both opening boxes have seed `1 × 1 m` dimensions; those fail against source width/height.
* Authored recipe: Table1 is displaced `3.248 m`, with local dimensions reduced `51.3%`, `45.5%`, and `27.4%`. Storage0 is `1.448 m` from source; oriented face-to-wall clearance changes by `0.925 m` and reports the attachment lost. Door0/1 recipe centers are `0.545 m`/`1.994 m` from source.
* Compiled final: Table1 is `3.248 m` from source; Door0 and Door1 are `0.580 m` and `1.994 m` from their source centers. The saved compiled Storage0 center reports `1.442 m` (the authored recipe reports `1.448 m`). This six millimeter recipe/compiled center difference is surfaced by the separate checkpoint comparisons.
* The saved compiled `room_layout.json` exposes world AABBs, not full oriented local geometry. The report therefore returns unresolved compiled evidence and a nonzero exit; it does not certify local dimensions or rotation from AABBs. The source stairs and generic opening have no corresponding candidate geometry and remain missing-identity violations.

Exact reproduction from repository root (the run directory is local, ignored pipeline output):

```powershell
$env:PYTHONPATH = (Resolve-Path .\experiments\litereality-agent-poc).Path
$baseline = Join-Path $env:TEMP 'issue30-spatial-baseline.json'
$run = '.\experiments\litereality-agent-poc\runs\issue-30-custom-kitchen\output\input'
$common = @('--roomplan','.\backend\testdata\room.json','--metadata','.\backend\testdata\metadata.json',
  '--identity-map','.\experiments\litereality-agent-poc\spatial_fidelity\tests\fixtures\kitchen-identity-map.json',
  '--attachments','.\experiments\litereality-agent-poc\spatial_fidelity\tests\fixtures\kitchen-attachments.json',
  '--source-evidence','.\backend\testdata\room.usdz','--source-evidence','.\backend\testdata\mesh.obj')
python -m spatial_fidelity.cli @common --create-baseline $baseline `
  --candidate-recipe "$run\realism_authoring\room\Room.py" --checkpoint authored-recipe `
  --policy strict --json-out "$env:TEMP\issue30-author.json" --report-out "$env:TEMP\issue30-author.md"
python -m spatial_fidelity.cli --baseline $baseline `
  --candidate-layout "$run\realism_authoring\room_preview\room_layout.json" `
  --manifest "$run\realism_authoring\room_preview\manifest.json" --checkpoint compiled-final `
  --policy strict --json-out "$env:TEMP\issue30-compiled.json" --report-out "$env:TEMP\issue30-compiled.md"
```

Run the same `--baseline` command with `--candidate-shell-json "$run\scene_init\obj_stage\object_init\input\scene_data\input\layout_shell.json" --checkpoint repaired-layout --policy upstream-layout` and with `--candidate-layout "$run\scene_init\scene_stage\room_init\room_preview\room_layout.json" --manifest "$run\scene_init\scene_stage\room_init\room_preview\manifest.json" --checkpoint compiled-seed --policy strict` to reproduce layout and seed results. Exit code 2 is expected for these investigated failing checkpoints.
