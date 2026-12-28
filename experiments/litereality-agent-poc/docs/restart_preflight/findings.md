# Office Room restart preflight, 2026-12-28

**Conditionally ready for author from the accepted seed.** Revalidate on the final
merged main with its adapter installed in an isolated pinned checkout before
launch. No reconstruction, provider probe, acceptance or publication ran.
Baseline `867628f72e9dfbbc961e8eda65bd091734f9e4d2`, prior Agent B commit
`dc6ce8e`, upstream `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`.
The recovered upstream includes local patches and a gateway import pointing
into the primary checkout. Its Git HEAD alone cannot certify adapter parity.

## Local package

The disposable run is `$env:TEMP\m2b\run`. Keep its sibling
`restart-inventory.json` private. It records source and destination names,
file IDs, hashes, exclusions and the plan. The historical scene is under
`runs/office-room-supervised-20261214-01/output/office_room` in the primary
experiment. The inventory covers 2,824 readable scene files, 241 source files
and 236 historical RGB-D files. All 3,301 identities, mtimes and hashes matched
on recheck. This excludes unrelated run logs and tests, and an inaccessible
Table1 scratch directory `.qwen-vision-77rsia0h`, absent from the restart.
No shared writable links were found among the 1,993 staged files.

Copy the capture and scene_init trees, scene.json, the two spatial baselines,
reconciled layout, model selection history, and ingest/reconstruct/seed
attestations. Preserve the separate source snapshot in run/evidence. Only
scene.json changed to point output, final, scans and capture at private copies.
The capture matches the source. Frame 11 in the historical snapshot has
different JPEG bytes but identical decoded pixels. Its saved digest is required.
Keep spatial_baseline.usdz-v2.json byte-identical. Regenerating a baseline
can produce a different identity even from matching input geometry.

The private package excludes pipeline.json (failed author and absolute paths),
migration journals, quarantine, realism_authoring, downstream attestations,
review, candidates, budget databases and publication state. Migration reported
`current`. Author and publish completion readers returned false. The saved
supervision notes record seed approval. There is no new approval assertion.
PR #63's 40 blockers belong to downstream geometry. The later author GLB
still hashes to `726cb3db531856b614b1ff29f19697417d1959c0509a457e4534e4f28313d3f3`.
Rechecked both .blend identities and their bound compiled snapshots via
_compiled_evidence and compare(State B, snapshot, Policy.strict()). The private
after-QC backup (`80be5ae0b131ccbc6449a270d6b632a99e754469d538fb463f08dc92d62f904f`)
and later author preview (`78f83ed288057e8e47c8b4d99bc45df31d38bf256233f44d32c1a9800ac98e80`)
each failed with 40 blockers, including nine shear, nine wall endpoint and
nine wall thickness violations. Only the seed had fresh Blender extraction.

## Evidence

| Identity | SHA-256 or fingerprint |
| --- | --- |
| State A | `6a833e88038c9bb36f066264dab156f562d52bd347cf1542c3376a2e8a3288dd` |
| State B | `58b3aea22386a8872f8764e2da0c420030b65d37d83bf86db583c4d33f99cac2` |
| reconciled_layout.json | `e190a799209c316ca1975d61bcc9e13f0489192966cb70fdc12490eec9e25573` |
| seed Room.py | `103d93ab9d77e1c00b17a12e48652f227dc01515d1a28a55542571c1f6cad16e` |
| seed Room.blend | `0e4b62c6ce0d2b4fdc6522032dada20bcb7641c38db117d765c7377885d4ebb9` |
| seed Room.glb | `2fb1234621048bded5c691701dd53db2288bdd3c66cd073b999cd29e82081e87` |
| spatial_evidence.json | `d2935a2be171dbb951dd103f2f9a8c523273812206259e7dd2fd091edf42aa65` |

Fresh Docker extraction with spatial_fidelity/blender_export.py reproduced
the last hash exactly. The production spatial validator and checkpoint_current
passed for ingest, reconstruct and seed. The seed recipe and compiled scene
had zero blockers. Five chairs and two tables map to two chair clusters and
two tables, with a door and window on the nine-wall shell. Chair1 and Table1
retain the paired ~145 mm adjustment. All six preview GLBs, six packed GLBs
and the exported scene have no external image or buffer URIs.

| Work | Disposition for this boundary |
| --- | --- |
| Ingest | VERIFIED REUSABLE. Capture, completion, merge policy and spatial evidence pass. |
| GroundingDINO | VERIFIED REUSABLE as saved ingest output. 42 successful detections and two embeddings logged. No new inference. |
| Detection and selection | VERIFIED REUSABLE. Six routed assets and their references are present. |
| Reconstruction | UNVERIFIED as an independent cache. All six assets are usable in the validated seed. |
| Layout | VERIFIED REUSABLE. Current upstream checkpoint and State B. |
| Seed | VERIFIED REUSABLE. Independent recipe load and matching compiled evidence. |
| Object refinement | REQUIRES RECOMPUTATION. No independent accepted result for the two openings. |

