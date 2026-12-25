# Issue #30 spatial fidelity follow-up

Date: 2026-12-12
Related: [Issue #30](https://github.com/Jonas-Maihoefer/room-twin/issues/30), [PR #47](https://github.com/Jonas-Maihoefer/room-twin/pull/47), base `feature/issue-30-first-pipeline-run`.

## Result

The kitchen seed is **not ready**. In the controlled offline run, pinned upstream deterministic repair rejects the kitchen candidate on fidelity limits; with model-dependent proposals disabled, the mandatory layout gate leaves three violations. No invalid seed was accepted. No full reconstruction, authoring, publishing or paid model call was run.

The comparison used a clean checkout at pinned upstream commit `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`, current Room Twin adaptations, identical shells/configuration, and disabled model proposals. The floor-surface correction was held constant. The Room Twin comparison emulated only the historical 0.59 m horizontal clamp. Custom kitchen was the target; official [`tea_room`](https://github.com/LiteReality/example-scans) was the compatibility control.

## Controlled layout results

| Kitchen | Upstream, no clamp | Historical Room Twin clamp |
|---|---:|---:|
| Violations before | 3 | 3 |
| Raw Storage0 horizontal displacement | 0.601 m | 0.601 m before clamp |
| Raw Storage0 depth | 0.7485 → 0.5085 m (−32.1%) | Same raw candidate |
| Decision | Fidelity rejected; baseline restored | Clamped to 0.590 m and accepted |
| Violations after | 3 | 0 |
| Final Storage0 center (m) | (−0.4021, 1.6633, −0.9495) | (−0.0043, 1.2276, −0.9495) |
| Final Storage0 size (m) | (1.3443, 0.7485, 0.9380) | (1.2605, 0.5085, 0.9380) |

The three remaining violations are Storage0 footprint 0.48 m off the floor plate, Storage0 footprint 0.11 m into Wall8, and Refrigerator0 overlapping Storage1 by about 0.04 m. The unclamped solver stops `agent_disabled`; a model-assisted correction followed by the same validation gate is still required. This proves the clamp changed this repair from rejection to acceptance.

Table1 remains exactly at center `(1.0974, 0.3202, −1.0395)` m, size `(1.1898, 0.8805, 0.7581)` m and yaw `−134.08°`. In `tea_room`, both variants start with 3 violations and deterministically finish with 0; Storage3 and Dishwasher0 size repairs and all extracted geometry agree. The official shell has 11 walls, 2 openings and 12 objects. Door0 is on Wall10, offset 3.6202 m, 0.767 × 1.9796 m, sill 0. Window0 is on Wall10, offset 1.892 m, 1.4807 × 0.8392 m, sill 1.2955 m. The clamp did not affect this example.

Per-object solver states: [`layout_comparison.json`](diagnostics/layout_comparison.json). Clean extraction outputs: [`kitchen-upstream.json`](diagnostics/kitchen-upstream.json), [`kitchen-room-twin-final.json`](diagnostics/kitchen-room-twin-final.json), [`tea-upstream.json`](diagnostics/tea-upstream.json), [`tea-room-twin-final.json`](diagnostics/tea-room-twin-final.json).

## Confirmed extraction cause

Pinned `extract_shell.py` inferred dimensions only from lengths of the `matrix_world` basis columns, assuming unit-box meshes. Kitchen USDZ geometry disproves that assumption: transform columns are approximately unit length while local mesh vertices encode actual dimensions. Door0 local dimensions are 0.7351 × 2.2353 × 0.08 m; Door1 are 0.9219 × 2.2208 × 0.08 m. The pinned extractor therefore emitted both as 1 × 1 m. It likewise reduced the kitchen wall/object dimensions to 1 m boxes.

| Element | Local mesh bounds (m) | Parent association | Correct semantic measurement |
|---|---|---|---|
| Door0 | 0.7351 × 2.2353 × 0.08 | `Wall_6_grp` / Wall6 UUID | Wall6; offset 0.4223 m; width 0.7351; height 2.2353; sill 0 |
| Door1 | 0.9219 × 2.2208 × 0.08 | `Wall_0_grp` / Wall0 UUID | Wall0; offset 2.3783 m; width 0.9219; height 2.2208; sill 0 |
| Window0 | 1.5027 × 1.4592 × 0.08 | `Wall_0_grp` / Wall0 UUID | Wall0; width 1.5027; height 1.4592; sill 0.832 |
| Table1 | 1.1898 × 0.7581 × 0.8805 | object mesh | center `(1.0974, 0.3202, −1.0395)`; semantic size `(1.1898, 0.8805, 0.7581)` |
| Storage0 | 1.3443 × 0.9380 × 0.7485 | object mesh | original center `(−0.4021, 1.6633, −0.9495)`; semantic size `(1.3443, 0.7485, 0.9380)` |

Mesh geometric centers can differ from origins (doors have a 0.04 m local depth-center offset); full `matrix_world` includes parent transforms. The extraction patch uses local vertex bounds, full world transforms for centers, and local extents times world scale for size. To preserve RoomPlan wall centerlines despite asymmetric wall meshes, horizontal/depth bounds-center offsets are not applied to wall origins; wall height still comes from mesh extents. All 9 kitchen wall endpoints then match RoomPlan-derived `layout_baseline.json`. Door asset paths and parent associations are correct (Door0→Wall6, Door1→Wall0); bad asset mapping is not the cause. The official example remains identical under extraction, including scaled/normalized mesh behavior.

Detailed Blender and RoomPlan evidence: [`kitchen_usdz_mesh_inspection.json`](diagnostics/kitchen_usdz_mesh_inspection.json). Kitchen floor top is z=−1.4185 m and ceiling z=1.0535 m. The prior investigation’s seed door shifts (Door0 0.355 m, Door1 0.878 m) are real, but this extraction experiment does not prove that the extraction defect alone caused those later seed center shifts; exact seed assembly causation remains unresolved.

## Reporting diagnosis

The saved layout report’s zero movement resulted from a repaired checkpoint entering the early-return path. That invocation compared the checkpoint shell with itself and visualized identical inputs, so it reported only the latest invocation rather than cumulative change from extraction. The installer now retains distinct `original_extracted`, `invocation_input`, `raw_proposed`, `accepted_repaired`, `final`, and `cumulative_from_original` snapshots with per-object center/size deltas; the HTML visualizer uses original baseline to current geometry. Rejected proposals remain separate. Existing historical baseline files are not replaced with modified geometry.

## Changes and deviations

- Removed `_room_twin_clamp_fidelity()` and its installer patch. Exact legacy patches migrate away from already adapted installations; ambiguous source fails safely; installation is idempotent.
- Restored upstream fidelity rejection and kept original 0.6 m horizontal, 0.08 m vertical and category dimension thresholds, collision/support checks and validation gate. Retained the existing floor-surface correction.
- Corrected generic vertex-mesh geometry extraction, parent-aware centers and wall-centerline handling; persisted raw semantic SHELL as `semantic_shell.json` before layout adoption.
- Added cumulative geometry diagnostics and offline regression coverage. No layout algorithm was redesigned or global threshold tightened.

The original upstream exporter files were unmodified before this issue; the confirmed mismatch was the unit-mesh assumption versus the kitchen USDZ. The clamp removal restores upstream behavior; mesh extraction and report improvements are intentional Room Twin adaptations.

## Seed, reuse and invalidation

No diagnostic seed was compiled because the unchanged layout gate rejects the kitchen deterministic candidate. Existing Table1 geometry remains compatible. The Storage0 reconstructed asset was generated downstream of the displaced/reduced bbox and must be checked, and likely invalidated/reconstructed after a future accepted layout based on the corrected source box. Door mappings are valid, but prior 1 × 1 m opening geometry and all seed/authoring/publish outputs derived from it need rebuilding. No FLUX, TRELLIS or procedural assets were regenerated. This branch does not contain a validated seed.

## Validator-facing schema and coordinates

`semantic_shell.json` records wall centerline endpoints, centerline height/thickness, floor/ceiling, wall-associated opening records (wall ID, offset along centerline, width, height, sill), and object records (ID/category, center, size, yaw). `layout_report.json` adds `geometry` snapshots named above; deltas are meter vectors plus horizontal/vertical displacement and moved/resized object names. A rejected proposal is not conflated with accepted/final geometry.

Coordinates are meters. RoomPlan/ARKit `(x,y,z)` maps to Blender `(x,−z,y)` (Blender Z-up); shell X/Y are plan coordinates and yaw is degrees about Blender Z. Opening offsets measure along the associated wall centerline from its start endpoint. Wall associations follow RoomPlan wall UUIDs through the USDZ hierarchy.

## Verification

- Clean pinned installation and repeated adapted installation succeeded.
- Targeted restoration/layout diagnostics: 6 passed.
- Full offline upstream integration module: 57 passed, 2 warnings (25.49 s). The first attempt lacked OpenCV in the test environment; rerun with ephemeral `opencv-python-headless` passed.
- Direct Blender 4.2.3 extraction completed on kitchen and official tea_room in disposable diagnostic directories.
- `git diff --check` passed.

No paid service was used. The outstanding blocker is an explicitly reviewed Storage0/Refrigerator0 correction that passes the original mandatory layout validation gate.
