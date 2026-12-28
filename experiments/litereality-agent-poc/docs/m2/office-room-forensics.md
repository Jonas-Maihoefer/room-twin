# Office Room M2 historical forensics

## Result

- **Historical recovery:** PARTIALLY RECOVERED. The saved post-QC Blender checkpoint is intact, its external material files can be relocated without links into the source, and the previous investigation produced a structurally valid new GLB from it. That export has fresh identity and is not accepted.
- **Live-review readiness:** NO-GO. The post-QC scene fails strict State B validation with 40 blockers. This cycle did not establish a safe geometry-preserving material transfer or complete native visual review.
- **Earliest safe restart:** the accepted State B checkpoint, fingerprint `58b3aea22386a8872f8764e2da0c420030b65d37d83bf86db583c4d33f99cac2`. Resume from there; do not treat later author or post-QC geometry as spatially accepted.
- **Safe reuse:** source ingestion, scan evidence, accepted room layout, the two-opening/nine-wall State B shell, seven accepted objects, and the accepted paired Table1/Chair1 adjustment (~145 mm) are preserved by the State B evidence. No later geometry stage is cleared by this validation.

## Identity and evidence scope

The diagnostic worktree is based on M1 commit `3f819b80b7a4462709befacb93690fc3d39c6558`. The pinned upstream revision stated in issue #58 is `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`; the corresponding upstream checkout is not present here, so no pinned-upstream launcher execution is claimed.

Issue #58 comments 8126250918 and 8127750472 establish the prior report and the exact M1 milestone. Issue #57 comment 8127744261 describes M1's supported recovery path and its known integration limits. The prior independent investigation is `recovery-verification/20261227-02/VERIFICATION.md` in the local workspace. The exact 40-rule result was generated with `spatial_fidelity.core.compare` and tied to the copied Blender file hash. `diagnostics/m2/export_blocker_inventory.py` expands it without changing the validator result. The committed inventory is `experiments/litereality-agent-poc/diagnostics/m2/all-40-blockers.json`; scene and texture binaries remain outside Git.

## Candidate inventory

Hashes and sizes below are SHA-256 and bytes. Candidates are distinct even where names are similar.

| Candidate | Stage / provenance | Size and SHA-256 | Scene/structure | Dependency and spatial status | Disposition |
|---|---|---|---|---|---|
| Accepted State B preview `.blend` | accepted seed / State B | 47,520,999; `0e4b62c6ce0d2b4fdc6522032dada20bcb7641c38db117d765c7377885d4ebb9` | Recorded as 7 objects, 9 walls, 2 openings | Historical accepted fingerprint; strict validation passed | Earliest safe restart |
| Accepted State B preview `.glb` | accepted seed export | 21,564,460; `2fb1234621048bded5c691701dd53db2288bdd3c66cd073b999cd29e82081e87` | GLB scene, separate export identity | Paired with accepted State B evidence | Reusable source evidence |
| After-QC checkpoint `.blend` | backed up after materials/QC | 50,461,079; `80be5ae0b131ccbc6449a270d6b632a99e754469d538fb463f08dc92d62f904f` | Prior inspection: 477 objects, 354 meshes, 52 materials, 80 images, 59 cameras, 4 lights; no linked libraries | 51 external texture files resolved in copied workspace; 40 strict blockers | Best-supported saved materials starting point, not review-ready |
| Fresh post-QC export `.glb` | newly exported from the after-QC `.blend` | 61,871,652; `a92899d147f0839043071094d5d7e4a00806a00374be27d747136934660d37a5` | 414 nodes, 354 meshes, 369 primitives, 51 materials, 92 textures, 73 embedded images; no external image URIs | Structural GLB check passed; spatial result inherited from source scene is 40 blockers | New identity; no inherited acceptance |
| Earlier incomplete materials `.glb` | earlier materials attempt | 55,216,104; `271064ec203391e38fc936b16998e8b1796a19a7e4d4157e3c441ed10737aab3` | 542 nodes, 478 meshes, 493 primitives, 55 materials, 96 textures, 72 images | No fresh strict State B result in this cycle | Not eligible for review |
| Existing author preview `.glb` | later author preview | 69,541,548; `726cb3db531856b614b1ff29f19697417d1959c0509a457e4534e4f28313d3f3` | 523 nodes, 461 meshes, 476 primitives, 58 materials, 97 textures, 84 images | Prior comparison reports 40 strict blockers; no successful visual review | Not accepted |
| Existing author preview `.blend` | later author preview | 51,216,547; `78f83ed288057e8e47c8b4d99bc45df31d38bf256233f44d32c1a9800ac98e80` | Separate from the after-QC scene despite nearby timestamps | Its recorded `spatial_evidence.json` binds to this distinct hash | Do not conflate with the after-QC checkpoint |
| Temporary render-stage `.glb` | render staging | 69,902,644; `9ce3b9078dea277c1014a5946181c782ee81727eedae7bdc9c20d6cc364daa9f` | 524 nodes, 462 meshes, 478 primitives, 58 materials, 97 textures, 84 images | No acceptance; previous report gives no separate strict pass | Not eligible |

