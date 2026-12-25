# Issue #30 / PR #47 — spatial fidelity investigation

**Investigation date:** 2026-12-12  
**Scope:** Read-only examination of the RoomPlan source, saved pipeline stages, installed pinned LiteReality-Agent checkout, and PR #47 history. No pipeline stage was run.

## A. Executive summary

The deviations have different causes and do not share a global ARKit/Blender transform error.

- **Large Table1:** Correctly extracted and correctly positioned in the seed. It first becomes clearly wrong in the current authoring recipe: the author moved it **3.248 m horizontally**, lowered it **10.4 cm**, and reduced its local box from **1.190 × 0.881 × 0.758 m** to **0.580 × 0.480 × 0.550 m**. The resulting scene still contains a Table1 mesh; it is displaced, undersized, and visually block-like, not absent or merely hidden. This current error postdates the seed. The obsolete Table1 repair mentioned in the run report was saved separately and then restored; its hash differs from the current accepted recipe.
- **Kitchen counter/cabinet (Storage0):** The original RoomPlan box is near Wall8. The saved layout output moved it **0.590 m** and reduced its depth by **32.1%**. The accepted seed is about **0.583 m** from the original center and **0.339 m** from the source Wall8 line. The author then moved it another **0.928 m**; the current center is **1.448 m** from source and **1.114 m** from Wall8. It is no longer wall-adjacent. The 0.590 m layout result sits at the installer clamp’s 0.59 m limit and passed the 0.60 m fidelity rule. Clamp participation is **strongly supported**; the discarded pre-clamp proposal is unavailable, so it cannot be proved that the raw proposal exceeded 0.60 m and was changed from rejected to accepted.
- **Doors:** The archive and manifest map each door to the correct parent wall and asset. Their first saved spatial divergence is already in the seed scene: Door0 is **0.355 m** off in plan and Door1 **0.878 m** off. The seed recipe’s wall-relative offsets do not agree with the source centers. Authoring then compounds the error: final Door0 is **0.580 m** and Door1 **1.994 m** from their RoomPlan centers. They remain attached to the *edited* walls, which is not evidence that they remain at the measured locations. The exact point inside USDZ shell extraction/seed recipe generation that first produced the bad offsets is unresolved because no intermediate extracted shell JSON was persisted.
- **Other authoring changes:** Table0 moved **1.308 m**, Storage1 **1.846 m**, and Chair1 **2.698 m** from their RoomPlan centers. All nine wall identities remain, but the authored shell changes several wall endpoints and lengths. The floor’s top remains at the correct **−1.4185 m** Blender Z.
- **Input omissions:** The original JSON lists stairs and an opening, but neither appears as a geometry entry in the source USDZ archive. They were therefore missing before LiteReality-Agent extraction; the downstream pipeline cannot reconstruct geometry absent from that USDZ.
- **Validation:** Layout checks compare boxes against collision/support/fidelity rules, not photographic identity or wall attachment. Author checks confirmed retained IDs and finite support, not positions against RoomPlan. The latest strict visual review is **4/10**, needs_repair; publish never started.

## B. Pipeline artifact inventory and revision

### Source and run provenance

