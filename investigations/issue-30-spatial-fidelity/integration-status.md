# Issue #30 spatial fidelity integration status

Status: partial; the kitchen remains blocked at the existing layout gate.

## Code changes

- The pinned installer adds fail-closed stage hooks for ingest, reconstruct, seed, author and publish. Reuse now requires an attestation matching the original baseline, source/output hashes, validator, policy and pinned upstream revision.
- RoomPlan baselines are create-once, fingerprint the original RoomPlan/USDZ/mesh, explicit identity and attachment maps, and all 106 RGB-D image/pose/depth/confidence sets. Candidate recipes are read as Python AST literals; recipe code is never executed.
- Seed/author/publish gates require both a recipe and compiled `room_layout.json`/manifest plus a `Room.blend` fingerprint. AABB-only compiled data is insufficient under strict policy and fails closed.
- The supported `run_pipeline.ps1` invocation now stops at seed. `-ContinueAfterSeedApproval` is the explicit later continuation path.
- Fixed a validator schema bug: zero-thickness RoomPlan walls were classified as invalid positive-volume objects, which created false blocking baseline errors.
- A rejected seed/author/publish recipe is retained under the spatial-fidelity rejected-candidate folder and the preceding recipe is restored.

## Kitchen findings

The saved production artifacts were read only. The current seed recipe is not spatially faithful:

| Entity | Source-to-seed recipe evidence | Finding |
| --- | --- | --- |
| Table1 | 0.000027 m center displacement; all dimension changes under 0.007% | Preserved in the seed |
| Storage0 | 0.589971 m horizontal displacement; depth −32.07%; oriented wall gap changes by 0.683 m | Fails strict policy and wall attachment |
| Door0 | 0.000096 m total center displacement; width +36.03%; height −55.26% | Incorrect opening dimensions |
| Door1 | 0.883947 m horizontal displacement; height −54.97%; orientation differs by 90.00° | Incorrect opening geometry and position |

Compiled seed comparison independently reports Door0 at 0.358101 m, Door1 at 0.879429 m, and Storage0 at 0.583222 m from the RoomPlan centers. Its `room_layout.json` contains world AABBs and cannot prove local dimensions, orientation, or full hierarchy transforms; strict compiled validation remains blocked by missing evidence.

The Storage0 floor overrun (~0.48 m), Wall8 penetration (~0.11 m), and Refrigerator0/Storage1 overlap (~0.04 m) remain unresolved. The source has an explicit Storage0-to-Wall8 relationship and the baseline face gap is already −0.108 m. The existing collision model reasons over simplified bounding boxes, so the reports do not establish whether these are physical solids or representation artifacts. No unconditional collision exception or spatial approval was added. The deterministic repair's 0.601 m move and 32.1% depth reduction were correctly rejected by the upstream fidelity gate; the removed historical clamp must stay removed.

Confirmed related causes from the merged investigations:

- The original USDZ extractor assumed unit-box mesh vertices and derived dimensions from transform scale. The kitchen USDZ stores object extents in mesh vertices; this caused both doors to become 1 × 1 m. PR #50 fixes extraction, but the saved seed still reflects stale downstream geometry and requires safe checkpoint migration/rebuild.
- The earlier authored Table1 drift (~3.248 m with unauthorized size changes) came from room authoring changing source placement without an integrated original-baseline gate. The current saved seed Table1 remains unchanged.
- Door0/Door1 downstream position drift is measured, but its precise seed-assembly cause is not established by the saved evidence.
- The first strict comparison exposed and fixed the zero-thickness-wall schema defect; the recomputed strict reports still fail on measured geometry and unavailable compiled-scene evidence.

## Verification and blockers

- `py_compile` for the validator and installer: passed.
- Spatial fidelity, layout restoration and floor-surface regression suites: 57 passed.
- Combined suite including pinned upstream integration: 112 passed, 5 failed. The failures are legacy runner integration tests that execute spatial pipeline stages without the now-required `LR_SPATIAL_FIDELITY_ROOT`; those fixtures need source-baseline/evidence setup or explicit assertions for the new fail-closed behavior.
- No production migration or replay was run. Existing authoring and publish artifacts were preserved. No new external inference requests were made.
- No corrected seed or strict-passing compiled report exists. Do not resume at authoring until a corrected seed has been generated and manually inspected.

Current read-only investigation paths are under `experiments/litereality-agent-poc/runs/issue-30-custom-kitchen/`; temporary comparison reports were written under `%TEMP%` and are not pipeline checkpoints.
