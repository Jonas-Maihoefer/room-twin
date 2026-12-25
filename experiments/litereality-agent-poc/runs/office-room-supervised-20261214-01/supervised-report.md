# Office Room supervised LiteReality run

**Run:** `office-room-supervised-20261214-01`

**Branch:** `codex/office-room-supervised`

**Pinned upstream:** `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`
## Latest status (16 December 2026)

The existing run now has a validated seed. This section supersedes the earlier `Result` and pipeline-record paragraphs below, which describe the pre-fix state. The original source baseline remains unchanged; automatic upstream layout reconciliation accepted the deterministic Table1/Chair1 correction, and the validated layout became immutable State B.

- **State A:** `spatial_baseline.json` fingerprint `63126c3c1e347de5e0bddc3fd3f9ef71b4c04f63e4226286f066aac9a217050b`; source-matched USDZ baseline fingerprint `6a833e88038c9bb36f066264dab156f562d52bd347cf1542c3376a2e8a3288dd`.
- **State B:** fingerprint `58b3aea22386a8872f8764e2da0c420030b65d37d83bf86db583c4d33f99cac2`, from the successfully validated layout. Table1 moved 145.007 mm horizontally and 0.048 mm vertically; Chair1 moved 145.004 mm horizontally and 0.002 mm vertically. Dimensions remain equal to rounding. These changes are within the restored upstream envelope, and the upstream geometric checks passed.
- **Seed:** `output/office_room/.litereality/spatial_fidelity/seed.json` passes validator `/4`, State B strict comparison, cumulative State A comparison and independently evaluated Blender geometry checks. Coverage is complete with zero blockers and zero unresolved evidence; 7 objects, 9 walls, 2 openings, exact floor surface, valid opening cutouts and no Blender diagnostics.
- **Preview:** `evidence/seed-preview-20261216/overview_topdown.png` and `evidence/seed-preview-20261216/overview_three_quarter.png`. These are geometry-review renders, not final appearance validation. Human seed approval is pending. Authoring, refinement and publication are not yet run.
- **Reuse/migration:** standard launcher v3 migration succeeded and is current. Existing extraction, references, reconstructed assets and the valid Table1 procedural checkpoint were reused. The prior compiled attestations and room assembly were invalidated for migration and validator `/4` revalidation. The original migration archives and clearly labelled failed previews remain intact.
- **Spending:** images `$0.072` billed of `$2.00`; Modal `$0.260183471` estimated of `$2.00`, zero outstanding; 115 additional DeepSeek/Qwen calls recorded `$0.00` under student policy (invoice not independently verified). No new image or TRELLIS jobs.
- **Runtime:** pinned upstream `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1` has the current repository patch installed. To continue after approval, use the standard launcher with the same run, ledgers, DeepSeek model, high reasoning, and `-ContinueAfterSeedApproval -Polish`; do not start a new experiment or bypass approval.


After human seed approval, resume from the repository root with the existing run and ledgers:

```powershell
$p = 'experiments/litereality-agent-poc'
$run = (Resolve-Path "$p/runs/office-room-supervised-20261214-01").Path
$scan = 'C:/Users/Jonas/code-repos/example-scans/office_room'
$upstream = Join-Path $env:LOCALAPPDATA 'Temp/room-twin-litereality-agent-28ffe1fd'

& "$p/.venv/Scripts/python.exe" "$p/install_upstream.py" $upstream

$env:TRELLIS_BACKEND = 'modal'
$env:LR_MODAL_BUDGET_LEDGER = Join-Path $run 'modal-budget.sqlite'
$env:LR_MODAL_BUDGET_USD = '2.00'
$env:LR_IMAGE_BUDGET_USD = '2.00'
$env:TUDAGPT2_AGENT_MODEL = 'gwdg/deepseek-v4.1-flash-1017'
$env:LR_LAYOUT_AGENT = '1'
$env:LR_DEEPSEEK_REASONING_EFFORT = 'high'
$env:LR_LAYOUT_DEEPSEEK_REASONING_EFFORT = 'high'

& "$p/run_pipeline.ps1" `
  -Scan $scan `
  -RoomPlanSource $scan `
  -OutputRoot (Join-Path $run 'output') `
  -ImageBudgetLedger (Join-Path $run 'image-budget.sqlite') `
  -ContinueAfterSeedApproval -Polish