| Item | Artifact / value | Status |
|---|---|---|
| Apple source | backend/testdata/room.json, room.usdz, mesh.obj, frames.json, and test_frames/ | Original input; 106 frames. metadata.json records iPhone/iOS 27.2.1, metres, and ARKit Y-up. frames.json stores column-major poses, 1920×1440 RGB and 256×192 depth. mesh.obj has 144,734 vertices / 259,479 faces grouped by coarse class (wall, floor, ceiling, door, table, seat, window, none); it has no RoomPlan UUIDs or storage/stairs/opening class, so it cannot establish per-instance identity. |
| Converted scan | experiments/litereality-agent-poc/runs/issue-30-custom-kitchen/input/ | Converted 106/106 frames; reused on resumed attempts. |
| Current pipeline record | Run ID ca5a2ea204ce4984855aa59d9ddf7d9c, output/input/.litereality/pipeline.json | Latest attempt reused ingest/reconstruct/seed; author failed before a new compile; publish absent. |
| Run status | experiments/litereality-agent-poc/runs/issue-30-custom-kitchen/run-status.json | Records upstream revision 28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1, branch feature/issue-30-first-pipeline-run, conversion passed, 106/106. This file retains the original initial-run statuses and is historical for later stage state. |
| Effective stage config | output/input/.litereality/pipeline.json | Ingest reused (use_dino=true, CPU); reconstruct reused (trellis_backend=auto, fast); seed reused; author resume, Deep Agents, 2 repair rounds; publish not started. |
| Issue / PR | Issue #30; PR #47 | Both open; PR head 7a2184cb260acd3f99aa912776a765583f4a32f9; not merged. Local branch commits: 0351623, c4c0572, 8dc2630, 7a2184c. |
| Pinned upstream | %LOCALAPPDATA%\Temp\room-twin-litereality-agent-28ffe1fd, HEAD 28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1 | Checkout is locally patched/dirty by the repeatable installer. room_ops/export/extract_shell.py, export_room.py, and compile/build_room.py are unmodified relative to the pin. install_upstream.py adds the layout clamp in this run’s installed pipeline/scene_init/layout/converge.py. |

### Spatial checkpoints

| Checkpoint | Path | Interpretation |
|---|---|---|
| Extracted furniture | output/input/scene_init/obj_stage/object_init/input/scene_data/input/objects.extracted.pkl | Fresh source geometry, 2026-12-11 11:59. Seven USDZ furniture entries. |
| Historical pre-layout copy | .../objects.pre_layout.pkl | Older timestamp (2026-12-10); content matches extracted objects. Do not treat its timestamp as the latest execution. |
| Layout baseline | .../layout_baseline.json | Source-coordinate baseline used for layout fidelity. |
| Post-layout furniture | .../objects.pkl, layout_shell.json, layout_validation.json, layout_report.json, layout.html | Saved post-layout geometry. objects.pkl and layout_shell.json show real changes despite the report/HTML stating zero moved/resized. |
| Merge review | .../merge_review.json | No objects merged. |
| Seed recipe and build | output/input/scene_init/scene_stage/room_init/room/Room.py, room_preview/Room.blend, room_preview/room_layout.json, room_preview/manifest.json | Seed checkpoint created 2026-12-11. Table1 remains at its measured box; the compiled scene layout provides its actual mesh bounds. |
| Current accepted author recipe/build | output/input/realism_authoring/room/Room.py, room_preview/build_room.py, room_preview/Room.blend, room_preview/room_layout.json, room_preview/manifest.json | attempt-d2o1wqan/round_02; current acceptance says needs_repair, visual 4/10. Recipe SHA-256 8ebbf37304546d141fa4b337b8b74e4b68bb7de80fb3145d7274930342d869dc; Room.blend SHA-256 79c417556e3ffccfebaed060edc5e3be3d5db5c20b6b278c02344e8d6cc0063a; room_layout.json SHA-256 ce4bb6ba9f226e09e9b0ad1d800972d19541856910b5cfa05c3f8240991df67e. |
| Latest failed continuation | run-status.json, output/input/realism_authoring/room/Room.py.failed_author_resume_20261212.py, acceptance pointer in room_preview/author_acceptance.json | Run ID above stopped at author due Docker pipe permission failure. Its preserved failed recipe has SHA bea28c7d... and is not the current recipe; restored Room.py matches the accepted source fingerprint. No new Blender build was produced by that failed continuation. |

Key related artifacts include output/input/scene_init/obj_stage/manifest.json (asset mapping), output/input/scene_init/scene_stage/room_init/room/manifest.json (packed assets), output/input/realism_authoring/room_preview/author_acceptance.json, and the linked acceptance validation.json / visual_review.json under acceptance/attempt-d2o1wqan/round_02/.

## C. Per-object spatial transformation history

