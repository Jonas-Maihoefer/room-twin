# Standalone spatial fidelity validator

This package is a deterministic, standard-library-only numerical check. It has no imports from LiteReality-Agent, the layout solver, any model/provider, or the authoring harness. It reads inputs and emits reports; it never edits supplied geometry. It is intentionally not wired into pipeline acceptance in this change.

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

Baseline schema is `room-twin-spatial-baseline/v1`. It stores canonical original geometry, source UUIDs, identity mapping (IDs in the canonical maps), coordinate metadata, source fingerprints, provenance, and a SHA-256 integrity fingerprint. `save_baseline` is create-once: an identical re-save is idempotent and any different geometry/provenance is refused. `load_baseline` verifies the digest. A new measurement requires a separately named baseline version; it does not rewrite the original.

RoomPlan JSON is the primary source for custom iOS scans. Pass fingerprints for `room.json`, metadata and any separately inspected USDZ/mesh evidence. For an upstream RGB-D example without RoomPlan JSON, an independently versioned extractor must emit the same canonical snapshot contract from USDZ and RGB-D: world-space metric positions, oriented local geometry and transforms, object UUID/instance mapping, parent wall/opening links, floor and wall geometry, coordinate convention, extractor version, source hashes and per-entity evidence quality. Save that result with `save_baseline`; do not derive it from a repaired layout, seed, or author recipe.

Approved corrections are records with `correction_id`, `source_identity`, `previous_geometry`, `proposed_geometry`, `reason`, `evidence_ref`, `approval_provenance` (`approver_id`, `approval_id`, `approved_at`), `baseline_fingerprint`, `policy`, and `approved: true`. `compare(..., corrections=[...])` accepts one only when the baseline fingerprint and policy match, the previous geometry matches the baseline, evidence/reason/provenance fields are present, approval is explicit, and the candidate exactly matches the proposed fields. Text from an agent is not approval. Provenance is validated as a data contract; the caller remains responsible for authenticating the approver. The source values remain in the baseline.

## Policies and measurements

* `Policy.upstream()` reproduces pinned LiteReality-Agent `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`: horizontal center displacement `>0.60 m`, vertical `>0.08 m`, and per-axis relative dimension changes `>15%` for table/desk/chair/sofa/bed or `>35%` for other categories. These are comparison diagnostics, not a replacement for upstream validation. The upstream check does not compare yaw or wall attachment.
* `Policy.strict()` uses configurable serialization/compile tolerances (defaults 5 mm position/dimensions, 0.25 degrees rotation; wall endpoints 5 mm). Change requires an explicit matching correction. These defaults are a conservative implementation profile, not a production policy decision.
* `Policy.diagnostic(...)` accepts caller tolerances.

Object/opening rows include horizontal, vertical and total displacement, per-axis absolute/relative dimension deltas when local dimensions exist, orientation difference when recoverable, and parent-wall change. Architecture comparisons match wall endpoints independent of reversed order and report endpoint, length, orientation and thickness changes. Openings compare absolute centers as well as parent wall and wall-relative offset, so moving a wall and its opening together does not preserve the source comparison. Floor elevation is checked when both snapshots expose it. Missing, duplicate, nonfinite and unavailable geometry becomes a blocking diagnostic or an explicit unresolved-evidence entry.

Attachment classification is only meaningful when the source explicitly declares the fixture-to-wall relationship. Freestanding objects are never classified as fixtures from proximity. When that relationship, oriented local dimensions, transforms and wall endpoints are available, the validator computes the nearest oriented object-face gap to the wall plane, accounts for wall thickness, and compares baseline/candidate gap and axis alignment independently of center displacement. With only AABBs or no parent wall geometry it reports unresolved evidence. The configurable 0.15 m default attachment gap allows measured wall thickness and scan uncertainty; integration can supply a tighter or looser diagnostic policy. The fixture relationship itself is never inferred from proximity.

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

The compiled kitchen `room_layout.json` contains centers and world AABBs but not oriented local bounds, instance origins, or the complete parent transform chain. This can prove large center changes and can expose a compiled mesh moved independently of an unchanged SHELL, but cannot certify compiled local dimensions or rotation. A complete extraction record should include per-instance mesh-local bounds, mesh/object transforms, parent transforms, units, rotation, scale, and manifest mapping. Do not claim fidelity from AABBs alone.

## Regression and integration guidance

Offline suite (PowerShell from repository root):

```powershell
$env:PYTHONPATH = (Resolve-Path .\experiments\litereality-agent-poc).Path
python -m pytest experiments\litereality-agent-poc\spatial_fidelity\tests -q
```

Agent C can call `compare(original_baseline, declared_recipe_snapshot, policy, checkpoint="author-recipe")` and independently call it on `from_room_layout(compiled_room_layout, entity_map=...)` before expensive visual review. Compare each checkpoint directly to the original baseline (and, where appropriate, also compare compiled output to the declared recipe); never reset the reference to the preceding checkpoint. For checkpoints 1–6, callers label `checkpoint` as extraction, repaired layout, seed, authored recipe, final compiled scene, or recipe-vs-compiled. This module does not install stage hooks or change current acceptance logic.

Agent A's corrected seed extraction should expose original UUID -> stable instance mapping, source category and confidence, local dimensions, source coordinate frame and matrix ordering, full world transform including parent transforms, wall/opening UUID and offset, floor elevation, merged-member mapping, and whether values came from RoomPlan JSON or USDZ/RGB-D extraction. Persist the original source fingerprint and never use the repair result as the immutable baseline.

Known limitations: merged entities without individual geometry cannot prove member placement; photo-derived additions are warnings pending provenance review; compiled AABB input lacks oriented geometry; attachment checks require an explicit source relationship and oriented geometry; USDA/USDZ is not parsed by this package. The standalone contract reports these gaps rather than treating them as passed measurements.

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
