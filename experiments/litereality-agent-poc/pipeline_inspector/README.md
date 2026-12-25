# Room Twin Pipeline Inspector (PoC)

A small local dashboard for observing an existing LiteReality-Agent scan output. The Python server only reads artifacts; it never invokes pipeline code, Blender, Python source from the run, or inference services.

## Setup and launch (Windows)

Python 3.10+ is sufficient; there are no Python package dependencies. From the repository checkout, open PowerShell and run:

```powershell
Set-Location .\experiments\litereality-agent-poc
python -m pipeline_inspector --runs-root "C:\path with spaces\runs" --port 8080
```

The module must be launched from `experiments/litereality-agent-poc`, which makes `pipeline_inspector` importable. The server binds to `127.0.0.1` and prints its URL. Stop it with Ctrl+C. Three.js is loaded asynchronously from jsDelivr by the browser. If the CDN is unavailable, run selection and artifact inspection still work; only 3D rendering is unavailable.

Use `--runs-root` to browse previous, running, failed, incomplete, and completed runs below the given folder. The selector refreshes automatically and defaults to the most recently modified candidate. Use `--run-dir` when you want to pin the inspector to one scan output directory. For the Issue #30 run inspected during this PoC, launch with its parent `runs` directory so it remains selectable even after it has stopped:

```powershell
Set-Location C:\Users\Jonas\.codex\worktrees\pipeline-inspector\room-twin\experiments\litereality-agent-poc
python -m pipeline_inspector --runs-root "C:\Users\Jonas\code-repos\room-twin\experiments\litereality-agent-poc\runs" --port 8080
```

The Issue #30 run appears as `issue-30-custom-kitchen / output / input · failed`. Its existing artifacts and failure status remain inspectable after the pipeline stops. No absolute private run path is embedded in code or fixtures.

## Discovery and status

The inspector discovers runs below `--runs-root` through `/api/runs` and polls the selected run snapshot through `/api/state`. The browser waits about two seconds after each completed refresh before polling again, so slow snapshots do not overlap; artifact URLs carry a size/mtime revision and use ETags. It recognizes IDs from artifact directory names and merges the optional `scene_init/obj_stage/manifest.json` plus chair-cluster metadata. Missing or malformed metadata is ignored, and discovery works before a stage manifest exists.

It correlates projected crops (`parsed_images`), source evidence images, object/opening references, prompts, reference images and `reference_meta.json`, procedural source/render artifacts and GLBs. Shared chair cluster files are linked to member IDs without claiming a per-chair mesh. Discovery skips RGB-D datasets, USDZ files, raw request/trace logs and common scratch paths. It does not recursively serve arbitrary paths.

Persisted `.litereality/pipeline.json` stage states are shown as recorded, including reused, failed, rejected, stale and invalidated states. Artifact presence is shown as availability, not proof of stage execution. If reconstruction or authoring has been invalidated, stale, rejected or failed, leftover GLBs remain identifiable as non-current artifacts; they are not rendered as current object reconstructions, and per-object QC is not presented as confirmed for that invalidated output. Per-object QC metadata is distinct from integrated spatial fidelity. The room viewer displays the newest readable `Room.glb` as soon as it is discovered, regardless of seed attestation. The seed validation state remains visible in the viewer label; its strict attestation still checks recipe and compiled scene evidence plus recorded hashes for the active `Room.py`, `room_layout.json`, `Room.blend` and evaluated `spatial_evidence.json`. Quarantine, migration, rejected, invalidated and stale directory trees are excluded from artifact discovery. A successfully attested seed with no author or publish stage is shown as `seed ready`, matching the intentional stop after seed generation.

## Supported artifact types

- PNG/JPEG/WebP images, including crops, input montages, reference images and named preview renders.
- Plain text prompts, Markdown and generated Python source (served with a text content type and never executed).
- Small, parseable JSON metadata files.
- GLB v2 files for object and room viewers.

Three.js and OrbitControls provide rotate, zoom, pan and reset controls. The room viewer retains its camera when a replacement model loads. A failed model download leaves the prior successful model visible. Browser-side 3D display requires WebGL and network access to the pinned CDN imports; status and artifact inspection do not.

## Read-only and path safety

The HTTP server only permits a loopback bind. Artifact identifiers come from the discovery snapshot; the client cannot request arbitrary filesystem paths. Discovery rejects symlinks, including symlinks within the run root, and the server rechecks path containment and file revisions before serving. It excludes hidden files, credentials, environment files, logs, RGB-D and pickle files. HTTP writes are rejected. There are no upstream imports or pipeline hooks.

## Verification

Run offline regression tests from the same directory:

```powershell
python -m unittest discover -s pipeline_inspector\tests -v
node --test pipeline_inspector\tests\test_frontend.cjs
```

Python tests use temporary fixture directories and verify failed, finished, incomplete and newly appearing runs are selectable, concurrent snapshots and catalog refreshes stay consistent, and artifact reads remain available during refresh. They also verify the inspector does not change fixture file hashes. The Node tests use a small mocked DOM and delayed requests to cover sequential polling, run switches, recovery and asynchronous model callbacks. Tests do not copy private scan artifacts into the repository.

## Known limitations and next steps

- Three.js comes from a CDN; package it locally if offline browser use becomes necessary.
- The inspector checks the persisted strict seed report and output hashes; it does not rerun the spatial validator or independently verify the attestation's provenance chain.
- Large runs still require full filesystem traversal and active-artifact revision checks on each snapshot. Caching or filesystem-watch support needs a separate design that preserves path safety and detects same-size edits and invalidation reliably.
- The first version uses file-tree conventions plus the existing manifest and does not interpret every upstream trace format.
- Camera source metadata is available as related JSON paths; this version does not build a dedicated camera metadata table or compare an unpreserved pre-DINO crop.
- The room viewer chooses the newest readable, non-archived `Room.glb`; it does not independently validate the model before display.
- Future work can add focused readers for additional upstream manifests and validation reports, with fixtures for each new layout. No generated source should be executed.