Coordinates below use the common Blender frame, metres, plan (X,Y) and vertical Z. Source ARKit points were converted as (x,y,z) → (x,−z,y). Source dimensions are RoomPlan local dimensions; Blender layout sizes are (width, depth, height). “Yaw” is about Blender Z.

### Dining Table1 — RoomPlan UUID F9D740F5-2A86-4F5A-9FEB-85763749ECAF

This ID is matched by its exact RoomPlan dimensions and transform, not by assuming an index: its 1.189792 × 0.758052 × 0.880512 m record matches Table1 in the extracted pickle. The frame-28 crop clearly shows the large wooden dining table with cookware; the DINO-ranked crops depict the same table.

| Stage | ID | Position (X,Y,Z) m | Dimensions (local W×D×H) m | Yaw | Δ horizontal from source | Finding |
|---|---|---:|---:|---:|---:|---|
| RoomPlan JSON | UUID above | (1.0974, 0.3202, −1.0395) | (1.1898, 0.8805, 0.7581) | −134.08° equivalent | 0 | Original measured box. |
| Extracted / pre-layout | Table1 | same | same | −134.08° | 0 | Geometry and ID correctly extracted; no merge. |
| Post-layout | Table1 | same | same | −134.08° | 0 | No table movement or resizing here. |
| Seed recipe / compiled seed | Table1 | (1.0974, 0.3202, −1.0395) | (1.1898, 0.8805, 0.7581) | −134.08° | <0.001 | Actual world AABB is 1.4602 × 1.4672 × 0.7581 m due to the rotated footprint; no scale loss. |
| Current author recipe / compiled room | Table1 | (−1.8750, −0.9880, −1.1435) | (0.5800, 0.4800, 0.5500) | −134.08° | **3.248 m** | −10.4 cm vertical shift; width −51.3%, depth −45.5%, height −27.5%. Current world AABB is 0.7483 × 0.7506 × 0.5500 m. Mesh exists but visual review calls it a simple block lacking legs. |

The object manifest maps Table1.glb to Table1; the asset is procedural, not TRELLIS. The generated reference is a generic legged dining table, while the actual compiled mesh is block-like. The saved visual review calls out Table1’s simple block geometry. That is a reconstruction-quality issue in addition to the authoring position/scale error.

### Kitchen counter/cabinet — RoomPlan Storage0, UUID 8075C8EF-5C88-4CE7-8A81-976DCF31DD71

The crop for Storage0 (frame 64) shows the cabinet/drawer assembly. Its original center is 26.6 cm from source Wall8; its post-layout/seed position is 32–34 cm away; the authored current position is 1.114 m from the source/current Wall8 line. The authored local depth remains the reduced 0.5085 m, leaving approximately 0.86 m from the wall line to the near face (before wall thickness).

| Stage | ID | Position (X,Y,Z) m | Dimensions (local W×D×H) m | Yaw | Δ horizontal from source | Wall distance / finding |
|---|---|---:|---:|---:|---:|---|
| RoomPlan JSON | UUID above | (−0.4021, 1.6633, −0.9495) | (1.3443, 0.7485, 0.9380) | 45.92° | 0 | 0.266 m to source Wall8. |
| Extracted / pre-layout | Storage0 | same | same | 45.92° | 0 | Correctly extracted. |
| Post-layout | Storage0 | (−0.0043, 1.2276, −0.9495) | (1.2605, 0.5085, 0.9380) | 45.92° | **0.590 m** | Wall distance 0.323 m. Width −6.2%, depth −32.1%, height unchanged. No merge. |
| Seed compiled | Storage0 | (−0.0096, 1.2319, −0.9495) | AABB (1.2316, 1.2506, 0.9380) | 45.92° | 0.583 m | Center differs from layout shell by ~6 mm due to box/mesh placement; distance to seed Wall8 line 0.339 m. |
| Current author recipe / compiled room | Storage0 | (0.0977, 0.3103, −0.9495) | local (1.2605, 0.5085, 0.9380); AABB (1.2316, 1.2506, 0.9380) | 45.92° | **1.448 m** | Additional author movement 0.928 m; distance to edited Wall8 line 1.114 m. Wall attachment lost. |

