# Issue #30: first LiteReality-Agent run

## Latest continuation (2026-12-11)

The provider quota reset, and the saved custom-kitchen run resumed without repeating ingest, reconstruction, or seed. The run still does **not** meet Issue #30 acceptance: authoring ended `needs_repair`, and publish did not start. The current pipeline record is `ca5a2ea204ce4984855aa59d9ddf7d9c`.

| Stage | Latest status | Evidence |
|---|---|---|
| Preflight | Passed | Pinned checkout, Docker/Blender proxy and configured services were available through `run_pipeline.ps1`. |
| Ingest | Reused | 8.0 s; no new scan conversion, DINO inference or reference generation in the latest attempt. |
| Reconstruct | Reused | 108.4 s checkpoint; existing assets retained. |
| Seed | Reused | 76.6 s checkpoint; existing room recipe retained. |
| Author | Failed / needs repair | Latest attempt 903.0 s; an intermediate edit removed two required source instances, so strict validation rejected it. The working recipe and preview were restored from the preceding source-instance-complete snapshot. |
| Publish | Not started | No accepted room was produced. |

### Continuation failures and corrections

1. **Blender lookup failure (author preview).** The first direct CLI restart omitted the runner’s `BLENDER_PATH`, `LR_BLENDER_RUN_ROOT`, and pinned-upstream environment. The author tool searched Linux defaults and returned “Blender not found”; that attempt failed after 232.3 s. Restarting with `run_pipeline.ps1` restored the configured Docker Blender proxy and `--author-profile resume`. Ingest, reconstruction, and seed were reused.
2. **Slow/repeated agent exploration.** One saved-room author session used 32 tool calls, including 21 Reads, and ended when DeepSeek used its full 8,192-token output for reasoning without a tool call. A focused later author session completed in 8 calls / 229.7 s. The harness now treats focused acceptance repairs as saved-room sessions, hides directory-discovery tools, allows one bounded continuation, and gives recovery-specific instructions. File-tool tests also now protect the large room source against short rewrites and use atomic replacement.
3. **Visual acceptance failed.** At 320×240, six views and 16 EEVEE samples took 255.1 s. Support passed, but the visual review scored 3/10. The prior 64-sample pass at the same resolution took about 257 s, so lowering sample count alone did not speed this scene.
4. **Chair/stool identity conflict.** The visual reviewer called `Chair0` and `Chair1` phantom chairs. Their saved crop sheets show two small wooden stools, including stands for the kitchen appliances; the saved clustering result also describes them as stools. Removing them from `Room.py` made the visual finding look better locally but strict completeness then failed with `source_instance_missing_or_ambiguous` for both IDs. That repair was rejected. The last source/build snapshot with both identities was restored (Room.py SHA-256 `9a0c72f40485a6c75341cf80da20585327ac73d6479f2b6e3e19dfb61ab74712`), and the resume summary now clarifies that these objects must be represented as stools and retained.
5. **Preview quality/speed adjustment.** Author previews already use 240×180, ray tracing disabled, and 16 EEVEE samples. Strict acceptance was changed from 320×240 to 240×180 while keeping all six views and all validation thresholds. The latest strict attempt stopped at the source-instance check before rendering, so the 240×180 strict-render speedup has **not yet been measured**. A 240×180 author preview took 36.2 s, but its scene differed from the earlier preview, so this is not a controlled comparison.

### Runtime and usage snapshot

- The three additional CLI attempts took 232.3 s, 1,359.8 s, and 903.0 s (about 41 min 35 s combined). Ingest, reconstruction and seed checkpoints were reused on each resume.
- Across the cumulative append-only request ledger: 3,220 records, 3,173 successful and 47 failed; 147,842,222 input tokens, 2,480,526 output tokens, and 1,155,323 explicitly reported reasoning tokens. TUDA direct monetary cost is recorded as $0 under the configured student-access policy. The ledger contains 18 successful reference-image generations at $0.009 each ($0.162 total); the first report recorded nine ($0.081), so an additional $0.081 was spent across later attempts. No new reference images were generated in the latest attempt.
- CPU DINO did not rerun in the latest attempts; its existing run evidence remains 47 successful detections (647.8 s summed model time) and one embedding call (21.3 s).
- The 8× strict-render scale was installed in the pinned checkout but has not reached a completed strict render. TRELLIS/Modal invoice cost remains unknown wherever provider usage is absent from the log; no new TRELLIS job is attributable to the latest attempts.

### Last valid checkpoint and remaining blocker

