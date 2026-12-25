# Native Blender camera rendering

## Running locally

Install the adapter again on a dedicated checkout at the pinned revision with
`python install_upstream.py PATH_TO_CHECKOUT`. Set `LR_UPSTREAM_ROOT` to that checkout
when using a nonstandard location and ensure the experiment venv imports that same checkout.
Use the normal `run_pipeline.ps1` launcher. Docker Desktop and the existing local
`room-twin/litereality-exec:blender-4.2.3` image are required in both modes.

In the ignored experiment `.env` set

```dotenv
LR_RENDER_BACKEND=native
LR_NATIVE_BLENDER_PATH=C:/Tools/Blender 4.2/blender.exe
```

Priority goes to process variables, upstream `.env`, experiment `.env`, then upstream
`models.env`. The default is native. Use an absolute trusted executable, with forward
slashes on Windows. Discovery checks Program Files and PATH. Use a desktop session
with a hardware driver and Blender 4.2.x (tested with the portable 4.2.3 LTS).
A Blender window can appear. Check the startup line for renderer, vendor, device type,
graphics API and version. If startup fails, fix the path or driver, or explicitly set
`$env:LR_RENDER_BACKEND = 'docker'` before launching. There is no software retry.

The author preview divisor defaults to 2. Override with `-AuthorRenderResolutionDiv 1..8`.
The launcher supplies `LR_AUTHOR_RENDER_RES_DIV` to Docker. Office Room renders at
960 × 720 before the existing clockwise rotation to 720 × 960. The comparison tools
still compose their own labeled images. Strict review keeps six independent poses,
divisor 8, original checkpoint rules and validation thresholds.

## Routing

| Invocation | Where it runs |
| --- | --- |
| Room, wall focus, object focus and refinement using compose._run_blender_frames | Docker builds Room.py, exports GLB and sets up EEVEE. Selected capture cameras use the configured renderer. Docker rotates, describes and writes manifests. |
| render_vs_capture and visual acceptance via _rvc_driver.py | Same handoff, landscape PNGs. Existing pair generation and contact sheet stay in the Python driver. |
| Procedural object.py, repacking, turntables, standalone object refinement, GLB previews, head-on surface orthos | Docker. Their scripts mix construction and specialized camera or shading logic outside the capture helper. |
| Layout, independent spatial fidelity mesh export, support, physics and nonvisual checks | Existing isolated paths, no native worker access. |
| Quality and publication | Any call through the two camera drivers follows their routing. Other exports, Cycles, replay and standalone rendering are unchanged. |

Both Blender environment aliases stay on the Docker proxy. The installer patches the
camera loop after setup_render and frame selection. The proxy mounts the trusted bridge
read-only and gives Docker a pipe. The bridge packs images into a temporary copy,
sends bounded camera metadata and a compressed scene through stdout, then receives
PNGs through stdin. The original Room.blend and recipe are untouched by this handoff.
Native batches assume the standard capture camera contract. Use Docker for recipes
with custom render_from behavior, compositor effects, linked libraries or external media.

One launcher owns one worker for the author-through-publish invocation. Separate helper
processes inherit a private temporary directory. They atomically submit jobs and the
Blender main-thread timer processes them serially. A direct proxy call outside a
session owns a temporary worker. There is no network listener. The process logs
per-frame render plus PNG seconds and the SHA-256 of each packed scene. Byte-identical
copies reuse the loaded scene. Independent saves can differ even with unchanged
geometry and then reload conservatively. The upstream speed report amortizes the
whole batch including packing and transfer. Startup allows 45 seconds, a submitted
batch 300 seconds and the whole Docker call 30 minutes. The owner permits one restart
after a crash or batch timeout, then fails closed. Normal exit signals shutdown and
bounds the wait. An abandoned idle worker expires after ten minutes without a heartbeat.

## Trust boundary

Run as a standard desktop user. The host starts reviewed code with factory startup,
separate profile directories, a reduced environment, disabled auto-execution and
script loading disabled on open. The worker accepts numeric indices and dimensions,
uses fixed filenames inside private jobs and disables compositor and sequencer output.
Docker packs dependencies and both sides reject unsupported dependencies. Raw user
paths, code and commands are outside the protocol.

A generated recipe controls its compiler process and could forge its output. Blender
parses the file before host-side dependency inspection. Malformed files, linked data
access during open, image decoders and GPU drivers remain risks. This worker has the
desktop account's filesystem rights. Use Docker mode for hostile inputs or whenever
container isolation of rendering is required. Protect the local profile, executable,
upstream checkout and temporary directory from other writers.

