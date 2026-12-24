# Three.js room renderer POC

Standalone local viewer and timing harness. It consumes exported glTF/GLB only and has no connection to the reconstruction pipeline. No assets or images are uploaded.

## Run

Requires Node.js 20+. From this directory:

```powershell
npm ci
npx playwright install chromium
npm run dev
```

Open `http://127.0.0.1:5173`, load a local `.glb`, choose a mode and export PNG. Orbit controls support rotate, zoom and pan. The browser reports WebGL strings and extensions; verify them against `chrome://gpu` and Windows GPU telemetry before claiming hardware acceleration.

For the automated runner, pass a local GLB and output directory after installing Chromium. The default headless and headed modes request ANGLE D3D11; `software` explicitly requests SwiftShader:

```powershell
npm run benchmark -- --glb C:\path\Room.glb --metadata-dir C:\path\capture\office_room --out C:\path\threejs-results --mode headless
```

Use `--mode headed` or `--mode software` to compare execution modes. The runner acquires the shared exclusive `benchmark.lock`, performs five cold preview requests, then keeps one browser page and GLB loaded for the four-view batch, 30 repeats per frame/resolution, and a cached duplicate-file reload. It writes image-signature/dimension-checked PNGs, JSON and CSV and releases the lock in `finally`. Pass `--frames free` for orbit-only work or `--frames 8,11,16,20` and a metadata directory for scan-camera views. `--reps` and `--resolutions` can reduce an exploratory run.

## Camera

Select the capture directory in “Load capture metadata folder”, then choose frames 8, 11, 16, or 20. The viewer reads `frame_index`, `cameraPoseARFrame`, `intrinsics`, and `projectionMatrix` from the capture JSON. The observed frame JSON stores its matrices row-major; `src/camera.ts` converts those matrices into Three.js matrix objects. Intrinsics provide a projection fallback when a projection matrix is absent. Image paths are still selected separately.

The source capture JSON gives camera poses in ARKit world coordinates. This POC applies the supplied pose directly. The upstream Blender camera conversion could not be inspected in the present checkout, and no accepted Room.glb was available to validate room-origin and Blender/glTF axis transforms. Treat frame views as unverified camera alignment until those source transforms and an accepted scene revision are available.

## Interpretation / current environment

Verified on Windows with an ASUS Radeon RX Vega and AMD Ryzen 5 1600; installed physical memory reports 17.1 GB. Headed Playwright Chromium reported `ANGLE (AMD, ASUS Radeon RX Vega (0x0000687F) Direct3D11 …, D3D11)` and exposed `EXT_disjoint_timer_query_webgl2`. Default headless Chromium reported `ANGLE … SwiftShader Device …`; explicit headless `--use-angle=d3d11` reported the Radeon D3D11 renderer. The Windows adapter-memory field was 4,293,918,720 bytes and does not establish dedicated VRAM. No accepted final Room.glb exists in the named experiment: its artifact manifest says reconstruction stopped at a layout conflict and marks the only older preview GLB superseded diagnostic-only. Thus this turn did not produce room timings, room comparisons, reload measurements, Blender comparisons, or visual suitability findings. The browser smoke check confirms startup and diagnostics only. This prototype does not establish VLM performance.
