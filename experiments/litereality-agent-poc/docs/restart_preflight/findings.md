# Office Room restart preflight: incomplete

Do not start the supervised run from this report. No isolated restart checkpoint has been prepared, and no continuation command has been tested. The worktree baseline is `867628f72e9dfbbc961e8eda65bd091734f9e4d2`; remote `main` was `680721b65ce59fc06b15731264aab72d7478ef08` on 2026-12-28. The recovered upstream checkout is at `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`. Compare the eventual integration commit and repeat the preflight; the fixed baseline includes recovery code absent from the observed main.

## Read-only findings

The historical scene is `C:\Users\Jonas\code-repos\room-twin\experiments\litereality-agent-poc\runs\office-room-supervised-20261214-01\output\office_room`; the scan is `C:\Users\Jonas\code-repos\example-scans\office_room`. `reconciled_layout.json` contains State B fingerprint `58b3aea22386a8872f8764e2da0c420030b65d37d83bf86db583c4d33f99cac2`; its file SHA-256 is `e190a799209c316ca1975d61bcc9e13f0489192966cb70fdc12490eec9e25573`. The accepted seed `scene_init/scene_stage/room_init/room/Room.py` has SHA-256 `103d93ab9d77e1c00b17a12e48652f227dc01515d1a28a55542571c1f6cad16e`.

The production `spatial_fidelity.pipeline.validate_checkpoint(context, "seed", write_report=False)` was invoked against the original, using the original scan as `LR_SPATIAL_SOURCE_DIR` and the historical `evidence/source-snapshot/office_room` as `LR_SPATIAL_EVIDENCE_DIR`. It exited 0 with `passed: true`, matching State B, zero recipe blockers, and `compiled_scene.passed: true` with zero compiled blockers. This recomputed validation uses the stored Blender-derived evidence; it is not a fresh Blender extraction or a validation of a relocated checkpoint.

The saved pipeline state and layout migration journal include absolute paths into the historical run. The authoring tree contains downstream work. Those facts make an unexamined copy unsafe to launch: first establish supported relocation, verify all dependencies and links, and construct and validate a clean State B boundary without altering the historical run. An attempted recursive inventory encountered access-denied directories under `realism_authoring/evidence`; link and hard-link inventory remains incomplete. Roughly 1.62 GB was counted among accessible scene files, and C: had about 6.23 GB free at inspection. No copy was made.

## Native worker

With the portable Blender executable configured in the existing experiment environment, a direct call to production `native_render.session()` started and stopped normally. Startup was 8.219 seconds; the worker reported Blender 4.2.3 LTS, ATI Technologies Inc., Radeon RX Vega, OpenGL 4.6.0 Core Profile 24.3.1.240216, device AMD. This establishes worker startup only. It does not verify Docker-to-native scene transfer, rendering, timing, image content, or production request dispatch.

The launcher defaults to native, permits explicit Docker selection, and launches author through publish with `-ContinueAfterSeedApproval`. Scene construction and generated Python remain in Docker; selected capture-camera batches go to the native worker. The worker enforces EEVEE, four samples, no ray tracing and no shadows. Native startup fails closed rather than automatically retrying in software. Docker Desktop responded with server version 29.8.2 when checked with elevated access. The default pinned upstream location does not exist; the actual checkout has a `-recovered` suffix and requires `LR_UPSTREAM_ROOT` to be set.

## Remaining work

- Inventory and hash all required artifacts and external references, including links, approval evidence and asset dependencies; retain the intentional Table1/Chair1 correction.
- Prepare a separate persistent copy with no links back to mutable historical artifacts; solve absolute-path and stage-record relocation using supported mechanisms and isolate all downstream artifacts. Validate the relocated boundary with fresh Blender extraction and production gates.
- Exercise the actual Docker-to-native production path on the accepted seed and historical cameras with bounded cold, warm, resolution and multi-view measurements; inspect fresh output and publish a contact sheet.
- Verify exact launcher dispatch in a no-provider harness, including the object-refinement settings, services, model policy and safe stop/resume procedure. Do not start authoring until those checks pass.
