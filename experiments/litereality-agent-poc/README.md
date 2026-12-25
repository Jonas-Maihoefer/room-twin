# LiteReality-Agent PoC (Issue 18)

> **Current on `main`:** the scan-input converter and university TRELLIS.2 adapter are implemented, including a pinned-upstream installer and standalone image-to-GLB smoke tool. The complete Room Twin pipeline, Deep Agents harness, LiteLLM model factory, university DINO services and end-to-end live reconstruction are not operational as an integrated Room Twin workflow. Offline adapter tests are documented below; the latest PR #31 report did not verify a successful live GLB.

See the [active architecture](../../docs/architecture/architecture.md) and [stage/model status](../../docs/architecture/litereality-agent.md).

## Room rendering

[Native Blender setup, Docker selection, isolation and verification](NATIVE_RENDERING.md)
covers the default GPU camera backend and the 960 � 720 Office Room preview.
Reapply the upstream installer before using the new launcher.

## Local CPU GroundingDINO and DINOv2

The PoC supports four DINO execution choices through `LR_DINO_BACKEND`: `cpu` explicitly runs
both models in LiteReality-Agent's existing persistent local subprocess and forces `torch.device("cpu")`;
`local` preserves the explicit CUDA-capable local worker; `modal` selects the remote Modal function;
and `auto` preserves upstream automatic selection. `cpu` takes precedence over Modal credentials,
and an invalid CPU interpreter or failed worker is an error with no provider fallback.

GroundingDINO finds prompted objects and returns scored labels and image-space boxes used by object
crop refinement. DINOv2 extracts normalized CLS-token features used to group chair crops. Both use
the pinned upstream inference code and defaults (`IDEA-Research/grounding-dino-tiny` and
`facebook/dinov2-small`). CPU/GPU floating point outputs can differ slightly.

The integration remains a patch applied by `install_upstream.py`; it does not add another upstream
checkout or vendor LiteReality-Agent. TRELLIS supports university, Modal, and per-asset university-first
automatic fallback; it does not add a competing reconstruction pipeline.
Local DINO does not remove the other remote services required by the complete reconstruction pipeline.

## Layout reconciliation and strict reconstruction fidelity

The upstream layout solver uses the pinned `0.60 m` horizontal, `0.08 m` vertical, `15%` furniture
and `35%` other-category correction limits, followed by its geometric validation. The installer
restores these upstream limits; it does not clamp proposed corrections. Room Twin preserves its
stricter downstream checks (`5 mm`, `0.5%`, `0.25°`, and `5 mm` wall endpoints) for seed, authoring,
refinement and publish.

The original RoomPlan source remains immutable at `.litereality/spatial_baseline.json`. Once the
upstream layout checkpoint and Room Twin architectural checks pass, the accepted output is persisted
separately as `.litereality/reconciled_layout.json`. Strict downstream recipe and evaluated Blender
checks use that accepted reference. Reports continue measuring cumulative deviations from the
original source, including deliberate layout corrections. The accepted reference is bound to the
exact solver outputs, the source fingerprint and the effective layout policy; downstream outputs can
never replace it. See [the spatial-fidelity guide](spatial_fidelity/README.md) for policy details and
the safe resume and migration procedure for the office-room experiment.

### Isolated CPU environment