The latest editable source and preview were restored from acceptance attempt `attempt-i4or6qzl/round_00`. That checkpoint compiled and passed support/finite-contact checks, but visual acceptance was 3/10 with ten findings. The current `Room.py`, `Room.glb`, layout, manifest and Blender scene were restored as a matching set. The latest failure is not a provider quota: the visual reviewer’s “phantom chair” wording conflicts with the scan’s two stool identities, and the author must represent the stools correctly while preserving source completeness. Storage, kitchen shelf, appliance identity/placement, and dish-rack fidelity findings also remain. No successful publish, final accepted room, or GLB is claimed.

No pipeline Python or Blender process remains. The shared model gateway and database containers remain running. A separate Testcontainers-labelled ParadeDB container was observed during cleanup and was not identified as a pipeline worker.

## Result

The initial run stopped during complexity classification when TUDA GPT2 reported its hourly request limit at `3000 of 3000`. After the quota became available, the continuation advanced through reconstruction and seed, but later stopped in authoring for the reasons documented above. Thus, the initial quota blocker was resolved; the complete pipeline remains unsuccessful.

## Stage status

| Stage | Status | Runtime | Attempts | Cost | Notes |
|---|---|---:|---:|---:|---|
| Preflight | Passed | Not separately timed | 1 | $0 | Pinned checkout and venv verified; CPU DINO, Docker/Blender, LiteLLM, provider selections, OpenRouter guard, TRELLIS auto and Modal lookup checked. |
| Ingest | Completed | 331.4 s reported for successful attempt | 7 | $0.081 OpenRouter | 106-frame extraction, layout, 11 crops, CPU DINO, object/chair/opening references completed. |
| Reconstruct | Blocked by provider quota | 42.8 s | 1 | $0 direct TUDA charge | 4 object classifications returned successfully; 7 failures reported 429; no routing manifest was emitted. |
| Seed | Not started | — | 0 | $0 | Reconstruction did not complete. |
| Author | Not started | — | 0 | $0 | No Room.py was authored. |
| Publish | Not started | — | 0 | $0 | No published scene or room GLB exists. |

## Evidence and usage

The ignored run directory contains the converted input, output/checkpoint state, `request_records.jsonl`, `dino_usage.jsonl`, console logs, `run-status.json`, and machine-readable `cost-report.json` at `experiments/litereality-agent-poc/runs/issue-30-custom-kitchen/`. The source scan remains in `backend/testdata` and generated run assets are excluded from Git.

- DINO ran locally on CPU: 47 successful detection calls over 47 images (647.8 seconds summed model runtime) and one successful embedding operation over 5 images (21.3 seconds). No DINO failures or external charge were recorded. The DINO completion fingerprint matched on resume, and later ingest reused the cache.
- OpenRouter produced 9 successful reference images (5 object references, one chair cluster reference, and 3 opening references). Logged cost was $0.009 each, $0.081 total. No image request failed. The configured $2 budget guard was not changed.
- TUDA logged 29 request records: DeepSeek layout/coding 3 (2 completed without usable tool output due to output-length termination; 1 failed with provider 429), Qwen layout vision 5 (3 success, 2 429), chair judge 1 success, and complexity classification 11 (4 success, 7 failed). For successful TUDA calls, 33,901 input and 11,512 output tokens are recorded across roles; 10,239 reasoning tokens were explicitly reported on the two truncated DeepSeek responses. Failed-call token usage is unknown. Direct monetary charge is $0 under the configured student-access policy; request/token use still consumed quota.
- TRELLIS generation did not begin. University service availability was checked and found unavailable; the configured automatic fallback and deployed Modal function passed lookup. No Modal call, FunctionCall ID, GPU runtime, or invoice cost was created. Actual TRELLIS cost is therefore not applicable to this attempt; Modal invoice data is unknown.
- No Blender authoring runtime, publish runtime, room-level visual quality, or geometry result is available because those stages did not start.
- Visual spot-check of the generated `Refrigerator0` reference: it is a clean, isolated, plausible two-compartment refrigerator image on black, with generic surface/detail styling. This only assesses one reference asset; it is not evidence of room appearance, 3D geometry, placement, or material quality.

## Failures and corrections