The historical 59 MB materials GLB mentioned in the materials-completion log was not located. A similarly sized candidate is not evidence that it is the logged artifact.

## All 40 strict blockers

The reproduced post-QC result has complete State B comparison coverage and the exact accepted State B fingerprint. Production strict tolerances were 5 mm horizontal and vertical, 0.5% dimensions, 0.25 degrees rotation, and 5 mm wall endpoints. Blockers, measured discrepancies, and validator text are in the complete machine-readable inventory.

| Rules | Count | Observed discrepancy | Current classification and earliest proven boundary |
|---|---:|---|---|
| `compiled_transform_shear` | 9 | Evaluated world transform has shear for Cup0, DeskCable0, DeskMat0, Keyboard0, Laptop0, Monitor0, Mouse0, Phone0, Tumbler0 | Transform hierarchy / compilation representation suspected; values and earliest producing stage are not established by the validator output. Seen on the post-QC scene. |
| `horizontal_displacement` | 3 | Chair0 0.373000 m; Chair4 0.465000 m; Table1 0.261926 m | Object-position differences versus State B; Table1 also has strong size/elevation differences below. Real geometry movement is plausible. Post-QC is the first confirmed failing candidate. |
| `vertical_displacement` | 1 | Table1 0.272500 m | World-space placement difference; not explained by an axis-only export conversion because other object positions are near-identical. |
| `dimension_change` | 1 | Table1 local Z +0.54499994 m / +73.0955% | Strong size or correspondence change; rotation is only ~0.0123 degrees. Not a harmless GLB axis rotation. |
| `opening_sill_change` | 2 | Door0 and Window0 each about −0.580000 m | Opening semantic/world-Z mismatch. Both openings retain near-identical centers, sizes and rotations, suggesting a changed floor reference or vertical metadata convention as a candidate cause. |
| `wall_endpoint_displacement` | 9 | Wall0 0.7911 m; Wall1 0.1705; Wall2 1.72765; Wall3 0.01455; Wall4 0.138051; Wall5 1.1379; Wall6 0.02775; Wall7 0.0167; Wall8 0.110701 | Large endpoint and orientation changes (four walls rotate ~85 degrees; others ~4.9–21.9 degrees). Likely changed wall correspondence/frame or real shell transform; cannot be reduced to the known Blender/glTF Z-up conversion without evidence. Post-QC confirmed. |
| `wall_thickness_change` | 9 | Inferred thickness deltas range ~0.030 m to 3.455 m | Correlated with wall orientation/length swaps, indicating axis/bounds/correspondence sensitivity is plausible; all remain genuine validator failures. |
| `opening_wall_offset_changed` | 2 | Door0 2.965187 m; Window0 0.882370 m | Wall-relative position is unreliable when associated wall endpoints/orientation changed. A correspondence or wall-frame issue is plausible, not proven. |
| `floor_elevation_change` | 1 | +0.580000 m | Shared magnitude with both opening sill changes. Strong indication of a floor datum/evidence representation mismatch; still a strict failure. |
| `ceiling_elevation_change` | 1 | −0.016000 m | Small but over the 5 mm rule. |
| `floor_surface_change` | 1 | 14.848462 m² missing; 0 extra | Candidate floor coverage mismatch or missing/unreadable floor polygon. |
| `invalid_floor_polygon` | 1 | Candidate polygon has fewer than three finite XY vertices | Missing semantic evidence, related to floor surface failure; exact geometry cannot be recovered from this measurement alone. |