### Doors

RoomPlan parent IDs agree with USDZ archive paths and asset manifest:

- Door0 UUID 2A1094D7-57BF-4904-872A-3AC1272E2A78 → parent Wall6 UUID FB821B57-6215-48C8-A1CB-A65908FFF0CA → archive assets/Mesh/Walls/Wall6/Door0.usda → Wall6_Door_0.glb → Door0.
- Door1 UUID 22483471-26C9-45E9-9887-A84E6043A455 → parent Wall0 UUID 7A1DEAB6-5EDC-42E8-AD98-A401C31632D9 → archive assets/Mesh/Walls/Wall0/Door1.usda → Wall0_Door_1.glb → Door1.

The names are not swapped. The original source wall-relative offsets, calculated from baseline wall starts and the converted measured centers, are Door0 **0.422 m** on Wall6 and Door1 **2.378 m** on Wall0. The saved seed recipe instead says Door0 offset **−0.2655 m** and Door1 offset **0.4999 m**. Its openings are both 1.0 × 1.0 m with negative sill values; these do not match RoomPlan door dimensions.

| Stage | ID / wall | Center (X,Y,Z) m | Source dimensions / opening values | Horizontal displacement | Finding |
|---|---|---:|---:|---:|---|
| RoomPlan | Door0 / Wall6 | (−2.1014, −1.1871, −0.3009) | 0.7351 × 2.2353 m | 0 | Parent UUID and archive path agree. |
| Seed SHELL | Door0 / Wall6 | offset −0.2655, width/height 1.0/1.0, sill −0.1183 | — | — | Offset differs from measured 0.422 m; compiled door center (−2.4559,−1.1946,−0.2508), 0.355 m plan error; center is 0.253 m from seed wall. |
| Current author / compiled | Door0 / edited Wall6 | (−2.5841,−0.8664,−0.3185) | shell width 0.9, height 2.0, sill 0; mesh AABB 0.9001 × 0.7945 × 2.2 | **0.580 m** | Current wall centerline gap 0.025 m; attached to edited wall, still wrong versus source. |
| RoomPlan | Door1 / Wall0 | (1.1076, −2.0610, −0.3081) | 0.9219 × 2.2208 m | 0 | Parent UUID and archive path agree. |
| Seed SHELL | Door1 / Wall0 | offset 0.4999, width/height 1.0/1.0, sill −0.1256 | — | — | Offset differs from measured 2.378 m; compiled center (1.7185,−1.4304,−0.2581), 0.878 m plan error. It lies on the seed Wall0 line, but both are wrong in absolute position. |
| Current author / compiled | Door1 / edited Wall0 | (2.5472,−0.6813,−0.3185) | shell width 0.9, height 2.0, sill 0; mesh AABB 0.7882 × 0.8075 × 2.2 | **1.994 m** | Current wall centerline gap 0.006 m; attached to edited wall, still wrong versus source. |

Door object centers and compiled bounds come from the saved seed/current room_layout.json exports. The seed-to-current displacement is another 0.352 m for Door0 and 1.117 m for Door1. The source-to-current orientation follows the edited wall. No common global transform can account for the difference: Table1 is exact in the seed while both doors are already displaced.

## D. Root-cause findings

### 1. Dining table moved and shrunk during authoring — **confirmed**

