# LiteReality-Agent processing and model architecture

LiteReality-Agent is the sole supported backend direction. Room Twin pins the upstream reference at [`28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`](https://github.com/LiteReality/LiteReality-Agent/tree/28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1). This describes the upstream design and Room Twin's target adaptations; it does not claim that the full pipeline is integrated or running on Room Twin `main`.

## Processing stages

The upstream runner records prerequisites, stage completion and resumable state in a per-run workspace. The public stages form two phases: deterministic scene initialization and agentic realism authoring.

| Stage | Responsibility | Main input / intermediate | Output | Room Twin status |
| --- | --- | --- | --- | --- |
| `ingest` | Copy and normalize scan files into the run workspace; prepare capture and room inputs for downstream stages | LiteReality-Agent scan layout: per-frame RGB and metadata, depth/confidence images, and RoomPlan `room.usdz` | Ingested capture and scene-init workspace | Room Twin input converter exists and has been checked with the upstream frame loader; full upstream ingest is not wired into an app/backend service |
| `reconstruct` | Build scene/object geometry from capture evidence; use detection/visual features and 3D asset generation or configured procedural routes; run generated-asset checks | Ingested RGB-D frames, RoomPlan model, object detections/regions | Reconstructed objects, references/crops and route metadata | TRELLIS.2 university adapter, pinned-upstream installer and reconstruction-cache changes are implemented on `main`; full Room Twin runner is not. A successful live GLB remains unverified. |
| `seed` | Deterministically assemble the reconstructed objects and room structure into a seed room representation | Reconstructed objects and room geometry | Seed `Room.py` / scene manifest and evidence used for authoring | Upstream stage; not integrated on `main` |
| `author` | Run coding agents against the seed room and scan evidence to refine the room; optional polish includes object refinement, materials and quality review | Seed room, captured evidence, scoped tools and instructions | Authored room code/assets and optional realism-pass artifacts | Deep Agents replacement and LiteLLM model integration remain in progress under #28/#29 |
| `publish` | Compile the room representation and make final outputs available in the upstream run workspace/viewer | Authored `Room.py` and referenced assets | Compiled room outputs including GLB/Blender deliverables and viewer-ready output | Upstream stage; not integrated or delivered to Swift on `main` |

### Model responsibilities and dependencies

- **GroundingDINO** provides open-vocabulary 2D detections used by upstream detection/box-refinement and opening-matching paths. It produces image-space boxes and labels; it is not the final 3D geometry generator.
- **DINOv2** provides visual embeddings used by upstream model paths. GroundingDINO and DINOv2 requests are independent inference workloads; they do not depend on TRELLIS output.
- The PoC's explicit `LR_DINO_BACKEND=cpu` extension uses the existing persistent DINO subprocess and forces both models onto CPU. The upstream `local`, `modal`, and `auto` choices remain available. This local development option does not satisfy issue #27's Modal L4 deployment or live GPU acceptance, and it does not change the remaining remote dependencies of the full pipeline.
- **TRELLIS.2** generates 3D object assets from image evidence for reconstruction routes that use it. It is an input to reconstruction/seed assembly, not to the agent's language-model gateway. `TRELLIS_BACKEND=university|modal|auto` selects the existing university API, deployed Modal L4 function, or per-new-asset university-first fallback. The default remains `university`; see the [PoC adapter guide](../../experiments/litereality-agent-poc/README.md) and [reproducible L4 deployment recipe](../../experiments/litereality-agent-poc/modal-trellis-l4.md).
- The pipeline can also use procedural object routes. In upstream, the reconstruction stage accounts for multiple routes and validates expected artifacts before treating a stage as complete.
- The authoring agent uses render/evidence tools, material search, view selection, a critic, grid and collision tools. These tools operate on the run/room context. Their orchestration does not own model-provider authentication or GPU inference.
- `room_ops` owns the portable room representation, compilation, rendering and export. The pipeline owns stage ordering, prerequisites and resume state. Inference models own model calls; runtime adapters own where those calls execute.

## University TRELLIS.2 service interface

Room Twin implements the service client in [`trellis_service.py`](../../experiments/litereality-agent-poc/trellis_service.py), and [`install_upstream.py`](../../experiments/litereality-agent-poc/install_upstream.py) patches the pinned upstream checkout to register it. The adapter uses the service base `https://trellis.aurilabs.de` and the following observed contract:

| Operation | Request / response observed in the adapter |
| --- | --- |
| Submit | `POST /v1/jobs`; sends multipart `image`, `pipeline_type` and `seed`; expects HTTP `202` JSON containing a validated `id` job identifier |
| Check job | `GET /v1/jobs/{id}`; expects JSON `status` in `queued`, `running`, `done` or `failed`, with optional queue counts and timings |
| Download | `GET /v1/jobs/{id}/result.glb`; streams a GLB that is validated before atomically replacing the output file |
| Authentication | Sends `X-API-Key` from `TRELLIS_API_KEY`; the adapter reads the experiment-local `.env` first or process environment fallback. The `.env` is ignored by Git. |
| Mode | `TRELLIS_MODE=fast` maps to pipeline type `512`; `normal` maps to `1024_cascade`. Default is `normal`. |

Each asset's result is stored as `<asset>.glb` with `<asset>.trellis.json` recovery/cache metadata. Requests remain sequential to reuse the single warm Modal L4. University jobs preserve accepted-job resume, bounded retries and ambiguous-submission safeguards. Modal calls persist FunctionCall IDs and resume without duplicate dispatch. `auto` performs a read-only university reachability check for each new asset, and only routes to Modal when pre-acceptance unavailability is established; unresolved work keeps its original provider. Cache validation checks provider provenance, quality, input hash and GLB integrity. Structured usage records distinguish known charges, GPU-equivalent estimates and unknown charges; university monetary costs remain unknown absent billing evidence. Automatic chair-quality repair is disabled in this PoC.

The Modal estimate uses a configurable GPU price (reference L4 rate $0.000206/GPU-second) multiplied by client elapsed wait only as a labeled GPU-equivalent estimate. This is not confirmed billed GPU time, and actual Modal invoices are not currently attributed to individual calls. See the [usage aggregation interface](../../experiments/litereality-agent-poc/trellis_usage.py).

These are details of the client implementation, not a separately negotiated service guarantee. The adapter tests exercise request/response behavior with mocks; the merged PR report did not establish a successful live GLB. Do not infer queue availability, service-level timing, billing or long-term API stability from the code. See the [complete adapter setup and recovery guide](../../experiments/litereality-agent-poc/README.md).

```mermaid
flowchart LR
    CAP["Room Twin scan<br/>RoomPlan + RGB-D"] --> ING["ingest<br/>normalize and stage scan"]
    ING --> REC["reconstruct"]
    REC --> DET["GroundingDINO<br/>image detections"]
    REC --> EMB["DINOv2<br/>visual embeddings"]
    REC --> TRE["TRELLIS.2 or<br/>procedural asset route"]
    DET --> REC
    EMB --> REC
    TRE --> SEED["seed<br/>deterministic room assembly"]
    REC --> SEED
    SEED --> AUTH["author<br/>Deep Agents target harness"]
    AUTH --> PUB["publish<br/>compile and export"]
    PUB --> OUT["GLB / Blender / viewer<br/>upstream outputs"]
    AUTH -. "model requests through gateway" .-> GW["LiteLLM Gateway"]
```

The reconstruction model connections show inference used by reconstruction. Exact routing is selected by the configured model/runtime registry, not by the agent harness. The dashed gateway edge is a Room Twin target adaptation and is not yet integrated.

## Agent harness and model gateway

Upstream's harness interface accepts a session specification and yields normalized agent events/results. At the pinned upstream revision, provider implementations include **Codex** and **Claude Code**. Their capabilities differ; the upstream architecture documents limits in tool allowlists, shell isolation, hooks, event traces and cost reporting. These are upstream capabilities, not Room Twin's target harness.

Issue [#28](https://github.com/Jonas-Maihoefer/room-twin/issues/28) specifies LangChain **Deep Agents** as the replacement harness for Room Twin. The intended harness responsibilities are the agent loop, session lifecycle and limits, capability-tool registration, filesystem permissions/isolation, event normalization, cancellation/errors and checkpoints. It should integrate at upstream's agent harness/session boundary and migrate agentic roles, while preserving instructions, tool schemas and per-session allowlists. Shell, Blender and custom tool access must be explicitly scoped; input paths and writable roots must be isolated to the run workspace. These are requirements, not implemented guarantees on `main`.

Issue [#29](https://github.com/Jonas-Maihoefer/room-twin/issues/29) specifies **LiteLLM Gateway** as the model-provider seam. Deep Agents receives an injected LangChain `BaseChatModel` from the LiteLLM-backed factory. The harness controls the agent loop and tools; LiteLLM handles model routing, provider API access and usage data. Replacing a model/provider should be a gateway/configuration change when the model supports the needed interface, without provider-specific logic in agent tools. A gateway key should be scoped for the pipeline; provider keys belong in gateway secrets/environment, never in source control, prompts, agent tools or logs. No credential values belong in this documentation.

The target dependency chain is:

```mermaid
flowchart LR
    ROLES["Agentic coding roles<br/>author, materials, critic, refine, procedural"] --> DA["Deep Agents harness"]
    DA -->|"LangChain model interface"| LITELLM["LiteLLM Gateway"]
    LITELLM -->|"configured route and gateway credentials"| OR["OpenRouter intended in requested PoC table"]
    OR --> MODEL["Coding model identifier<br/>requires reconciliation"]
    DA --> TOOLS["Scoped capability tools<br/>files, render, critic, collision"]
    TOOLS --> RUN["Isolated run workspace"]
```

The OpenRouter route/model is the requested initial table below, but it conflicts with the latest #18/#28/#29 issue text, which calls for owner-provided DeepSeek V4.1 API access and an endpoint/model identifier verified against that access. No checked-in `main` configuration settles this discrepancy. Draft [PR #32](https://github.com/Jonas-Maihoefer/room-twin/pull/32) explores gateway routes and other model benchmarks; it does not verify the requested `deepseek-v4.1-flash-1017` identifier. Do not silently substitute an identifier or provider.

## Cost and security objectives

The PoC's primary operating objective is the lowest practical cost while keeping reconstruction quality acceptable. Prefer inexpensive interchangeable models and university-hosted inference where it is practical; avoid unnecessary commercial API charges and rented GPUs. Keep model selection/provider selection independent from agent implementation, and record actual usage/cost rather than treating unknown cost as zero. Issue #29 and draft [PR #32](https://github.com/Jonas-Maihoefer/room-twin/pull/32) include gateway/request-accounting experiments; complete accounting and the joint end-to-end run are not operational on `main`.

Every coding role in the requested initial setup—author, materials, critic/quality, refine and procedural asset authoring—uses the same requested initial coding model through LiteLLM. Direct visual-analysis roles (including classify, chair-judge, completeness and critic VLM calls) are separate model calls in upstream and are intended to use the configured DeepSeek V4.1 API according to #18/#29. The exact model identifier, provider and multimodal support remain subject to the issue discrepancy above.

Deep Agents tools should receive only the paths and operations required for the current session. Isolate input scans and generated files to a run-scoped workspace; enforce read/write roots and per-session tool allowlists; scope subprocess, shell and Blender access; redact credentials and avoid passing provider secrets into agent prompts or tool environments. These are #28 requirements, not confirmed safeguards in Room Twin `main`.

## Room Twin adaptations

- Normalize Room Twin's aggregate `frames.json`, raw little-endian depth and confidence data into the pinned upstream's one-file-per-frame JSON/JPEG/PNG layout. This converter is implemented and its compatibility was checked with the upstream loader/projection logic.
- Keep upstream LiteReality-Agent unvendored. The TRELLIS adapter installer checks the pinned commit before patching it, connects reconstruction to the university service, enforces route-aware cache completion, and disables the automatic chair repair path until its resume/backup issues are resolved.
- Replace upstream Codex/Claude Code harness choices with Deep Agents under #28; route models through LiteLLM under #29. These harness/gateway adaptations are not yet integrated on `main`.
- Keep inference runtime/provider configuration separate from agent orchestration to support cost-conscious swaps without provider-specific logic in agent tools.
- The local CPU DINO mode is an opt-in PoC execution mode for independent detector/embedding checks; it does not replace the Modal DINO baseline used by the Modal-specific acceptance criteria.

## Initial PoC model and deployment target

This is the requested **initial PoC configuration**, not a permanent model restriction. The gateway and independent model/runtime configuration are intended to permit later swaps. Issue text and current implementation do not yet establish a single consistent coding-model provider/identifier; see the discrepancy below.

| Component | Initial PoC model/service | Target deployment | Decision/status |
| --- | --- | --- | --- |
| Coding agents | `deepseek-v4.1-flash-1017` | OpenRouter through LiteLLM | Requested initial configuration; identifier/provider is not verified in repo config and conflicts with latest issue text requiring verification of owner-provided DeepSeek V4.1 access. |
| Direct visual-analysis/VLM roles | Same coding model as configured through LiteLLM | Provider route per gateway config | Issue #18 says direct visual-analysis roles use the supplied DeepSeek V4.1 API; exact identifier, endpoint and multimodal capability require verification. |
| Image generation | University-hosted image model or inexpensive Pollinations model | University service or external low-cost service | Provider/model decision pending. Keep this separate from coding and VLM roles. |
| TRELLIS.2 | TRELLIS.2 | University server/API | University service is the confirmed target in #18 and merged PR #31. Main includes the adapter, pinned-upstream installer, `fast`/`normal` modes and cache/retry safety; successful live reconstruction was not verified. The current request paths, `X-API-Key` header and payload contract are documented above. Server hardware and deployment mechanism are not specified. |
| GroundingDINO | GroundingDINO | University server | Tentative plan, not confirmed. Issue #18 currently also names upstream Modal L4; reconcile before deployment. |
| DINOv2 | DINOv2 | University server | Tentative plan, not confirmed. Issue #18 currently also names upstream Modal L4; reconcile before deployment. |

For TRELLIS.2, the adapter records the currently used request contract above. For GroundingDINO, DINOv2 and image generation, the repository does not establish university service endpoints, authentication formats, request/response schemas, hardware or deployment mechanisms. The LiteReality-Agent upstream provides model/runtime interfaces; Room Twin must preserve those actual interfaces or explicitly adapt them in future implementation.

## Implementation status on `main`

- **Frontend:** implemented scanner/export. Its directory and file formats are described in [the RoomScanner guide](../../RoomScanner/RoomScanner/README.md).
- **Scan conversion:** implemented PoC in [`experiments/litereality-agent-poc/cli.py`](../../experiments/litereality-agent-poc/cli.py); checked against upstream frame loading/projection.
- **LiteReality-Agent:** upstream is pinned; the complete upstream stages are not vendored, installed, or run by Room Twin `main`.
- **Deep Agents (#28):** requirements agreed; implementation remains open/in progress.
- **LiteLLM (#29):** [draft PR #32](https://github.com/Jonas-Maihoefer/room-twin/pull/32) provides a local gateway and direct-VLM experiments, but the issue says the injected model factory and joint Deep Agents integration remain open. It is not the complete active backend on `main`.
- **TRELLIS.2:** the university service remains the backward-compatible default; the issue #45 branch adds explicit Modal and per-asset auto routing, durable call recovery, cache provenance and usage estimates. [PR #31](https://github.com/Jonas-Maihoefer/room-twin/pull/31) established the university adapter. No integrated live Modal smoke is claimed unless its result is recorded in the issue #45 PR.
- **GroundingDINO/DINOv2:** hosted Modal is part of the upstream baseline; the requested university target remains tentative and is not wired into the main branch.
- **Frontend/backend connection and final output delivery:** unspecified and not implemented.

For setup that works today, see [development quick start](../how-to-dev.md). For historical Python/OpenUSD behavior and earlier architecture diagrams, see [legacy documentation](../legacy/architecture-history.md).
