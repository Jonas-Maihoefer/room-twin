# Office Room supervised LiteReality run

**Run:** `office-room-supervised-20261214-01`

**Branch:** `codex/office-room-supervised`

**Pinned upstream:** `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`

## Result

The full pipeline was resumed twice through ingest with the normal layout agent enabled. Both attempts stopped at layout validation with two unresolved Table1 errors. There is no accepted seed or final room, and no authoring or publishing stage ran. The existing 5 mm source-fidelity gate remains intact; no layout, generated asset, assembled room, or final file was hand-edited.

The current pipeline record is `output/office_room/.litereality/pipeline.json` (`ingest: failed`). Extraction, boxes, object assets, and the fresh Table1 procedural checkpoint remain reusable. No seed checkpoint was written.

## Table1 repair

The normal procedural generator completed Table1 in two attempts: attempt 1 ended after 55 turns / 1,238.4 s on a transient TUDA 502, with no fallback; attempt 2 completed in 38 turns / 838.4 s. Total recorded job time was 2,111.86 s. The selected model was `gwdg/deepseek-v4.1-flash-1017`, high reasoning, 16,384 output tokens.

The generated asset now has the missing horizontal crossbeam. Qwen's refreshed completeness verdict passed, as did the GLB probe, physics and articulation checks. Dimensions match the RoomPlan envelope to within export precision. The current reference-bound checkpoint is `output/office_room/scene_init/obj_stage/reconstructed_objs/Table1/.room-twin-procedural-validation.json`.

Minor output inconsistency: `Table1/object.md` mentions `build_Table1.py`, which is absent. The self-contained `object.py` is present and was the active export recipe used by the passing generator run.

## Spatial conflict and root cause

Independent OpenUSD recomposition of the original composed USDZ confirms Table1's oriented dimensions as **1.6280 × 0.7456 × 0.9875 m** and confirms the extractor mapping from USD Y-up to layout Z-up. The origin, yaw, dimensions and floor elevation agree; no coordinate swap, pivot or AABB extraction defect was found.

The source data itself is inconsistent at Table1's far corner. The RoomPlan Table1 box extends **0.0771 m** beyond Floor0 (17,134 mm², 1.066% of its footprint). Wall7's source center plane crosses the Table1 box by **0.2223 m** along **0.0771 m** of its length. Wall7 is only 0.3900 m long and 0.0001 m thick in the USDZ, while the layout collision proxy is 0.16 m thick. The proxy is conservative, but reducing it cannot resolve the center-plane intersection.

The independent RGB-D reprojection used 59 frames, 2,899,968 valid depth pixels and original camera poses. Of 140,685 confidence-2 points within 30 mm of the USDZ floor plane, 139,914 lie inside the Floor0 mesh and 771 lie outside. Only 12 points occur inside Table1's outside-floor patch, all from frame 20. They are 4.8–14.9 mm from Wall7 and may be wall/base-edge returns. Visible tabletop samples stop about 106 mm short of the disputed edge; point-cloud samples beyond it are not corroborated. The available evidence does not justify moving the table, extending the floor, or changing the wall geometry.

The normal layout repair proposed a deterministic slide of Table1 and Chair1 by about 145 mm; the 5 mm policy rejected it. The first high-reasoning review returned `none` (confidence 0.70). A second bounded run gave Qwen both the room photographs and the source geometry figure; DeepSeek again returned `none` (confidence 0.78), noting the discrepancy between Wall7's source thickness and layout proxy. Neither run produced a source-supported correction. This is a demonstrated input-measurement conflict, not a basis for silently rewriting the fidelity baseline.

## Diagnostic artifacts

The previous quarantined full-room preview exists at:

`output/office_room/.layout-migrations/bb29909900dfb43b3e7d/scene_init/scene_stage/room_init/room_preview/Room.glb`

It remains superseded diagnostic output and is not eligible for checkpoint reuse. The archived directory's actual final character is `d` (the earlier report path omitted it).

The latest layout diagnostic is `output/office_room/scene_init/obj_stage/traces/layout.html`. It shows the source layout and the two unresolved errors; it is not a room. The measured top-down and cross-section figure is `evidence/table1-rgbd-floor-boundary-cross-section.png`; the exact recomposed and reprojected measurements are in `evidence/table1-source-transform-reanalysis.json`. `evidence/artifact-manifest.json` indexes these files and statuses. Both layout-agent attempt reports are preserved under `evidence/layout-agent-attempt-01/` and `evidence/layout-agent-attempt-02/`.

## Corrections and verification

- Preserved the 5 mm spatial contract and fingerprint-verified checkpoint migration.
- Added freshness checks for generated GLBs, recipes and previews; synchronized the pinned runtime and verified the pipeline imports the live repository harness.
- Kept high reasoning and Qwen thinking enabled, with 16,384-token output and bounded gateway timeouts.
- Added optional read-only geometry-figure input to the layout review harness so Qwen can inspect source measurements alongside room photographs.
- Corrected the offline Blender integration fixture: its 0.10 m floor cube is now centered 0.05 m below the RoomPlan surface. This changed test data only.
- Full offline regression suite with Docker Blender enabled: **322 passed** in 43.63 s. The Blender gate test independently accepted the baseline fixture, then rejected the moved-table variant. Focused model-gateway tests passed 23/23; the pinned-upstream stale-builder regression passed 1/1; the layout-review image-evidence test passed 1/1.

## Costs and runtime

- Image generation: **$0.072 billed** of $2.00; no new image requests in this continuation.
- TRELLIS/Modal admission: **$0.260183471 estimated**, no open commitments, of $2.00; no new remote jobs in this continuation.
- TUDA inference: **$0 recorded** under the configured student-access policy; provider invoice totals were not independently available. No model fallback was used.
- Additional pipeline execution this continuation: Table1 procedural generation **2,111.86 s**; layout-bearing ingest attempts **191.1 s** and **33.1 s**. Idle time between supervising sessions is excluded.

## Branch and next continuation

The pinned runtime revision is still `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`. The corrections and reports are committed to `codex/office-room-supervised` (see the repository's final commit). `backend/output/` remains untouched and untracked. Fresh unattended end-to-end execution was not demonstrated.

To resume after new, authoritative evidence resolves which original measurement is wrong, reuse the same run and ledgers with the standard launcher:

```powershell
$p = 'experiments/litereality-agent-poc'
$run = (Resolve-Path "$p/runs/office-room-supervised-20261214-01").Path
$scan = 'C:/Users/Jonas/code-repos/example-scans/office_room'
$env:TRELLIS_BACKEND = 'modal'
$env:LR_MODAL_BUDGET_LEDGER = Join-Path $run 'modal-budget.sqlite'
$env:LR_MODAL_BUDGET_USD = '2.00'
$env:LR_IMAGE_BUDGET_USD = '2.00'
$env:TUDAGPT2_AGENT_MODEL = 'gwdg/deepseek-v4.1-flash-1017'
$env:LR_LAYOUT_AGENT = '1'
$env:LR_LAYOUT_SOURCE_EVIDENCE = Join-Path $run 'evidence/table1-agent-source-evidence.json'
$env:LR_LAYOUT_SOURCE_EVIDENCE_IMAGE = Join-Path $run 'evidence/table1-rgbd-floor-boundary-cross-section.png'
& "$p/run_pipeline.ps1" -Scan $scan -RoomPlanSource $scan `
  -OutputRoot (Join-Path $run 'output') `
  -ImageBudgetLedger (Join-Path $run 'image-budget.sqlite')
```

Do not use the author-continuation flag until a seed passes the strict layout and visual gates.