1. Ingest initially lacked `rtree` for RoomPlan wall-hole containment. Added the pinned dependency `rtree==1.4.1` to `requirements-physics.txt`; installed into the existing venv and verified with a focused smoke test.
2. Strict layout validation exposed the underside of a 0.16 m floor slab being used as the floor surface. It also exposed legacy review calls to a missing `claude` executable. The installer now targets the slab's top face, migrates only the unchanged extraction baseline, and routes review through the existing Deep Agents/LiteLLM integration. A bounded deterministic correction passed offline validation with zero layout and fidelity findings.
3. An early DeepSeek layout review used 8,192 output tokens, of which 8,191 were reasoning, and ended without tool calls. The layout reviewer was changed to obtain Qwen visual analysis first and keep the text-only agent output bounded. The subsequent provider rate limit prevented a live post-fix provider review.
4. Object reference generation initially stopped before network access because pinned upstream defaulted to `gpt-image-2`, despite the configured FLUX Klein model. The installer now derives the image default from the selected settings. The retry produced all nine expected references.
5. After ingest, TUDA again reported its explicit hourly request cap during Qwen classification. The pinned classifier previously persisted nothing until all object requests completed and submitted up to eight concurrently. The installer now defaults classification to one worker and atomically caches each successful per-object decision against its image/model/prompt/schema fingerprint. The gateway now stops immediately on explicit hourly/daily quota exhaustion while retaining bounded retry behavior for generic temporary 429 responses. These changes were syntax-checked and the quota handling has a regression test; no provider-dependent retest was made while the quota window remains unavailable.

## Verification

Targeted command (44 passed):

```powershell
& .\experiments\litereality-agent-poc\.venv\Scripts\python.exe -m pytest `
  experiments/litereality-agent-poc/model_gateway/tests/test_vlm_client.py `
  experiments/litereality-agent-poc/tests/test_trimesh_rtree_dependency.py `
  experiments/litereality-agent-poc/tests/test_layout_floor_surface.py `
  experiments/litereality-agent-poc/tests/test_layout_fidelity_clamp.py `
  experiments/litereality-agent-poc/tests/test_image_model_selection.py `
  experiments/litereality-agent-poc/deepagents_harness/tests/test_layout_review.py `
  experiments/litereality-agent-poc/deepagents_harness/tests/test_model_factory.py -q
```

The pinned checkout remains at `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`; the combined installer applied successfully on a repeated pass and the modified classifier passed `py_compile`. Tests cover the explicit quota stop, generic temporary 429 retry/Retry-After handling, floor surface, layout fidelity bound, model selection, Deep Agents review and dependencies. Pipeline completion and visual quality remain unverified.

## Resume

Use the same scan, output root, interpreter and command after TUDA service quota is available. The next run should reuse extraction, corrected layout, crops, DINO results and all reference images; classification resumes at the first incomplete routing stage. The previous classifier did not persist its four successful partial decisions, so those may need to be requested again once the quota resets. The new per-object cache will preserve each success from that point onward.

```powershell
$env:PYTHONUTF8='1'
$env:PYTHONIOENCODING='utf-8'
$env:LR_REQUEST_RECORDS='C:\Users\Jonas\code-repos\room-twin\experiments\litereality-agent-poc\runs\issue-30-custom-kitchen\request_records.jsonl'
$env:LR_DINO_USAGE_LOG='C:\Users\Jonas\code-repos\room-twin\experiments\litereality-agent-poc\runs\issue-30-custom-kitchen\dino_usage.jsonl'
& 'C:\Users\Jonas\code-repos\room-twin\experiments\litereality-agent-poc\.venv\Scripts\python.exe' -m litereality_agent.cli run `
  'C:\Users\Jonas\code-repos\room-twin\experiments\litereality-agent-poc\runs\issue-30-custom-kitchen\input' `
  --use-dino --strict --author-provider deepagents `
  --output-root 'C:\Users\Jonas\code-repos\room-twin\experiments\litereality-agent-poc\runs\issue-30-custom-kitchen\output'
```

The retry uses no `--force` option. Issue #30 remains open. Next improvements should follow new execution evidence: first determine why TUDA classified this account at its hourly cap; then evaluate the generated TRELLIS/procedural objects and author/publish stages after a complete room exists.

## Continuation and Blender rendering update — 2026-12-12

The resumed CLI used the existing custom kitchen input/output roots and no `--force`. Ingest, reconstruction and seed were reused from their completed checkpoints (8.0 s, 108.4 s and 76.6 s as recorded stage durations). The author stage stopped after 66.3 s; publish did not start. No new reference images were requested and the usage ledger records no additional cost.

### Rendering performance

The saved successful six-view measurement improved from 479.8 s to 34.48 s (92.8% lower elapsed time across the measured attempts). The fast comparison path uses EEVEE Next at 240x180, 4 samples, with ray tracing and shadows off. It still renders all six acceptance views and leaves strict geometry, support and physics thresholds unchanged. The images are flatter and blurrier, so this setting trades preview quality for speed. The latest resumed attempt did not produce a new render measurement because Docker became unavailable.