## Lighting investigation

The verified Office Room snapshot (SHA-256 starting F0308FC43B1D) matches the native
benchmark input. The recipe creates lights, exports GLB and saves Room.blend before
the camera helper initializes rendering. The historical benchmark reloaded that
early file and set fast EEVEE options, skipping the world's illumination and color
setup. All 21 images reloaded successfully (7 sRGB and 14 Non-Color). The world
Background was connected to World Output. Its saved RGB was 0.050876 at strength 1
with AgX. The helper sets white at strength 0.6 and Standard. Exposure 0, gamma 1,
look None and Cycles film exposure 1 stayed fixed. Two visible downward area panels
at 8 W and a visible window area at 16 W (Euler radians 1.571, -1.485, -1.485)
suppress the conditional 3-energy SunKey. There is no missing sun. The simple rig
adds no physical sky, portals or indirect bake. The pinned original enables shadows
and ray tracing. The installed fast path uses four samples with both disabled.
Three.js uses hemisphere 2, directional 2.2 and ACES filmic exposure 1, a different
lighting model.

Mean display luma, measured upright at 180 × 240 with RGB weights 0.2126, 0.7152,
0.0722, using matching cam_NNNNN poses. Dashes indicate missing historical views.

| Frame | Photo | Docker history | Earlier native | Helper setup at 240 × 180 | Integrated snapshot at 960 × 720 | Three.js | Fresh recipe |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 8 | 127.7 | — | 63.2 | 156.4 | 156.0 | 138.1 | 151.7 |
| 11 | 126.0 | 165.8 | 79.8 | 166.1 | 165.7 | 138.1 | 159.5 |
| 16 | 133.8 | — | 66.2 | 141.4 | 140.9 | 121.9 | 135.9 |
| 20 | 141.4 | 162.3 | 74.2 | 162.5 | 162.1 | 150.8 | 156.8 |

On frame 11, changing only the initialized transform back to AgX yielded 149.4.
Setting only world strength to zero yielded 63.0. Restoring upstream setup moved
the median from 65.4 to 186.0 and pixels below 32 from 13.1% to 1.3%. The center
40 × 40 RGB mean shifted from (78,76,70) to (189,185,176), close to historical
(188,185,175). Pixels at luma 250 or higher were 0.08% versus 0.07% historically.
Pale tabletops and windows remain visible even without widespread clipping.
The photograph includes outdoor detail, different exposure and unmodeled objects.
The newer recipe uses 5 W panels and an 11 W window. Scene changes and imperfect
registration make direct pixel scores unreliable. No brightness compensation,
material edits or scene-specific adjustments were added.

## Reproduction and scope

With a disposable pinned checkout and the verified local blender-native directory
(containing Room.blend and assets/materials), run from this directory

```powershell
$env:LITEREALITY_UPSTREAM_CHECKOUT = 'C:/path/to/disposable-checkout'
$env:LR_TEST_BLENDER_SNAPSHOT = 'C:/path/to/blender-native'
python install_upstream.py $env:LITEREALITY_UPSTREAM_CHECKOUT
python -m pytest tests/test_native_render.py tests/test_docker_blender_proxy.py tests/test_upstream_integration.py
```

On Radeon RX Vega, ATI Technologies Inc., OpenGL 4.6 Core 24.3.1.240216, two
separate helpers shared one PID. Snapshot requests including Docker startup and
transfer took 17.39 s for four views (7.00, 0.344, 0.250, 0.250 s rendering) and
6.81 s for a second one-view batch with a newly serialized file. A separate copy of
the later Office Room recipe through the actual author helper took 34.91 s for
frames 8, 11, 16, 20 including construction, GLB, packing 36 files, native rendering
(9.86, 0.312, 0.297, 0.281 s), rotation and manifests. Timings exclude initial
desktop worker launch, agent calls and validation. The acceptance driver separately
produced six pairs and a contact sheet. No supervised reconstruction was run.

For a supervised continuation after completing object refinement, inspect the saved
obj_refine summary and recipe first. Use -ContinueAfterSeedApproval -ResumeMaterials
instead of -Polish to request materials and quality review without scheduling object
refinement again. The author stage still runs and all acceptance gates still apply.
The refinement summary alone does not suppress a new --polish pass.
LR_AUTHOR_RENDER_RES_DIV follows the same process and file precedence as the backend.
An explicit launcher divisor takes priority over all of them.
