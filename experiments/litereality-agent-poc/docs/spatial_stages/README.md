# Spatial stage observations

Use these standalone tools to find the first **observed** departure from an accepted layout. They never issue a checkpoint, accept a candidate, recover a run or publish a scene. A strict difference from State A may be an intentional upstream repair. The production cumulative State A check, accepted State B check and all other gates remain mandatory.

## Capture plan for Agent A

Preserve the exact artifacts at each boundary, including failed proposals, before anything overwrites them. A path to a changing working scene cannot reconstruct earlier states. Use a fresh directory per run and candidate lineage outside production evidence. Keep artifact hashes, candidate IDs and monotonically numbered files together. Capture both sides of each stage that can rewrite the scene.

| Order | Evidence | What it can isolate |
| --- | --- | --- |
| 00–05 | State A and each available layout report step | Changes at extraction, invocation, deterministic repair or later review. The report's object map already follows identity reduction. |
| 06 | Validated State B, with layout directory | Accepted geometry and observed cache dependencies |
| 10–13 | Seed recipe, compiled layout, evaluated blend, exported GLB | Assembly, transforms, binding or serialization |
| 20–29 | Refinement input and each candidate output | First changed entity or support hierarchy |
| 30–39 | Materials input and each proposal **before** rejection or restoration | Separate material edits from changes already present at entry |
| 40–49 | QC input and output, including rejected candidates | QC edits and changed correspondence |
| 50–59 | Publication input, export and final published bytes | Recompilation, export, packaging or a different artifact |

For lightweight orchestration, preserve immutable files first and pass paths to the CLI later. Run from `experiments/litereality-agent-poc` with Python 3.11+ and the spatial validator's dependencies. Both binary formats require local Blender with its bundled glTF importer and NumPy. Set `LR_BLENDER_BIN` or pass `--blender`. Example using PowerShell variables for existing artifacts and a new output directory:

```powershell
$m = "diagnostics.spatial_stages.stages"
python -m $m record --reference $B --stage "State A" --input $A --format baseline --upstream --output "$out/00.json"
python -m $m record --reference $B --stage "Raw layout" --input "$sceneData/layout_report.json" --format layout-report --layout-step raw_proposed --previous "$out/00.json" --output "$out/03.json"
python -m $m record --reference $B --stage "Accepted B" --input $B --format baseline --layout-dir $sceneData --previous "$out/03.json" --output "$out/06.json"
python -m $m record --reference $B --stage Seed --input $seedBlend --format blend --previous "$out/06.json" --output "$out/12.json"
python -m $m record --reference $B --stage "Materials proposal" --input $proposalBlend --format blend --candidate-id $candidate --missing-before "Refinement output" --previous "$out/12.json" --output "$out/31.json"
python -m $m record --reference $B --stage "Published GLB" --input $published --format glb --missing-before "QC and publication input" --previous "$out/31.json" --output "$out/59.json"
python -m $m report --state-a $A --stage "$out/00.json" --stage "$out/03.json" --stage "$out/06.json" --stage "$out/12.json" --stage "$out/31.json" --stage "$out/59.json" --output "$out/report.html"
```

The example illustrates gaps. Capture the full sequence wherever possible. For branches, reuse the common parent snapshot as `--previous` and generate a separate report per branch. Pass observations to `report` in chronological order. Mixed references, duplicate snapshots and reversed links are rejected. Unlinked previous comparisons or absent State A show as unavailable. Explicitly label missing boundaries with `--missing-before`. No tool can infer an unrecorded stage. Omitting `--previous` starts a chain.

The API in `diagnostics.spatial_stages.stages` exposes `record(args)`, `load_stage(path)` and `report(paths, output, state_a=None)`. The CLI is the stable integration surface. The binary adapter is `extract.extract(path, kind, reference_geometry, manifest=None, blender=None)`. Run it against immutable inputs. It returns a canonical snapshot, without issuing any production verdict.

### Input contract

- `--reference` is a fingerprint-checked production baseline envelope of type `validated-reconciled-layout`. Verify authority and source lineage separately. For the historical accepted Office Room reference the expected fingerprint is `58b3aea22386a8872f8764e2da0c420030b65d37d83bf86db583c4d33f99cac2`. Never transplant it into another run. State A must match the source fingerprint recorded by B where present.
- `baseline` reads either baseline envelope. `canonical` expects the snapshot itself. `compiled` reads the snapshot inside production `room-twin-compiled-spatial-evidence/v1`. Reusing that snapshot is inexpensive. Verify the envelope's blend, layout and manifest hashes against the artifact set separately before relying on its provenance.
- `layout-report` requires `--layout-step` from `original_extracted`, `invocation_input`, `raw_proposed`, `accepted_repaired`, `final`. These maps contain objects only. Architecture is unavailable. Use `--upstream` for other pre-B proposals. Capture their inputs while they exist, then process once B is available.
- `recipe` parses the static SHELL literal without running Room.py. `shell` reads shell JSON. `layout` reads room_layout.json with optional `--manifest` and `--entity-map` (layout ID to canonical ID). Compiled AABBs lack local orientation and size. Duplicate mapped identities have no usable measurement.
- `--layout-dir` adds file hashes and checkpoint observations without deserializing pickles. Supply it on successive snapshots to see changed files. The observed digest cannot decide cache reuse. It records saved policies, not every live environment setting. See [the audit and reproducer](layout-audit.md).
- Each record creates a new JSON file containing sources, hashes, candidate ID, geometry, comparisons, previous snapshot hash and blocker changes. Blocker transitions group by entity and rule. Inspect raw rows for repeated rules. The summary on stdout describes the observation. Exit zero means recording succeeded, even when validation failed. Preserve stderr on timeout, missing binaries, invalid inputs or changed source bytes. Record the gap on the next observation. Never substitute old geometry. Use fresh output names on retry. Protect snapshots and HTML like the underlying scene data.