The long authoring stage remains a larger elapsed-time cost than the tuned six-view render: the preceding author pass took 1,085.8 s. The author agent/provider interaction and repair cycle, not the current render settings, is now the main observed time cost. Ingest/reconstruction/seed reuse prevents repeating the already-completed expensive input work.

### Latest failure and recovery

| Information | Description |
|---|---|
| Pipeline stage | Author, on the first resumed repair/render cycle |
| Error | Docker reported `permission denied while trying to connect to the docker API at npipe:////./pipe/docker_engine`; the identical render retry was then stopped by the harness. |
| Root cause | `com.docker.service` was stopped. Separately, the linked `visual_review.json` was unreadable, so the existing resume helper kept a stale summary and the author agent followed an obsolete Table1 correction. |
| Correction | `run_pipeline.ps1` now writes a safe summary from the current acceptance status and refuses evidence-free edits when the linked visual review is unreadable. The accidentally changed `Room.py` was restored from the saved `room_preview/build_room.py`; its SHA-256 exactly matches the last acceptance source fingerprint (`8ebbf37304546d141fa4b337b8b74e4b68bb7de80fb3145d7274930342d869dc`). The failed-attempt recipe was preserved as `Room.py.failed_author_resume_20261212.py`. |
| Verification | The restored source and saved build recipe hashes match. Docker probes confirm the engine is unavailable; `Start-Service` and `sc.exe start com.docker.service` both return access denied. |
| Checkpoint | Resumed from the last accepted room recipe; ingest, reconstruction and seed were reused. |
| Reused work | Converted scan, layout, crops, DINO results, reference images, reconstructed assets, seed room and last accepted author recipe. |
| Remaining limitation | Docker Desktop must be started with sufficient local rights, and the linked acceptance review must be readable before targeted visual repair can continue. |

No Python, Blender or Docker CLI worker remained after the failed attempt. Docker Desktop UI/backend processes remain, but the Windows service is stopped; these are not pipeline workers.

### Current state

- Preflight: inputs, pinned checkout and Python environment passed; Docker service check is blocked.
- Ingest: reused/completed.
- Reconstruct: reused/completed.
- Seed: reused/completed.
- Author: failed on unavailable Docker engine; last strict acceptance remains `needs_repair` (round 2, geometry/support pass, visual score 4/10 and visual pass false).
- Publish: not started.

The cumulative request ledger now contains 3,406 records: 3,359 successful and 47 failed; 151,783,459 known input tokens, 2,685,755 known output tokens, 1,287,882 reported reasoning tokens, and $0.162 confirmed model/reference-image cost. No new paid requests were made by the latest attempt. Failed-request token use remains unknown where the provider omitted it.

### Resume after Docker is available

In elevated PowerShell, start Docker Desktop's service (or start Docker Desktop normally and wait for its engine), then verify `docker info` returns server details. Resume from the existing checkpoint with:

```powershell
& ".\experiments\litereality-agent-poc\run_pipeline.ps1" `
  -Scan ".\experiments\litereality-agent-poc\runs\issue-30-custom-kitchen\input" `
  -OutputRoot ".\experiments\litereality-agent-poc\runs\issue-30-custom-kitchen\output" `
  -AuthorRenderResolutionDiv 8
```

This continuation is not a complete reconstruction: strict visual acceptance and publish remain outstanding.

### Regression verification and follow-up corrections

The first expanded offline test run exposed stale expectations for the new path-policy result and resume prompt; those assertions now check the intended `BLOCKED:` contract and one-finding budget. Its combined pinned-install test also exposed Windows long-path checkout failures and an installer mismatch between the acceptance render divisor and checkpoint patch. The test clone now enables Git long paths, and the installer recognizes the configured 8x acceptance render while preserving idempotence. A separate install edge case now handles the upstream gateway's `raise RuntimeError` path when deferring duplicate VLM work to the mandatory host-side gate.

Final relevant offline suites: **193 passed, 9 skipped** across `deepagents_harness/tests`, `model_gateway/tests`, `tests/test_upstream_integration.py`, and `tests/test_docker_blender_proxy.py`. A targeted PowerShell parser check also passed; `git diff --check` passed. The skipped tests are marked offline/environment dependent. Pytest emitted an existing `pytest-asyncio` default-loop-scope deprecation warning.

A final safeguard was added after the blocked resume: `run_pipeline.ps1` now probes the Docker Engine before launching any agent or model calls. Running the entry point against the stopped service correctly stopped at that preflight without entering the pipeline or making requests.