```
The detailed chronology, regressions and checkpoint fingerprints are in `supervision.md`.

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

# Current status — 16 December 2026 author continuation

This section supersedes the earlier pre-approval status and continuation instructions above. The seed was approved in this session and the standard author-through-publish pipeline was started on the existing run.

## Checkpoints and output

The accepted seed remains valid and unchanged: spatial-fidelity validator `/4`, State A USDZ fingerprint `6a833e88038c9bb36f066264dab156f562d52bd347cf1542c3376a2e8a3288dd`, accepted State B fingerprint `58b3aea22386a8872f8764e2da0c420030b65d37d83bf86db583c4d33f99cac2`. Ingest, reconstruction and seed are still the last successful pipeline checkpoints. No author acceptance, final visual validation, quality pass or publication artifact exists.

The first author continuation exited 1 at `author` with `needs_repair: object refinement did not finish; saved room retained` after 3,341.6 seconds. The author gate prevented materials, quality validation and publication from running. Its work room and per-object evidence were retained. `Room.py` in the work room still matches the seed recipe; there is no acceptance or resume-summary file.

## Object refinement findings

- Table0 completed unchanged in 1,172.8 seconds; its diff is empty.
- Table1 returned partial after 2,338.0 seconds. Its only edit changes the `STEEL_INNER` material values; its geometry and dimensions are unchanged. The before/after image and diff are saved.
- Wall1_Door_0 ended without code edits after 2,452.5 seconds; a before/after image is saved and its diff is empty.
- Wall5_Window_0 ended without code edits after 2,514.3 seconds; a before/after image is saved and its diff is empty. Its session repeated a failed `render_object` call.

The object-refinement log did not preserve the provider terminal reason or the render tool's inner error. Those logging defects are fixed in the reproducible installer. The pinned checkout now defaults to a 1,200-second refinement-session limit, reports session stops without logging model `<think>` text, and logs render-tool exceptions. `LR_REFINE_OBJECTS` permits resuming only the two failed no-edit reviews, preserving Table0 and Table1 results. The Window render error still needs to be reproduced with the new diagnostic.

The separate author prompt defect is fixed: the open profile no longer requires `author_resume_summary.md`, while the saved-room resume profile retains its summary requirement. The correction is committed as `988908b` and installed into the pinned checkout.

## Resource and test accounting

The existing ledgers were read-only verified after the attempt: image generation has 8 attempts and `$0.072` billed of `$2.00`, with no pending amount; Modal has 2 attempts and `$0.260183471` estimated of `$2.00`, with no outstanding commitments. No image or Modal jobs were submitted during this continuation. The 1,192 request records include 157 new records (1,552,844 input, 135,538 output and 13,750 reasoning tokens); `$0.00` was recorded under TUDA student access, whose provider invoice is not independently available. Thirteen HTTP 429 responses were recorded across DeepSeek and Qwen. No credentials were rotated and no model fallback occurred.

The focused offline installer regressions passed **4 tests** (68 deselected). The installed pinned source parses, and the target filter was exercised against the live package. The checkout remains at revision `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`.

## Current disposition

This is not a successful end-to-end reconstruction. The last successful checkpoint is the accepted seed. The most advanced usable assembled-room preview is `output/office_room/scene_init/scene_stage/room_init/room_preview/Room.glb`; neutral geometry-review renders are in `evidence/seed-preview-20261216/`. Per-object refinement comparisons are in `output/office_room/realism_authoring/obj_refine/`.

The next continuation command and supervision notes are recorded in `supervision.md`. It resumes the same run with `-ContinueAfterSeedApproval -Polish`, limits object refinement to `Wall1_Door_0,Wall5_Window_0`, and retains the existing ledgers, model routes and spatial checks. No new experiment, seed migration, threshold change or PR was created. Unattended end-to-end execution has not been demonstrated.

The refinement recovery installer, scoped-resume filter and regression test were committed and pushed as 8c9f9df on codex/office-room-supervised. The open-profile prompt fix remains in 988908b; the visual model-route fix remains in 4429f38.

## Latest active status — 16 December 2026, 04:20 CET

This update supersedes the preceding disposition that described the first author attempt as the current run. Attempt 02 resumed the same approved seed and output at about 03:38 CET on `codex/office-room-supervised` (HEAD `1568739`) with the existing ledgers, DeepSeek high reasoning/16,384-token configuration, Qwen thinking enabled, `-ContinueAfterSeedApproval -Polish`, and the scoped pending refinements. The pinned upstream revision and State A/State B seed fingerprints remain unchanged.

The open-profile author has added PBR appearance and wall fixtures through the normal authoring pipeline: a tiled dado, cable trunking and sockets, shelves, a whiteboard and a noticeboard. Its current `Room.py` snapshot adds 459 lines relative to the seed-stage recipe and removes none. It fetched seven Poly Haven PBR sets. The author preview compiled to a Blender scene and GLB and wrote spatial evidence; it has not yet passed strict downstream validation.

The render tool is still running Blender in Docker on capture frame 20 at one-eighth resolution using EEVEE/four samples. At 04:20 CET it had been active about 18 minutes at roughly two CPU cores and 2.1 GB memory, without a preview PNG or new error log. The GLB exporter emitted a multi-image-texture sampler warning and an EGL warning after a successful 21-file export. These remain open visual-validation checks, not accepted results.

This attempt has 81 new model records so far: two DeepSeek 429 responses and two Qwen replies truncated at the 16,384-token completion limit, followed by successful calls. No model or reasoning configuration changed. No new image-generation or Modal jobs were submitted; the ledgers remain at `$0.072` billed for image generation and `$0.260183471` estimated for Modal, with zero outstanding Modal commitment. The author stage is still active; refinement, polishing, final visual acceptance and publication have not completed. This is not yet a successful end-to-end reconstruction.

### Validator diagnosis and correction (04:35 CET)

The author preview's nine wall visual-deviation diagnostics were false positives caused by using a reset object matrix as the orientation frame after a world-transform bake. All nine author-preview wall bounding boxes match the accepted seed stage exactly in world coordinates. The exporter now derives wall orientation from measured world vertices; its 5 mm and 90–105 mm limits are unchanged. Eight focused regression tests pass. The live Blender render began before this fix, so the corrected exporter has not yet been installed into the pinned checkout and the existing preview sidecar remains stale. After the render exits, the standard installer must refresh the pinned copy and the checkpointed pipeline must regenerate strict evidence before any acceptance result is reported. The author render is still CPU-active at about 33 minutes with no PNG output; it remains under supervision.

### First author preview (04:47 CET)

The first author preview completed around 04:44 CET after roughly 42 minutes. It produced one 240×180 frame for capture 20 and fresh scene/render manifests. My review found a partial corner view with the new blue carpet and wall finishes; the window highlights were clipped and the frame did not establish whole-room quality. Qwen reviewed it, the author ran its collision check, made two more recipe edits, and started a second render. Strict downstream acceptance was still pending.

### Author render follow-up (05:34 CET)

The second render completed after roughly 40 minutes. The author changed lighting/material appearance, rebuilt the room scene and GLB, and started a third render. The tool cleared its reused render directory before I could preserve the second image, so an evidence watcher was added for subsequent frames. At 05:34 CET, the third render was active in pedantic_lehmann with stable CPU/memory use. Pipeline state recorded needs_repair because object refinement had not finished, while retaining the generated room. This was not an acceptance pass.

### Third author preview (06:08 CET)

The third image is archived at evidence/author-render-archive/author-preview-01-frame_00020.png (50,028 bytes; SHA-256 638239929D3D34C8DB2922FD8ED0C3B50B4BB5FB1C8C6A6AC4BD6FE39DCCCC5A). It is another tight corner crop, with strongly overexposed tabletop and upper wall/window highlights. It is not final visual evidence. The author then launched a four-view Wall5 render for capture indices 8, 11, 16 and 20.

### Wall-focused view 8 (06:31 CET)

The first Wall5 frame is archived at evidence/author-render-archive/wall-focus-preview-01-frame_00008.png (56,073 bytes; SHA-256 5CC0DE3DF9068235908A8BF0E8023D2076686567DC29C7274E2786521F2DD637). It shows the window wall, chair, table and blue carpet, but the table remains nearly clipped white and the composition is a close crop. The remaining three views are still rendering. Strict acceptance, polishing, final visual validation and publication have not run.

### Wall-focused view 11 (06:47 CET)

The second Wall5 frame is archived at evidence/author-render-archive/wall-focus-preview-02-frame_00011.png (51,290 bytes; SHA-256 30BEF34D5173A6BB4A8ACCC102DAC270A643F3BA5E501A6BD51FD7A63CD56D3E). It shows the window, table, chair and more floor than view 8, but the table is still strongly overexposed and the view remains a close crop. Frames for capture indices 16 and 20 are still rendering.

### Wall-focused view 16 (07:20 CET)

Capture index 16 is archived at evidence/author-render-archive/wall-focus-preview-03-frame_00016.png (54,566 bytes; SHA-256 D95B70CBA011FF82A639DE7AC1AEC721D22DF1224B43D97EBDE85BBAE373D0BC). It shows more blue carpet and chair, but the tabletop is still blown out and the view is another corner crop rather than a full-room composition. Capture 20 is the final requested frame and remains in the active Blender render.

### Supervision window checkpoint (07:35 CET)

The active four-view Wall5 render is in container elated_antonelli. Captures 8, 11 and 16 are archived in evidence/author-render-archive; capture 20 is still rendering. Blender remains CPU-active with stable memory and no new error. The four-hour window from the 03:38 CET launcher start ends around 07:38 CET. The author pipeline remains incomplete: pipeline JSON records needs_repair for unfinished object refinement, and no author acceptance, strict spatial gate, quality pass or publication is recorded. Do not terminate the healthy render or launch a duplicate. If further supervision is authorized, first inspect the existing attached session 36023 and continue from its state.

No new image or Modal jobs were submitted. Attempt inference remains at $0 recorded cost; cumulative ledgers remain $0.072 image billed and $0.260183471 Modal estimated, with no outstanding commitment. The spatial regression fix is committed in 609a282 and eight focused tests passed; the exporter refresh is pending a safe Blender boundary. Documentation updates are pushed in bc05679. backend/output remains untouched.

### Final status at the four-hour limit (07:38 CET)

The active author launcher and Blender container remain healthy, but the four-view Wall5 render is incomplete: captures 8, 11 and 16 are archived; capture 20 is still rendering, at sample 1 of 4 in the latest log. I did not terminate the job. The pipeline checkpoint still says needs_repair because object refinement did not finish, and no author acceptance, final State A/State B spatial validation, compiled geometry/physics/support acceptance, final visual validation, quality pass or publication is recorded. The current Room.glb is an author artifact only. My inspected previews remain tight wall crops with table overexposure.

The corrected wall exporter is committed in 609a282 and its focused tests passed (8 tests), but installing it and rerunning strict checkpointed validation remains pending until Blender is idle. The active launcher is session 36023; do not start a duplicate. More active work requires authorization beyond the four-hour limit. Cumulative recorded costs remain $0.072 image billed, $0.260183471 Modal estimated with no outstanding commitments, and $0 for TUDA student access. No new image or Modal jobs were submitted.


## Continuation outcome — 25 December 2026, 11:46 CET

This addendum supersedes the earlier “Latest active status” and “Current disposition” sections above. The user directed termination of the continuation while a materials preview render was still active. The run did not complete through acceptance or publication.

### Progress and stopping point

The approved seed was reused without changing State A, State B, fingerprints, or thresholds. Ingest (7.891 seconds), reconstruction (532.328 seconds, six cached assets), and seed validation (101.766 seconds) completed. The author agent continued for 22,695.8 seconds and saved 23 edits across 99 calls. Targeted object refinement then completed for both previously pending objects: `Wall5_Window_0` took 1,200.7 seconds (15 calls, 2 rounds, +24 lines) and `Wall1_Door_0` took 2,634.9 seconds (28 calls, 5 rounds, +37 lines). The materials pass repaired an undefined `alpha` variable via the supported Room.py editing tool, tolerated a missing `book_pattern` map warning, and successfully rebuilt the room from six cached object assets.

The materials pass requested exact capture frame 20 at one-eighth preview scale. At the user-directed stop, the final Blender log line was `Fra:0 Mem:435.12M (Peak 456.42M) | Time:07:17:53.73 | Rendering 1 / 4 samples`. No preview PNG was written. The render used Mesa llvmpipe CPU software rasterization because the Docker container had no exposed GPU device; the host had an AMD Radeon RX Vega, and Docker exposed 12 CPUs without a CPU quota. The current material preview therefore never completed. The previously observed 40–42 minute previews are a historical comparison; this run's preview was an extreme overrun.

Before the render, the materials build produced intermediate `output/office_room/realism_authoring/room_preview/Room.glb` (45.2 MB) and `Room.blend` (50.65 MB) in about 10.5 seconds. The GLB contains approximately 264,348 vertices and 264,824 triangles across 347 meshes, 48 materials and 58 embedded images. This artifact was not accepted or published.

### Validation, publication, and quality status

No author acceptance record, strict State B/cumulative State A final report, compiled final geometry validation, architecture/identity/completeness/collision/physics/articulation/material-quality pass, final multi-view visual acceptance, or publication artifact exists. The last valid high-level checkpoint is still the accepted seed. The 45.2 MB room preview is the most advanced usable assembled-room artifact, but it is an intermediate output. No final visual resemblance assessment can be made from this interrupted materials preview.

### Failures and interventions

The earlier author prompt defect and wall-orientation measurement defect were addressed in the pinned-upstream installer. The author stage required repair because it could not invoke validation and had not opened the stitch references; downstream acceptance remained pending. The TUDA route returned a 429 reset and a streamed APIConnectionError during refinement; both recovered after backoff/resumption with the established models and no credential changes. The materials build first failed with `NameError: alpha is not defined`; the author repaired it using the supported recipe-edit tool and the next build succeeded. The frame-20 software render was still at sample 1 of 4 when the user requested stop. No seed or validation baselines were modified.

The launcher was stopped with Ctrl+C, the Blender container was stopped gracefully, and the idle experiment LiteLLM, TUDA router, and Postgres containers were stopped to free resources. A final process check found no running Docker containers and no host Blender process. No pipeline retry was launched after the user requested termination.

### Runtime, costs, and tests

From the continuation launch on 24 December around 17:40 CET to the requested stop on 25 December at 11:46 CET, calendar elapsed time was about 18 hours. Stage-specific durations are recorded above; the Blender log reported 7:17:53.73 inside its active frame render at termination. Image generation remained at $0.072 billed (8 attempts); Modal remained at $0.260183471 estimated (2 admissions), user-confirmed actual EUR 0.06 and zero outstanding commitments. No new image or Modal jobs were submitted and no further paid inference was recorded. TUDA student-access inference remains at $0.00.

Focused regression checks passed: installer test 1/1, harness tests 5/5, and the earlier wall-orientation regression set 8/8. After the user-directed stop, the harness tests were rerun (5/5) and the installer test was rerun with the required pinned-checkout environment variable set (1/1). The first installer test invocation after stop failed only because that required environment variable was unset. Pytest emitted an asyncio fixture-scope deprecation warning and a cache-directory permission warning; the tests passed.

### Continuation conditions

This is a supervised partial reconstruction, not a successful supervised end-to-end reconstruction and not evidence of unattended completion. If resumed, restart the existing model-gateway compose stack, run the repository's pinned-upstream installer, and continue the same run using `-ContinueAfterSeedApproval -Polish`. Do not set `LR_REFINE_OBJECTS`; both targeted refinements have completed. Preserve the seed, State A/State B baselines, ledgers and current saved authoring recipe. The exact continuation launcher template remains in `supervision.md`.