### Binary evidence

Blender runs in a private temporary directory with factory startup, auto-execution disabled and a 600-second timeout. The worker opens blends with scripts and UI loading disabled. It never saves the source. It uses `spatial_fidelity.blender_export.export` with a temporary semantic layout keyed by exact State B names, not State B positions. Evaluated meshes, hierarchy matrices, oriented dimensions, origins, world bounds, wall endpoints, floor surfaces and aperture checks come from the scene. The optional manifest enriches the production mesh records. A supported child with its own identity is measured separately in memory, with a transform drift guard. Linked mesh users are supported. Unrealized instances are reported. This process isolation is not an OS security sandbox for hostile binary files.

GLB processing reads embedded triangle POSITION and index accessors, strides, shared meshes, primitives, node matrices and TRS directly. Right-handed Y-up metres map to Blender `(x,-z,y)` with a basis change once. The recorder compares node origins, linear transforms and bounds against a private Blender reimport. Canonical object measurements use that reimport and the same production extractor. The original node indices and per-primitive bounds remain under `geometry.extraction.nodes`. Duplicate, reserved, overlong or missing names do not silently become matched Blender suffixes. When extras are absent, exact aperture and visual suffixes, door naming and actual parent links provide role evidence. Inspect `conventions` for these inferences. Cross-check unassigned meshes, ambiguity, helper nodes and importer limitations separately from the validator verdict.

Use a single scene in metre scale. Orphans or ambiguous scene membership, singular transforms, unsupported geometry, external GLB resources, skins or morphs may prevent extraction. Shear cannot supply an oriented box. Animations use the GLB default pose only. Sparse or compressed primitives may have importer-only measurements. Compare the same pose and view layer. A changed mesh grouping or an offset origin can change bounds without proving movement. Geometry inside unchanged bounds can change undetected. Floor gap is a bottom-to-elevation proxy and wall overlap is a projected slab estimate ignoring openings and height. Neither replaces support or penetration checks.

Hashing reads scene inputs before and after recording. A binary observation additionally starts Blender, evaluates geometry and, for GLB, creates a temporary imported blend. Allow space for both files and mesh arrays. Prefer already verified compiled evidence for repeated inspection of the same bytes. Avoid background extraction in the critical render path.

### Local verification

```powershell
python -m diagnostics.spatial_stages.demo $freshDirectory
python -m diagnostics.spatial_stages.browser_check $freshDirectory
python -m pytest -q diagnostics/spatial_stages spatial_fidelity/tests
```

The demo is deterministic and entirely synthetic. The optional browser test needs Playwright and its Chromium binary. The generated HTML opens directly over file URLs, with no server, fonts or CDN dependencies. Chromium 161.0.8219.4 passed offline at 1280×720, 1440×900 and 1920×1080 with no console or page errors. The test checks filtering, numeric sort, long IDs, unit conversions, comparisons, selection and unavailable evidence. The demo first shows 20 mm of lift at refinement, then 150 mm of table movement and 10% size change at materials, then a missing lamp at export.

Blender 4.2.3 LTS preserved the table, both rotated chairs, two cut walls, two apertures, floor and ceiling. The fixture includes a modifier, non-uniform scale, nested collections, shared meshes, compound parts and offset origins. Both GLB variants (with extras and with production-style defaults) passed strict comparison. The script sentinel did not execute and source hashes stayed unchanged.

| Maximum absolute difference | Canonical → blend | Blend → reimported GLB |
| --- | ---: | ---: |
| Center translation, mm | 0.0000534 | 0.0001193 |
| Rotation reported by strict validator, degrees | 0.0094012 | 0.0132952 |
| Relative dimension change, % | 0.00002943 | 0.00005216 |
| Wall endpoint, mm | 0.0001216 | 0 |
| Opening offset, mm | 0 | 0.0001193 |
| Floor elevation, mm | 0 | 0 |

World bound components differed by at most 0.0001193 mm between binary representations. Direct GLB versus reimport bounds differed by at most 0.0000758 mm. The small nonzero angle includes the trace-based metric's sensitivity to single-precision axes. These observations do not change the production 5 mm, 0.25 degree and 0.5% criteria. Altering a parent matrix and duplicating a chair name produced five blockers, with 180.278 mm horizontal and 20 mm vertical displacement, one ambiguous name and two missing correspondences.

The historical seed-to-materials interval is still unresolved. A passing seed and 40 later blockers do not establish which missing transition changed geometry. The first recorded measurement, first identity failure and first evidence gap must be investigated separately.