## Offline check and integration

From the experiment directory with Python 3.12 and the private pinned adapter,
use the following **inspection only**. The private venv reads existing packages
without installing into the primary environment. Use the trusted local inventory.

```powershell
$t = "$env:TEMP\m2b"
$scene = "$t\run\output\office_room"
$env:PYTHONDONTWRITEBYTECODE = '1'
$env:PYTHONPATH = "$PWD"
$env:LR_SPATIAL_FIDELITY_ROOT = "$PWD"
$env:LR_SPATIAL_SOURCE_DIR = "$scene\capture\office_room"
$env:LR_SPATIAL_EVIDENCE_DIR = "$t\run\evidence\source-snapshot\office_room"
$env:LR_UPSTREAM_REVISION = '28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1'
$env:TRELLIS_MODE = 'fast'
$env:TRELLIS_BACKEND = 'modal'
& "$t\env\Scripts\python.exe" docs/restart_preflight/check.py $scene
```

The check reports seed_prerequisite_met=true and exits 1 because it also
tests standalone reconstruction reuse. This stricter diagnostic is separate
from the author's actual prerequisite. In the installed pipeline, the runner
selects author and publish and accepts an existing seed through complete()
and the spatial gate even with empty prior stages. The CLI parser confirmed
open profile, DeepAgents, refinement, materials and quality pass. No runner
execution or model selection was attempted.

To reproduce the cache failure, compare reconstruct.complete(context) on the
relocated package with seed.complete(context). Both chair image and GLB hashes
and both production TRELLIS cache checks pass for modal/fast/512/seed 42.
The four procedural sidecars bind 89 fingerprints to absolute paths. All 89
match at the corresponding private paths. room_twin_checkpoint.checkpoint_current
compares resolved reference paths and absolute dictionary keys, so _missing_assets
returns Table0, Table1, Wall1_Door_0 and Wall5_Window_0. Forty object-stage text
files retain historical names including routing, reports, checkpoints and logs.
Do not start an earlier stage on this copy. Agent A should verify write containment
for author on merged main and support validated root-relative cache relocation
before general cache reuse. Reject escaping paths and mismatches, preserve
immutable evidence and require all hashes. No checkpoint was rewritten.

The next supervised action is inferred from run_pipeline.ps1. Use
`-ContinueAfterSeedApproval -Polish -AuthorRenderResolutionDiv 2` with
`LR_REFINE_OBJECTS=Wall1_Door_0,Wall5_Window_0`. Use the private capture for Scan
and RoomPlanSource, the snapshot for LR_SPATIAL_EVIDENCE_DIR and run/output
for OutputRoot. Set LR_RENDER_BACKEND=native and LR_NATIVE_BLENDER_PATH explicitly.
Pin TUDAGPT2_AGENT_MODEL to `gwdg/deepseek-v4.1-flash-1017`, which is registered.
With no old pipeline state the historical selection is not automatically locked.
A real launch will perform model checks. Verify provider configuration, budget
limits and free space first. The launcher includes strict publication following
successful authoring. No separate stop before publication was demonstrated.

## Native results

Docker ran the upstream _blender_frames.py with the private seed and
_scene_assets mounted read-only, network disabled and a separate output mount.
Only the dependency-checked packed snapshot crossed to native Blender with
auto-execution disabled. The EEVEE Next worker used four samples, no shadows
or ray tracing, AMD Radeon RX Vega, ATI Technologies Inc., OpenGL 4.6 driver
24.3.1.240216 and Blender 4.2.3 LTS.

The reuse probe submitted the same snapshot twice. Startup took 2.938 s,
first render 6.578 s, then 0.422/0.234/0.141/0.203 s on the same PID with
loaded=false. The warm batch took 1.000 s rendering and 4.922 s including
request handling. A separate timed load and dependency check took 0.297 s
with 28 packed images, 23 materials and 59 cameras. Earlier 170 s and 480 s
Docker bounds interrupted transfer and postprocessing respectively.

The final unmodified relay and worker run used two Docker Blender threads
and a 360 s bound. It exited 0 and closed cleanly in 250.906 s through relay
return including 2.141 s startup, 211.47 s glTF export, 11.62 s camera batch
and 12.39 s rotation/description. Cold-batch render times were 6.750, 0.828,
0.140 and 0.141 s. Peak worker working set was 993,697,792 bytes. GPU memory
peak was unavailable. The exporter warned about multiple image samplers.
Docker preparation remains the dominant measured delay.

See local m2b/production for the manifests and upright 720×960 PNGs
(raw 960×720), and m2b/production-comparison.jpg for the capture comparison.
Views 8, 11, 16 and 20 align with the capture. All 59 camera records match.
No black frames, pink textures or gross clipping. Neutral surfaces, absent
monitors, radiators, shelves and small items are visible seed limitations.
View 20 crops the chair as in the capture. The packed render rebuild differs
from the accepted preview at Door0 (center ~1.8 mm, depth 3.5 mm). Keep the
accepted seed immutable and revalidate any rebuild. No render is acceptance.
