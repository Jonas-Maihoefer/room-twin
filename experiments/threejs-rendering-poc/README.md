# Three.js room renderer POC

Standalone local viewer and timing harness. It consumes exported glTF/GLB only and has no connection to the reconstruction pipeline. No assets or images are uploaded.

## Install and run

Requires Node.js 20+. From this directory:

```powershell
npm ci
npx playwright install chromium
npm run dev
```

Open `http://127.0.0.1:5173`, load a local `.glb`, choose a rendering mode and export PNG. Orbit controls support rotate, zoom and pan. The page displays WebGL diagnostics. Confirm the renderer string and GPU telemetry before attributing results to hardware.

Automated benchmark example:

```powershell
npm run benchmark -- --glb C:\path\Room.glb --metadata-dir C:\path\office_room --reload-glb C:\path\Room-new.glb --out C:\path\results --mode headless
```

The runner supports `--mode headed`, `--mode headless` and `--mode software`. Hardware runs request ANGLE D3D11; software requests SwiftShader. `--frames 8,11,16,20`, `--resolutions 240x180,640x480,960x720,1920x1440`, `--reps 5` and `--batch-reps 5` control the series. A shared exclusive lock is held for the run, with PID/host/start/token ownership metadata and safe recovery only for a confirmed-dead local owner. Metrics JSON and CSV include launch/load, camera/render synchronization, readback, PNG encoding, disk output, reload generations and image validation.

## Camera and image handling

Select the capture directory in “Load capture metadata folder”, then choose frames 8, 11, 16 or 20. The viewer reads `cameraPoseARFrame` and camera intrinsics from capture JSON. `src/camera.ts` interprets the row-major ARKit camera-to-world pose in the exported glTF scene frame and constructs a projection from `fx`, `fy`, `cx`, `cy` and source dimensions. Export pixels are rotated clockwise to the upright portrait orientation used by Blender. The upstream implementation first applies the imported room root transform (or RoomPlan +90° X fallback), then derives Blender sensor/lens/principal-point settings from the source intrinsics. The glTF basis conversion cancels that camera basis for the tested asset. Frame 11 aligns in broad view and landmark placement; frame 8’s RGB JPEG is stored rotated relative to the upright render, so pixel alignment is not claimed exact.

## Actual Office Room benchmark

The completed primary run used the Agent A verified immutable snapshot GLB (SHA-256 `4d442e8e67047ac17e9c60dc54bce1165aec6415b22017e4dd9719861314177e`, 36.0 MB) and its paired Blender scene (SHA-256 `f0308fc43b1dbc1ab7239c6fb88e8cc090e816ecfa442dc16d84dae7a0520ac3`). Agent A’s summary reports about 70 semantic objects, 264,560 triangles, and 21 external PBR files. Three.js reports 529,120 rendered triangles for the imported GLB. The different count conventions are both retained rather than silently reconciled.

Host: Windows 10, AMD Ryzen 5 1600, 16 GB RAM, ASUS Radeon RX Vega 8 GB. The completed automated headless run used `--use-angle=d3d11` and reported `ANGLE (AMD, ASUS Radeon RX Vega ... Direct3D11)`, WebGL2. A separate SwiftShader series reported Google/Vulkan SwiftShader and was much slower. Five cold runs averaged 2.88 seconds to first verified PNG (median 2.86 s, P95 3.04 s). Warm 640×480 views averaged about 109 ms across frames 8, 11, 16 and 20. Two warm views averaged 221 ms; four averaged 416 ms (five batches). A different 44.8 MB scene revision reloaded and produced a preview in 1.58 seconds (one sample). Warm views were repeated five times at 240×180, 640×480, 960×720 and 1920×1440. All images were validated for dimensions, non-empty pixel content, visible geometry, viewpoint differences and scene generation.

These are preliminary measurements under contention: the production Blender frame-20 Docker render was active. Agent A’s two-frame Blender render baseline was 2,731.22 seconds, with 63.36 seconds setup/export and 0.58 seconds postprocessing. The measured Three.js two-view batch was 0.221 seconds. Scope and rendering engines differ; the report labels preview speedups as estimates and excludes GLB authoring/export cost. Review original/Blender/Three comparisons and all detailed measurements in `C:\Users\Jonas\code-repos\room-twin-render-benchmarks\threejs\report.html`.

Textures and material factors survive the GLB and render in textured mode. The viewer’s neutral key/hemisphere lighting, tone mapping and optional shadows are added by the renderer and are not authored GLB lighting. The textured view shows the reconstructed carpet as strongly saturated blue and has no Blender-style tabletop/window washout. These renders can support inspection of placement, completeness, visible intersections, openings and broad material color. No VLM evaluation was run.

## Checks

```powershell
npm test
npm run build
```

No pipeline source, production renderer, validation or acceptance path is changed by this experiment.

Start the viewer before running the CLI. The lock defaults to the system temporary directory.
Pass --lock with a shared file path when coordinating with other benchmarking tools.
Use --contention to record other active workloads. New reports identify inputs by SHA-256.