Counts total 40. They include related findings for the same entities and should not be read as 40 independent physical defects. Several symptoms are consistent with changed frame/correspondence or serialized evidence, but the object displacements, Table1 scaling, floor elevation and missing floor coverage prevent classifying the set as representation-only. Per-entity raw validator measurements include reference-relative deltas; the validator does not emit raw reference and observed scalar pairs for every rule. No tolerance was changed and no failed result was promoted.

## Boundary and recovery conclusion

Available exact-boundary proof is strongest at accepted State B (pass) and the later post-QC snapshot (fail). The report does not claim that every discrepancy first appeared in object refinement: an independent same-validator run for each intermediate scene was not completed. The later author preview is independently hashed and also fails strict comparison in the prior report. This leaves the earliest failing transition bounded to after accepted State B and by post-QC, not pinned to one stage.

Likely geometry findings: Chair0/Chair4/Table1 positions, Table1 size/elevation, floor coverage and some wall endpoints. Likely representation/correspondence-sensitive findings: shear checks, paired wall endpoint/thickness changes, opening-to-wall offsets, missing floor polygon and the shared 0.58 m datum shift. These are hypotheses based on correlated measurements, not validated root causes. Exact root cause and per-class onset remain open.

No non-destructive recovery was completed. The existing recovered GLB is the best-supported candidate for preserving the post-QC material appearance, but direct transfer to State B is not proven safe and would require object correspondence and material-only transfer checks. Do not repair physical geometry in place or inherit review evidence.

## Native visual verification

Prior bounded diagnostic evidence used Blender 4.2.3 LTS / EEVEE Next in background mode. The logged candidate render was 512×384 at 32 samples. Import took 25.16 s; the log reached sample 1 at 3:57.35 and sample 25 at 4:00.02, then sample 32 at 4:00.17, without a PNG or manifest. The background GPU API probe could not observe a graphics device. Therefore actual Radeon renderer identity, software fallback, shader warm-up, and the prior 0.16–0.22 s warm-frame path were not reconciled in this cycle.

There are no fresh common-camera comparison images or contact sheet. No visual appearance finding is claimed. Visual inspection is separate from production VLM review; neither was completed here. A later cycle must first recover the proven native worker/executable and compare warm and cold bounded frames before a batch.

## Preservation, scope, and rerun

An independent disposable copy was created at `m2-output/checkpoint/` from the saved after-QC backup. It contains the `.blend` and sibling `room/` dependency tree (252 copied files total across both trees), with 219 MB of copied data and no reparse points. The `.blend` hash matches the source backup. Its `//../room/materials/...` references resolve inside the disposable copy. The large files remain outside Git.

The original run’s later author preview was hashed before work at 51,216,547 bytes / `78f83ed288057e8e47c8b4d99bc45df31d38bf256233f44d32c1a9800ac98e80`; it was read only. The original scan directory was located at `C:\Users\Jonas\code-repos\example-scans\office_room` and was not opened for writing. The historical after-QC backup differs from the later author preview and must not be substituted by filename alone.

Reproduce the inventory expansion from the repository root with:

```powershell
& 'C:\Users\Jonas\AppData\Local\Python\pythoncore-3.14-64\python.exe' `
  experiments/litereality-agent-poc/diagnostics/m2/export_blocker_inventory.py `
  'C:\Users\Jonas\code-repos\room-twin\recovery-verification\20261227-02\relocated-workspace\validation\spatial-validation.json' `
  --output 'experiments/litereality-agent-poc/diagnostics/m2/all-40-blockers.json'
```

The validator evidence came from the prior cycle’s fresh Blender extraction and production `spatial_fidelity.core.compare` run; the inventory utility does not itself rerun Blender or alter the source evidence.