- **Last known correct:** seed Room.py / seed room_layout.json; Table1 center and local dimensions match the RoomPlan box.
- **First known incorrect:** current accepted author recipe realism_authoring/room/Room.py; compiled realism_authoring/room_preview/room_layout.json confirms its actual bounds and center. Current recipe hash matches the accepted checkpoint hash.
- **Responsible operation:** saved authoring edit to the embedded SHELL["objects"]["Table1"] values (current Room.py lines 2163–2166), consumed by _load_shell() and rebuilt by the pinned compile/build_room.py (_load_shell around line 597; embedded SHELL takes precedence; object boxes rebuilt around lines 655–720; asset fit around 758 onward).
- **Causal evidence:** seed/source values match; current source values and compiled bounds agree on displacement and reduced size. Table1.glb is present and mapped to Table1; not hidden or outside merely because of wireframe display. Visual review says the object is block-like.
- **Propagation:** current Room.blend and current room_layout.json are from the same 2026-12-12 01:19 build. The later failed resume was restored from this source and did not compile a new scene.
- **Why validation missed it:** completeness verified IDs, support verified contact with floor/surfaces, and no check compared the authored box against the original RoomPlan center/size. Visual acceptance detected geometry quality but did not pass the scene.

### 2. Storage0 counter moved toward the room in layout, then further in authoring — **strongly supported / confirmed state changes**

- **Last correct:** objects.extracted.pkl / objects.pre_layout.pkl match source center and dimensions.
- **First incorrect:** post-layout objects.pkl / layout_shell.json persist the 0.590 m move and 32.1% depth reduction; seed carries that state. Current authoring adds 0.928 m more.
- **Responsible operations:** layout solve()’s deterministic repair(shell) and patched _room_twin_clamp_fidelity() in installed pipeline/scene_init/layout/converge.py, then a later author edit to current SHELL["objects"]["Storage0"] (current Room.py lines 2151–2154).
- **Clamp:** install_upstream.py lines 582–608 inserts _room_twin_clamp_fidelity(..., max_horizontal=0.59) immediately after deterministic repair. Upstream fidelity_errors() rejects horizontal shifts greater than 0.60 m, vertical shifts over 0.08 m, and size changes beyond 15% for table/chair/bed categories or 35% for other categories. The saved 0.58997 m position is at the clamp cap within serialization rounding; the 32.1% storage depth reduction remains under the non-furniture 35% limit. Layout validation passed with 0 errors. Thus the clamp path is strongly implicated and the resulting near-limit repair was admitted. No pre-clamp object proposal or decision trace survives to prove that it reduced a >0.60 m raw candidate, so the exact “rejected before / accepted after” counterfactual remains unresolved.
- **Misleading layout record:** layout_report.json and layout.html say before=0, after=0, no moved/resized objects; HTML even says “nothing to repair.” This conflicts with the source-to-objects.pkl delta and shows that these saved summary artifacts do not describe the measured output change. merge_review.json confirms no merge; merging did not create this displacement.
- **Why validation missed it:** the source-baseline rule permits up to 0.60 m and up to 35% for storage; it does not preserve counter-to-wall attachment. The post-layout box is collision-free under its own repaired geometry. Later authoring is not checked against the original measured box.

### 3. Door locations first diverge in the seed and are worsened by authoring — **seed divergence confirmed; exact upstream operation unknown**

- **Last correct:** original room.json/USDZ centers, dimensions and parent IDs. The source USDZ archive paths and manifest preserve correct Door0/Wall6 and Door1/Wall0 relationships.
- **First incorrect checkpoint:** seed Room.py/compiled room_layout.json. Seed SHELL offsets and sizes conflict with source-relative values; Door0 also loses wall contact by 25.3 cm. Door1 is attached to the seed wall line but displaced 87.8 cm from source.
- **Responsible interval:** USDZ shell extraction and initial embedded-SHELL/seed generation. In pinned source, room_ops/export/extract_shell.py maps archive path to parent wall (lines 96–106) and computes offset as (door_center − wall_start) · wall_direction (lines 107–123); export_room.py invokes that extraction at line 144. Pinned compiler uses embedded SHELL before falling back to USDZ (compile/build_room.py lines 597–609), and makes wall cuts from those values around lines 655–720. The saved seed SHELL values are at seed Room.py lines 1442–1457; current edited opening values are at current Room.py lines 2120–2137. The saved seed offsets do not equal values from the correct measured centers and source wall endpoints. The extractor source formula is reasonable; absent an intermediate extracted-shell JSON, evidence cannot establish whether the discrepancy entered during the actual USD import/coordinate frame, the initial SHELL serialization, or earlier seed generation.
- **Subsequent operation:** authoring replaces both offsets, opening sizes/sills, and multiple wall endpoints in realism_authoring/room/Room.py. This makes door geometry attached to the *new* walls but moves the centers further from RoomPlan.
- **Validation gap:** no saved check compares door centers/opening offsets to RoomPlan. Support/attachment is inferred from current authored wall geometry; it cannot detect that both the wall and door were moved together.
- **Global transform ruled out:** the exact furniture source→seed match for Table1 and exact floor level demonstrate that ARKit (x,−z,y) conversion is applied consistently for those landmarks. Door-specific divergence begins in the opening/seed path and grows in authoring.

