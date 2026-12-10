# Issue #30: first LiteReality-Agent run

## Result

The first full pipeline run did **not** complete. The selected input was the converted Room Twin custom kitchen scan (`scan_2026-11-18_13-00-43`, 106 frames). Ingest completed, but reconstruction stopped during complexity classification because TUDA GPT2 explicitly reported its user hourly request limit at `3000 of 3000`. The response supplied a one-second retry hint; this is a provider quota window, not the LiteLLM virtual key's local RPM/TPM limit. The reset time is unknown. No more provider requests were made after that checkpoint.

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
