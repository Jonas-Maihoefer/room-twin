# Office Room supervised LiteReality run

**Run:** `office-room-supervised-20261214-01`

**Branch:** `codex/office-room-supervised`

**Pinned upstream:** `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`

## Result

The run does not have an accepted room seed or final `Room.glb`. The original extracted geometry is still the fidelity baseline. A prior seed moved `Chair1` and `Table1` about 145 mm from that source. The repaired runtime now enforces the required 5 mm maximum and rejects that candidate. It leaves the spatial conflict visible and blocks checkpoint publication rather than recording a passing layout.

The geometry evidence is conflicting: with the current extracted wall/floor boxes, Table1 extends 80 mm beyond the floor footprint and intersects `Wall7` by 220 mm. The linked Chair1/Table1 repair clears those proxy conflicts but changes the source position by 145 mm. Available RGB evidence does not establish whether the object boxes or architectural geometry need correction. This remains unresolved for human review; no position was chosen or approved in this run.

The old seed/author outputs were preserved under `output/office_room/.layout-migrations/bb29909900dfb43b3e7/`; the migration journal and diagnostic are in the run output. The top-level pipeline stage state is empty after downstream invalidation. The current layout diagnostic is in [layout-conflict-diagnostic.json](layout-conflict-diagnostic.json).

## Changes and validation

- The pinned runtime installer now patches the layout repair threshold to 5 mm and increments the layout policy version so incompatible checkpoints cannot be reused.
- Checkpoint migration restores only fingerprint-matched pre-layout objects, invalidates downstream stages, and quarantines stale scene outputs.
- The VLM client no longer disables Qwen3.5 reasoning for visual calls. Qwen3.5's model card says it thinks by default; `enable_thinking=False` explicitly selects its non-thinking mode ([official model card](https://huggingface.co/Qwen/Qwen3.5-397B-A17B/blob/7f74e137107f2d2e056d995ef37f898a1f270d8d/README.md)). The successful refreshed checks recorded visual reasoning tokens.
- Legacy `Table0` and `Wall1_Door_0` were fully revalidated: GLB probe, physics and visual completeness passed; their checkpoints were published.
- Saved visual checks in [visual-revalidation-thinking.json](visual-revalidation-thinking.json): Table0, Wall1_Door_0 and Wall5_Window_0 passed. Table1 failed because its rendered model is missing the reference's clear horizontal support beam between the legs. Its recipe remains on disk; no checkpoint was published for this failed visual gate.
- Standalone focused VLM client tests: **32 passed**.
- Final offline regression suite with the pinned checkout set: **312 passed, 1 skipped** in 25.27 s. The skipped fixture requires `LR_BLENDER_BIN` for offline Blender integration. The complete result is recorded in [tests-final-thinking.log](tests-final-thinking.log).

Earlier visual judgments, including the first pass recorded for Table0 and the door, used a request body that explicitly disabled Qwen3.5's reasoning. They are superseded by the refreshed visual judgments for these four assets. The VLM request details are in [vlm-revalidation-thinking.jsonl](vlm-revalidation-thinking.jsonl).

## Assets and costs

Reusable validated files are under `output/office_room/scene_init/obj_stage/reconstructed_objs/`. The retained assets include two Modal chair groups, Table0, Table1, the door and the window. Table1 is not visually complete; the other three saved reference checks listed above pass. The original Table1 recipe and renders are retained for repair.

- Image-generation ledger: **$0.072 billed** across eight image attempts.
- Modal ledger: **$0.260183471 estimated/admitted**, with zero open commitments. This estimate is not a provider invoice.
- TUDA VLM and procedural requests: **$0 recorded** under the configured student-access policy. The provider invoice was not independently checked.
- No new generated images, procedural assets or Modal jobs were requested during this continuation.

## Next decision

Before a scene seed can be accepted, review the source evidence and determine whether the `Wall7`/floor geometry or the linked Chair1/Table1 location should be corrected. Preserve the 5 mm limit. Separately, rebuild Table1 from its saved recipe to add the crossbar, then rerun the probe, physics and visual completeness gates. After those checks, resume the pipeline only through the seed stage and inspect the resulting room before accepting it. No human seed approval was supplied during this run.