### 4. Obsolete Table1 correction — **not causal to current artifact**

reports/issue-30-first-run.md records that an author attempt followed an obsolete Table1 correction while a linked visual review was unreadable. The failed recipe Room.py.failed_author_resume_20261212.py has SHA-256 bea28c7d1644cc38c32a06285d38b4c0c4ef00042f67d824a154b97c89f1a5e3; current Room.py and saved room_preview/build_room.py match the accepted source fingerprint 8ebbf373... . The issue report says the bad resume source was restored. The current Table1 displacement is present in that accepted recipe, so it predates the failed obsolete correction; the preserved failed recipe is not what produced the current Room.blend.

## E. Additional discrepancies / source completeness

- **Table0:** source-to-layout move 0.188 m; source-to-current author recipe move **1.308 m**. Current width is 0.44 m versus 0.6719 m source (−34.5%); depth 0.44 m versus 0.4097 m (+7.4%); height unchanged. Yaw retained.
- **Storage1:** source-to-current move **1.846 m**; source size/yaw retained. This is a separate author movement.
- **Chair1:** source-to-current move **2.698 m**; saved author labels it a stool and retains the identity. Chair0 moves 0.224 m. Source crops corroborate stools rather than conventional chairs; the author’s generic “chair” IDs do not mean the scan geometry is missing.
- **Refrigerator0:** source-to-current center difference 0.041 m; source dimensions and yaw preserved. It remains at the original general location, although current acceptance flags appliance geometry/placement and AABB overlaps with added objects.
- **Walls:** all nine wall IDs survive. Comparing the RoomPlan-derived layout baseline with current authored endpoints, Wall0 length grows 0.434 m; Wall6 grows 0.171 m; Wall8 grows 0.121 m; other wall lengths remain near source but endpoint pairs shift roughly 8–12 cm. The current source Wall0/Wall6/Wall8 coordinates therefore contribute to apparent opening and counter misplacement. These are authored recipe changes, not a room-wide axis swap.
- **Window0:** correct source parent Wall0 and asset name mapping; current author shell uses a 1.5 × 1.2 m opening, sill 0.95 m, while RoomPlan is 1.503 × 1.459 m and its converted bottom is about 0.832 m above the floor. Width is preserved, but height is about 0.259 m smaller and sill about 0.118 m higher.
- **Floor:** current top surface remains −1.4185 m Blender Z, matching the RoomPlan slab top. Bottom at −1.5785 m is the 16 cm slab, not the walking surface.
- **Source stairs and generic opening:** room.json contains one stairs object and one opening. The original room.usdz archive contains neither a Stairs*.usda nor an Opening*.usda; its mesh paths include seven furniture objects, nine walls, two doors and a window. The omissions predate USDZ extraction, and the pipeline manifest cannot represent these missing source geometries.
- **Author-created items:** the scene adds evidenced kitchen appliances/fixtures. Latest visual review (attempt-d2o1wqan/round_02/visual_review.json) still flags Storage0 topology, Table1 block geometry, dish rack, microwave, rice cooker, air fryer, kitchen shelf, and Wall8 material. The validation has 13 AABB overlaps, but its overall geometry/support pass remains true; overlap and semantic visual defects are not equivalent to a source-position check.