Use Python 3.12. These commands create an isolated inference environment, separate from Room Twin's
backend environment. The pinned versions align with the upstream Modal image (PyTorch 2.5.1,
Torchvision 0.20.1, Transformers 4.51.3, Pillow 11.1.0, NumPy 1.26.4). The PyTorch CPU wheel index
is used for Torch packages. PyTorch's version table pairs 2.5.1 with Torchvision 0.20.1, and the
Transformers 4.51.3 install guide lists PyTorch 2.0+ as tested. See the [PyTorch version table](https://pytorch.org/get-started/previous-versions/)
and [Transformers 4.51.3 install guide](https://huggingface.co/docs/transformers/v4.51.3/installation).
The exact model-checkpoint combination still needs the real CPU smoke run before runtime support is
claimed on a platform.

PowerShell:

```powershell
py -3.12 -m venv "$HOME\litereality-dino-cpu"
& "$HOME\litereality-dino-cpu\Scripts\python.exe" -m pip install --upgrade pip
& "$HOME\litereality-dino-cpu\Scripts\python.exe" -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.5.1+cpu torchvision==0.20.1+cpu
& "$HOME\litereality-dino-cpu\Scripts\python.exe" -m pip install -r experiments/litereality-agent-poc/requirements-dino-cpu.txt
```

Linux:

```bash
python3.12 -m venv "$HOME/litereality-dino-cpu"
"$HOME/litereality-dino-cpu/bin/python" -m pip install --upgrade pip
"$HOME/litereality-dino-cpu/bin/python" -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.5.1+cpu torchvision==0.20.1+cpu
"$HOME/litereality-dino-cpu/bin/python" -m pip install -r experiments/litereality-agent-poc/requirements-dino-cpu.txt
```

In the ignored experiment `.env`, set `LR_DINO_BACKEND=cpu`, `LR_DINO_PYTHON` to the **absolute**
path to that environment's Python executable, and optionally `LR_DINO_CPU_THREADS=6`. On Windows use
`C:\Users\<you>\litereality-dino-cpu\Scripts\python.exe`; on Linux use
`/home/<you>/litereality-dino-cpu/bin/python`. The thread count must be a positive integer. If unset,
PyTorch chooses its normal thread count. CPU overrides are scoped to this DINO worker process.

For example, the ignored experiment `.env` contains:

```dotenv
LR_DINO_BACKEND=cpu
LR_DINO_PYTHON=C:/Users/<you>/litereality-dino-cpu/Scripts/python.exe
LR_DINO_CPU_THREADS=6
```

`LR_DINO_BACKEND=cpu` selects the worker backend; it does not enable DINO in the ingest stage. Pass
`--use-dino` explicitly to activate GroundingDINO crop refinement and DINOv2 chair grouping. From
the pinned upstream checkout, the exact commands are:

```powershell
litereality run .\path\to\scan --through ingest --use-dino
litereality stage ingest .\path\to\scan --use-dino
```

To guarantee fresh CPU inference for verification or benchmarking, force ingest. This recomputes
crop generation and passes `--force-bbox-polish` through to the bbox completion marker; changing
`LR_DINO_CPU_THREADS` alone does not invalidate cached results.

```powershell
litereality run .\path\to\scan --through ingest --force ingest --use-dino
litereality stage ingest .\path\to\scan --use-dino --force
```

The ingest cache identity includes the selected backend and both checkpoint IDs. The bbox-polish
marker records the same identity and crop fingerprint, so an unchanged backend can reuse valid
work. CPU usage JSONL records are opt-in through `LR_DINO_USAGE_LOG` and include the actual backend,
checkpoint, UTC timestamps, monotonic elapsed time, success state, and cold/warm status. Existing
local-backend usage logging is retained and tagged as `local`; explicit CPU calls are tagged `cpu`.

Clone exactly the pinned upstream revision once, then apply the committed integration (including
the existing university TRELLIS adapter):

```bash
git clone https://github.com/LiteReality/LiteReality-Agent.git
git -C LiteReality-Agent checkout 28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1
python experiments/litereality-agent-poc/install_upstream.py LiteReality-Agent
python -m pip install -r experiments/litereality-agent-poc/requirements-physics.txt
```

The first smoke run downloads the public checkpoints from Hugging Face into the normal Hugging Face
cache for the configured user. Set `HF_HOME` before the run to choose a cache directory. Later runs
reuse the local weights. To reuse them without network access, download both checkpoints once, then
set `HF_HUB_OFFLINE=1` (or `TRANSFORMERS_OFFLINE=1`) for subsequent runs.

### Smoke test and benchmark

Run with one or more ordinary upright images. The utility passes `upright=False` so scanner-specific
rotation is not applied to these photos. It validates real boxes, labels and scores plus finite,
384-dimensional, L2-normalized default DINOv2 embeddings, writes `dino-results.json`, and closes the
persistent worker. `--annotated` additionally writes boxes over each source image.

```powershell
& "$HOME\litereality-dino-cpu\Scripts\python.exe" experiments/litereality-agent-poc/dino_smoke.py `
  --upstream .\LiteReality-Agent `
  --image .\chair.jpg `
  --prompt "chair ." `
  --threads 6 `
  --output $HOME\dino-smoke `
  --annotated
```

```bash
"$HOME/litereality-dino-cpu/bin/python" experiments/litereality-agent-poc/dino_smoke.py \
  --upstream ./LiteReality-Agent \
  --image ./chair.jpg --image ./chair-side.jpg \
  --prompt "chair ." --threads 6 --benchmark --iterations 5 \
  --output "$HOME/dino-smoke" --annotated
```

The utility reports worker startup, cold first calls (including model loading and any download),
warm detection latency, warm embedding latency and batch size, software versions, image dimensions,
effective threads/device and model IDs. It does not claim download time separately from cold model
loading. Run separate processes with `--threads 4`, `6`, and `12` to compare thread counts. Record the
script records OS, CPU string, installed RAM and dependency versions. Its memory fields report caller
peak working set and a conservative worker process-tree upper bound (sum of member high-water marks).
Run benchmarks on representative images and compare medians/ranges; p95 is reported only over the
recorded warm samples. Inference is CPU and memory intensive, especially during first model load.

On the Windows 10 development host with an AMD Ryzen 5 1600 (6 cores / 12 threads), 16 GiB RAM,
CPU-only PyTorch 2.5.1+cpu and the dependencies above, two 1920x1440 room frames produced the
following observed warm times with the default checkpoints. Each run used two measured warm
iterations per image; DINOv2 batches contained two images:

| Worker threads | GroundingDINO warm per image, median (range) | DINOv2 warm single image, median (range) | DINOv2 batch of 2, median (range) |
| ---: | ---: | ---: | ---: |
| 4 | 11.87 s (11.09–14.28) | 0.166 s (0.165–0.183) | 0.322 s (0.316–0.328) |
| 6 | 11.65 s (11.54–11.86) | 0.200 s (0.198–0.203) | 0.388 s (0.376–0.399) |
| 12 | 7.47 s (7.34–7.77) | 0.154 s (0.151–0.157) | 0.281 s (0.274–0.288) |

The 4- and 12-thread runs reported cold GroundingDINO calls of about 228 s and 220 s and cold
DINOv2 calls of about 47 s each. Cold timings include model initialization and any download and
vary with cache and disk state; these small runs are not a general performance guarantee. They
suggest 12 threads for faster warm detection on this host, while 6 remains a reasonable default
when other work shares the CPU. In the 12-thread run, caller peak working set was 304 MB and the
worker process-tree upper bound was 2.22 GB. These measurements were actually run on the Ryzen 5
1600 and do not represent Modal GPU performance.

For repeated benchmarking, pass at least two representative images with `--benchmark --iterations 5`.
Run the command separately with `--threads 4`, `6`, and `12` to compare settings. A single-image
smoke run does one warm round and validates the real model outputs.

### Configuration and troubleshooting

Configuration precedence remains process environment, upstream checkout `.env`, experiment `.env`,
then upstream `models.env`. `RunContext` serializes the selected backend, both checkpoint IDs,
interpreter and thread count into stage subprocesses. Explicit `cpu` is checked before Modal
credentials. To return to the existing remote provider set `LR_DINO_BACKEND=modal`; to restore
automatic selection set `auto`.

If the interpreter fails, verify that `LR_DINO_PYTHON` points to the environment executable and run
`<interpreter> -m pip show torch torchvision transformers pillow numpy`. If the worker reports a
missing model dependency, reinstall the isolated requirements. If checkpoint download fails, verify
Hugging Face access and cache permissions; no provider fallback occurs. To debug model download use
`HF_HUB_VERBOSITY=info`. The service starts once and keeps both loaded models in process memory until
the pipeline ends.

### Intentional scope extension and acceptance tracking

CPU inference is an additional explicit mode for local development. It does not satisfy the
Modal-only live L4 acceptance criteria in issue #27 or the Modal GPU evidence required by #30.
This changes the previously Modal-only DINO design recorded in #18/#27; CPU-specific acceptance is
tracked independently: provider selection, real CPU detections and embeddings, subprocess reuse,
thread configuration and reproducible setup. Modal and TRELLIS results must be verified separately.

Windows 10 with Python 3.12.10 and the Ryzen 5 1600 was exercised for real CPU inference. Linux
commands are documented but were not exercised in this change. Do not treat mock tests or results
from other hardware as proof of Ryzen 5 1600 performance.

Experiment, getrennt von der OpenUSD-Pipeline in `backend/`.

- [UPSTREAM.md](UPSTREAM.md): welcher Upstream-Stand verwendet wird
- [INPUT_COMPATIBILITY.md](INPUT_COMPATIBILITY.md): welches Eingabeformat Upstream erwartet und wie unsere Daten umgewandelt werden

## Stand

Der Scan-Konverter bleibt unverändert. Dieses Experiment enthält zusätzlich einen schlanken Adapter für TRELLIS.2, der ausschließlich den universitären Dienst unter `https://trellis.aurilabs.de` verwendet. Die übrigen Agent-, LLM- und Orchestrierungsarbeiten gehören zu anderen Workstreams.

## Einrichtung

Python 3.12 mit `numpy` und `opencv-python-headless`, am besten in einer eigenen Umgebung außerhalb des Projekts:

```bash
python -m venv ~/litereality-venv
~/litereality-venv/Scripts/python.exe -m pip install numpy opencv-python-headless
```

Auf Linux und macOS heißt das Programm `~/litereality-venv/bin/python`. Getestet ist nur Windows.

## Benutzung

Im Ordner `room-twin`:

```bash
python experiments/litereality-agent-poc/cli.py --scan backend/testdata --output ~/litereality-out
```

| Parameter | Bedeutung |
|---|---|
| `--scan` | Ordner mit `frames.json`, `room.usdz` und den Frame-Dateien |
| `--output` | Ausgabeordner. Bitte außerhalb von Git, damit keine Scan-Daten committet werden. |

Die Frame-Dateien werden über die Namen aus `frames.json` gefunden, egal in welchem Unterordner des Scan-Ordners sie liegen.

## Was das Programm tut

1. **Prüfen.** Gibt es den Scan-Ordner, `frames.json` und `room.usdz`, und gibt es für jedes Foto die drei Dateien (Bild, Tiefe, Konfidenz)? Wenn nicht, bricht das Programm ab, **bevor** es etwas schreibt.
2. **Umwandeln.** Pro Foto entstehen vier Dateien im Ausgabeordner, dazu `room.usdz`:
   `frame_NNNN.json`, `frame_NNNN.jpg`, `depth_NNNN.png`, `conf_NNNN.png`.

## Wiederaufnahme

Wird ein Lauf unterbrochen, startest du denselben Befehl nochmal. Ein Foto gilt als fertig, wenn alle vier Dateien im Ausgabeordner vorhanden sind. Fertige Fotos werden übersprungen. Fehlt von einem Foto eine Datei, wird es neu gemacht.

## Exit-Codes

| Code | Bedeutung |
|---|---|
| `0` | alles gut |
| `2` | die Eingabe ist ungültig (Ordner oder Datei fehlt) |

## Bekannte Grenzen

- Das Programm prüft nur, ob die Dateien da sind, nicht, ob ihr Inhalt in Ordnung ist. Eine kaputte `frames.json` führt zu einem Absturz mit Fehlermeldung.
- Wird ein Lauf mitten in einer Datei abgebrochen, kann eine halbe Datei zurückbleiben. Dann den Ausgabeordner löschen und neu starten.
- Gleiche Dateinamen in verschiedenen Unterordnern werden nicht erkannt, es zählt der letzte gefundene.
- Es gibt keinen Parameter `--max-spend-usd`, weil die Scan-Umwandlung selbst nichts kostet.
- Das Issue nennt als Beispiel `python -m ... run`. Hier ist es ein einzelnes Skript ohne Unterbefehle.
- `NEAR` und `FAR` der Projektionsmatrix (0,01 und 100) sind Annahmen und stehen nicht in den Scan-Daten.
- Die Prüfung der Pose-Konvention ist visuell und nur für einen Stuhl in zwei Frames erfolgt.
- Die Scan-Umwandlung benötigt weiterhin `numpy` und `opencv-python-headless`; die LiteReality-Agent-Integration ist in [UPSTREAM.md](UPSTREAM.md) auf einen Commit gepinnt.

## TRELLIS.2 providers

The default `TRELLIS_BACKEND=university` preserves the university-only behavior. Explicit `modal`
uses only the deployed Modal function. `auto` checks the university service separately for each new,
uncached asset and uses Modal only when a read-only preflight confirms a DNS/connect failure or the
recognized FRP reverse-proxy outage page. Authentication, busy responses, ambiguous POSTs, accepted
jobs, polling/download errors and invalid output never trigger fallback. Pending work always resumes
with the provider that accepted it. No local or Nosana fallback is implemented.

### Configuration and dependencies

From this directory, create a local configuration file:

```powershell
Copy-Item .env.example .env
```

Set the key and quality mode in `experiments/litereality-agent-poc/.env`:

```dotenv
TRELLIS_API_KEY=your_actual_api_key
TRELLIS_MODE=normal
TRELLIS_BACKEND=university
MODAL_TRELLIS_APP=litereality-trellis-l4
MODAL_TRELLIS_FUNCTION=trellis
MODAL_ENVIRONMENT=main
MODAL_TOKEN_ID=
MODAL_TOKEN_SECRET=
MODAL_PROFILE=
MODAL_GPU_USD_PER_SECOND=0.000206
TRELLIS_USAGE_LOG=outputs/trellis-usage.jsonl
```

Modal authentication uses the standard token pair or a named profile in `~/.modal.toml`. Modal
credentials are required only when Modal is explicitly selected or when auto fallback is needed.
Install the optional client with `python -m pip install -r experiments/litereality-agent-poc/requirements-modal.txt`;
university-only mode does not need the Modal SDK.
The default remains `university`; invalid backend names fail before any provider call. Both backends
retain `TRELLIS_MODE=fast` → `512`, `normal` → `1024_cascade`, seed 42, simplify 0.95 and texture
size 1024. The deployed Modal function does not expose a decimation option, so decimation remains
the deployed service default; university decimation remains controlled by its API.

`TRELLIS_MODE` accepts exactly `fast` (`pipeline_type=512`) or `normal` (`pipeline_type=1024_cascade`, the default). Change only this value to switch quality. The experiment-local `.env` value takes precedence over a process environment value; if the file leaves it unset, the process environment is used, then the default is `normal`. Invalid values stop before any API request. The API key is read from the experiment-local `.env` or process environment without exporting `.env` values into the process environment. It is required only when a remote request is needed; a verified completed result can be reused without it. The adapter resolves `.env` from the experiment directory, regardless of the current working directory. `.env` is ignored by Git; `.env.example` contains no secret.

Install the adapter's small HTTP/configuration dependencies in the Python environment used for the PoC:

```powershell
python -m pip install -r experiments/litereality-agent-poc/requirements-remote.txt
```

The upstream LiteReality-Agent package has its own dependencies. On a new machine, check out the pinned upstream commit and install its requirements once. If that checkout already exists, rerun the installer against it; do not clone a second copy:

```powershell
$upstream = 'C:\path\to\existing\LiteReality-Agent'
$python = 'C:\path\to\existing\python.exe'
git -C $upstream rev-parse HEAD
& $python experiments/litereality-agent-poc/install_upstream.py $upstream
```

The installer refuses a different commit. It adds university and Modal TRELLIS services under the upstream TRELLIS package, selects them through the production registry, and patches reconstruction-stage cache validation and backend-sensitive stage identity. It upgrades the existing university-only patch in place and remains repeatable. Automatic chair-quality repair remains disabled: standard `run` and `stage` commands do not enable it, `--chair-qc` fails clearly, and direct `repair_scan` cannot submit work. Upstream GroundingDINO/DINOv2 behavior and scan conversion are preserved.

### Optional Modal client, adapter install, and deployed function

These are separate steps. Install the optional client into the Python environment that runs the
pipeline; apply the adapter to the pinned upstream checkout with the installer above; deploy the
remote Modal function only when creating/updating infrastructure. This repository consumes the
already deployed `litereality-trellis-l4/trellis` function and does not redeploy it.

### Non-billable preflight and single-object smoke test

Use a representative, single-object JPG or PNG:

```powershell
$python experiments/litereality-agent-poc/trellis_smoke.py --preflight
$python experiments/litereality-agent-poc/trellis_smoke.py path/to/chair.png --output $env:TEMP/trellis-smoke
# Optional one-process overrides. The experiment .env is not modified.
$python experiments/litereality-agent-poc/trellis_smoke.py path/to/chair.png --backend modal --mode fast --output $env:TEMP/trellis-smoke --usage-log $env:TEMP/trellis-smoke/usage.jsonl
```

The preflight checks the installed registry and configured provider SDK, credentials, deployment
lookup, and pricing without spawning a generation. University-only mode does not require Modal;
Modal-only mode does not require or probe university. In auto mode, both provider configurations
are checked before the first uncached dispatch. The smoke command uses the production router and
prints configured/actual provider, fallback reason, GLB and metadata paths, elapsed time, cost
basis, and FunctionCall ID where available. CLI backend/mode overrides apply only to that process
and take precedence over `.env`; otherwise the existing `.env`-first configuration precedence is
retained. Repeating the same request/output location reuses a validated cache without another call.

The output contains the GLB and `.trellis.json` sidecar. PNG transparency is retained. The API
determines mesh/export settings; upstream `simplify`, `decimation`, and `texture_size` values are
accepted only at their interface defaults, and unsupported non-default options are rejected.

### Retry, resume, and recovery

Assets are submitted sequentially, with one outstanding job per run. A `429`, a positively identified busy `503` (including the documented `This device is currently in use` application error), or the recognized FRP reverse-proxy 404 HTML page can be retried at most three times. The client waits five minutes by default and respects a usable `Retry-After` header within the asset deadline. Generic POST timeouts, resets, gateway responses, redirects, and malformed accepted-job responses are treated as ambiguous; they are not retried. Exhausted explicit busy responses are recorded as rejected so a later invocation can retry. The marker in `<asset>.trellis.json` prevents automatic resubmission after a restart.

Status and result GETs retry ordinary temporary failures at most three times with two- and four-second backoff. Recognized FRP outages retry the same job ID at approximately 60-second intervals until the bounded asset/poll deadline. Requests never follow redirects, so the API key is not forwarded to another host. Polling is limited to 600 seconds and an asset to 1,800 seconds by default. A timed-out job ID remains in its sidecar and a later run resumes that same job. A reachable JSON 404 marks a job lost; it does not start a replacement.

The sidecar is written atomically. Completed outputs are reused only if the university provider, input SHA-256, seed, mode, pipeline type, GLB SHA-256, and basic GLB structure all match. Downloads stream to a `.glb.part` file in the output directory and are validated before replacing the final GLB. A failed replacement leaves any previous file in place, but the stage reports failure and that old file is not considered a match for the changed request.

For `outcome_unknown`, first check the university service or ask the lab operator whether a job was accepted. Only after confirming that no duplicate GPU job is active, deliberately remove that asset's `.trellis.json` sidecar to allow a fresh submission. For a `lost` job, confirm it is no longer available, then remove the sidecar if regeneration is intended. An explicitly rejected submission is recorded as `rejected` and may be retried on a later run; an inference job that reached `failed` is not automatically repeated. Inspect a failed job before deliberately clearing its sidecar to regenerate. Corrupt or unreadable metadata also stops before a new submission. Do not clear a sidecar merely to bypass a failure. No job-management CLI is included.

The lab machine and reverse proxy may be unavailable or disconnect during inference. The observed FRP 404 page, including its linked `frp` text, is distinguished from application JSON 404 responses. Explicit busy responses can be retried, while generic 503 gateway responses and exhausted FRP submission outages are treated as ambiguous and cannot trigger an automatic duplicate. Unrecognized HTML, empty responses, and malformed JSON are handled as bounded errors. Streamed downloads enforce the asset deadline between chunks and close responses on success, failure, and retry. Server-provided diagnostics are redacted before they enter reports or sidecars. University charges remain unknown because direct API charges are not specified. Client elapsed time and server generation/export timings remain separate.

Both services persist lifecycle usage to `TRELLIS_USAGE_LOG` when configured. A relative log path is
resolved against this experiment directory; an absolute path is used as supplied. Modal records
include the FunctionCall ID and a clearly labeled GPU-equivalent estimate based on observed client
wait intervals and `MODAL_GPU_USD_PER_SECOND`; client wait is not confirmed or billed GPU time, and
interruption gaps remain unknown. University charges remain unknown. Cache reuse, readiness checks,
fallback decisions, rejected unsubmitted requests, failed/ambiguous attempts, and resumed calls are
distinguishable. Missing, unreadable, or truncated usage files fail aggregation rather than produce
a complete-looking report. Aggregate the same log that the pipeline writes:

```powershell
$python experiments/litereality-agent-poc/trellis_usage.py outputs/trellis-usage.jsonl --output outputs/cost-report.trellis.json
```

See the [sample structured report](trellis-usage-cost.example.json). Modal CPU/RAM, startup and idle
charges are unknown unless later telemetry makes them attributable; university monetary charges
also remain unknown. The reference GPU rate is $0.000206 per second and does not imply actual
invoiced cost or cap provider spending. A full pipeline run remains issue #30 work and is not part
of this smoke test.

Automatic chair-quality repair is temporarily unsupported in this PoC; ordinary TRELLIS chair reconstruction continues to work. A pre-existing pending repair job from an earlier branch version is left untouched and stops ordinary reconstruction with a manual-recovery diagnostic. Do not delete or edit its sidecar or reference until the accepted job has been deliberately recovered. Findings **M** (repeated repair interruptions can overwrite repair references/backups) and **N** (a resumed repair can use a mode different from the current configuration) are deferred because the automatic repair paths are disabled. They are not claims of implemented repair recovery. Track safe re-enablement in [issue #35](https://github.com/Jonas-Maihoefer/room-twin/issues/35); it is not required for the first end-to-end pipeline run.

At the upstream pipeline boundary, the runner records the effective TRELLIS mode and backend in the reconstruction stage cache identity. Stage reuse establishes the scan and roots from `RunContext`, reuses upstream `_expected_by_branch`, `_asset_is_built`, and `_missing_assets` semantics for TRELLIS, procedural objects, and openings, then validates every expected TRELLIS reference, provider provenance, sidecar, configured mode, and GLB. Auto mode can reuse validated results from either approved provider; explicit modes match provider provenance. Procedural-only output remains reusable when its required artifacts exist. A changed input, seed, quality mode, provider identity or deployment identity invalidates affected TRELLIS results, and rebuilding reconstruction continues to invalidate downstream stages. Completion checks do not submit inference or load generation models.

### Automated tests and live verification

The PoC suite requires the exact pinned upstream checkout; the integration fixture fails if it is
missing so the behavioral tests cannot disappear as skips. From the repository root, install the
test and upstream dependencies, install the pin, and run all checks:

```powershell
$upstream = "$env:TEMP/litereality-agent"
$python = 'C:\path\to\pipeline-python.exe'
$upstream = 'C:\path\to\existing\LiteReality-Agent'
git -C $upstream rev-parse HEAD
& $python -m pip install -r experiments/litereality-agent-poc/requirements-test.txt
& $python experiments/litereality-agent-poc/install_upstream.py $upstream
$env:LITEREALITY_UPSTREAM_CHECKOUT = $upstream
$env:LR_UPSTREAM_CHECKOUT = $upstream
& $python -m compileall -q experiments/litereality-agent-poc
& $python -m pytest experiments/litereality-agent-poc/tests experiments/litereality-agent-poc/model_gateway/tests experiments/litereality-agent-poc/deepagents_harness/tests -q -rs
```

The suite exercises the actual settings parser, production model registry, CPU worker service, real
CLI/RunContext/runner and stage subprocess environment, bbox refinement, chair grouping, cache and
completion markers, CPU failure boundary, existing Modal/local/auto selection, TRELLIS adapter,
installer fresh install/upgrade/idempotence, and relative configuration after moving the experiment.
Model inference is isolated behind a deterministic subprocess worker in CI; tests do not download
weights or require GPUs, paid credentials, live Modal calls, or the university service.

Final CPU correction verification on 2026-12-02 used a clean checkout at pinned upstream commit `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`; the installer succeeded twice, and the patched upstream package compiled. The full PoC suite passed (**84 passed, 0 failed, 0 skipped**), including **32 actual pinned-upstream behavioral cases**. Coverage includes explicit CPU inference error propagation, valid empty/no-chair results, actual GroundingDINO crop refinement and DINOv2 chair grouping through the production registry, CLI/runner/RunContext/stage environment, cache and force behavior, usage records, backend selection, and installer upgrade/idempotence/relocation. The worker tests inject model, startup, and RPC failures; model weights are not downloaded in CI. The earlier accepted Ryzen 5 1600 real inference and benchmark results are reused; no new model-weight smoke or performance benchmark was run because no local checkpoint cache was available and model execution code was not changed by this correction. This CPU verification does not satisfy the separate Modal acceptance criteria in #27 or #30.