## F. Visual evidence

![RoomPlan, layout, seed and authored positions](spatial_overlay.png)

The overlay uses one Blender XY frame and the RoomPlan baseline walls. Blue circles are source centers; green circles are post-layout centers; purple circles are seed centers; red marks/arrows end at the current authored recipe. Gray lines are source wall segments; ochre lines are authored wall segments. The large Table1, Storage0, and both doors are labeled. It shows the counter’s two sequential moves, Table1’s authoring move, and that door errors are object-specific rather than one global rotation.

Other inspected evidence:

- output/input/scene_init/obj_stage/object_init/object_refs/input/Table1/input2imagegen.jpg: selected crops depict the full large dining table.
- .../object_refs/input/Table1/clean_obj_reference.png: generated reference is a plausible generic table, but not a detailed scan match.
- output/input/scene_init/obj_stage/object_init/input/parsed_images/input/Storage0/frame_64_ranking_0.jpg: cabinet/drawer photographic evidence.
- output/input/realism_authoring/room_preview/room_layout.json: actual compiled center and mesh bounds, not only intended Room.py values.
- output/input/realism_authoring/acceptance/attempt-d2o1wqan/round_02/visual_review.json: visual score 4/10 and object defects.

All diagnostic output is separate from pipeline artifacts: investigations/issue-30-spatial-fidelity/spatial_overlay.png, measurements.json, and make_overlay.py.

## G. Unresolved evidence limits

- The original raw pre-clamp deterministic repair proposal and layout action trace were not saved. The clamp’s execution is strongly supported by the 0.58997 m result and code path, but the raw candidate is unavailable.
- No extracted SHELL JSON between USDZ import and seed Room.py is present. That prevents locating door offset corruption more narrowly than shell extraction/seed serialization.
- Many historical acceptance attempt directories have restrictive ACLs. Current accepted round-2 review/validation and current/seed recipes were readable, but not every intermediate author recipe/session/tool call can be compared. Therefore the exact authoring edit-by-edit history is not available; the first/last checkpoints are identified.
- No Blender executable is on PATH and Docker Engine is stopped. I did not open/re-render the .blend; its saved compiler room_layout.json, recipe, manifest, and exported round-2 GLB were used to distinguish present geometry/bounds from a mere display mode. The report treats the saved build outputs as evidence, not a new render.
- Source mesh detail for the omitted stairs/opening cannot be recovered from this USDZ; the room.json category records alone do not provide a corresponding exported mesh.

## H. Potential correction points for future discussion

1. Compare every authored center, local size, yaw, and architectural opening against immutable RoomPlan measurements at both layout and author checkpoints; preserve wall-relative attachment as a separate invariant.
2. Record pre- and post-clamp proposals and explicitly record each changed object, dimensions, wall clearance, and validation disposition so a boundary clamp cannot appear as “nothing moved.”
3. Persist and validate the USDZ-derived semantic shell before seed compilation, including opening UUID/parent-wall/offset/width/height/sill correspondence.
4. Require the authoring recipe and compiled scene to retain source transforms unless a change is backed by a readable visual finding; compare acceptance source and build hashes per checkpoint.
5. Reconcile JSON-only source elements such as stairs/opening with USDZ conversion completeness, and report these omissions instead of implying full source coverage.
6. Evaluate asset geometry separately from box placement: Table1 and Storage0 both have valid instance names while their reconstructed surfaces do not faithfully model the photographed objects.

These are investigation findings only; no corrections were implemented.

## I. Integrity confirmation

- Existing pipeline artifacts, configs, checkpoints, and generated scenes were not modified.
- No pipeline stage was run or resumed.
- No LLM, VLM, FLUX, TRELLIS, or DINO API/model request was made.
- No production code, tests, configuration, prompts, or pipeline logic was changed.
- No commits, pushes, PR actions, or GitHub issue modifications were made; Issue #30 and PR #47 were read only.
- Only investigations/issue-30-spatial-fidelity/ was created for the diagnostic script, measurements, image, and this report.
