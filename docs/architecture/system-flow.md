# System and deployment flow

[Active architecture](architecture.md) · [LiteReality-Agent stages](litereality-agent.md)

## Overall system

```mermaid
flowchart LR
    APP["Native Swift iOS app<br/>RoomPlan + ARKit"] --> FILES["Scan directory / shared ZIP<br/>RoomPlan, RGB-D frames, classified mesh"]
    FILES -. "transfer method and protocol unresolved" .-> BOUNDARY["Unspecified integration boundary"]
    BOUNDARY -. "integration not implemented" .-> BACKEND["LiteReality-Agent backend"]
    BACKEND --> OUTPUT["Upstream reconstructed-room outputs"]
    OUTPUT -. "result contract and delivery unresolved" .-> APP
    BACKEND --> SERVICES["Model and inference services<br/>see deployment view"]
```

Dashed arrows mark unresolved work, not operational network links. The iOS app currently exports and shares local files. The FastAPI `/scans` stub accepts a JSON envelope only; it does not accept or transfer these files.

## LiteReality-Agent processing

```mermaid
flowchart LR
    SCAN["Room Twin scan"] --> CONV["Input conversion PoC"]
    CONV --> ING["ingest"] --> REC["reconstruct"] --> SEED["seed room"] --> AUTHOR["agentic author"] --> PUBLISH["publish / compile"] --> ARTIFACTS["GLB, Blender and viewer outputs upstream"]
    REC --> GD["GroundingDINO detections"]
    REC --> DINO["DINOv2 visual features"]
    REC --> TRELLIS["TRELLIS.2 or procedural assets"]
    GD --> REC
    DINO --> REC
    TRELLIS --> SEED
```

The upstream stage order is `ingest → reconstruct → seed → author → publish`. The Room Twin converter produces upstream-compatible per-frame files. The TRELLIS.2 adapter and installer are implemented on `main`, but the complete pipeline is not an end-to-end Room Twin workflow and the latest live smoke did not verify a successful GLB. Stage details and statuses are in [LiteReality-Agent architecture](litereality-agent.md).

## Agent and model infrastructure

```mermaid
flowchart LR
    PIPE["LiteReality-Agent pipeline"] --> HARNESS["Deep Agents<br/>target agent loop and tools"]
    HARNESS -->|"LangChain model interface"| GATEWAY["LiteLLM Gateway"]
    GATEWAY -. "requested route: OpenRouter; issue discrepancy pending" .-> PROVIDER["Model provider"]
    PROVIDER --> MODEL["Initial coding model identifier<br/>not verified against current issue decision"]
    HARNESS --> TOOLS["Capability tools<br/>files, rendering, critic, collision"]
    TOOLS --> WORKSPACE["Scoped run workspace"]
```

Deep Agents and LiteLLM are not fully integrated on `main`. The gateway owns provider routing/credentials; the harness owns orchestration/tools. See [#28](https://github.com/Jonas-Maihoefer/room-twin/issues/28) and [#29](https://github.com/Jonas-Maihoefer/room-twin/issues/29).

## Deployment view

```mermaid
flowchart TB
    subgraph ORCH["Backend orchestration target"]
        RUNNER["LiteReality-Agent runner"] --> DEEP["Deep Agents harness"]
        DEEP --> LLM["LiteLLM Gateway"]
    end
    LLM -. "requested OpenRouter route; model/provider mismatch unresolved" .-> OPENROUTER["OpenRouter / coding model"]
    RUNNER -. "via pinned-upstream installer" .-> TRELLIS_ADAPTER["Implemented TRELLIS.2 adapter"]
    TRELLIS_ADAPTER -->|"request path implemented; successful live result unverified"| UNI_T["University TRELLIS.2 service<br/>base: trellis.aurilabs.de"]
    RUNNER -. "tentative university hosting; upstream issue also names Modal L4" .-> UNI_G["GroundingDINO service"]
    RUNNER -. "tentative university hosting; upstream issue also names Modal L4" .-> UNI_D["DINOv2 service"]
    RUNNER -. "provider and model pending" .-> IMG["University image model or Pollinations"]
    DEEP --> WS["Isolated per-run workspace<br/>target security boundary"]
```

Dashed links represent planned or unresolved service connections. The TRELLIS.2 adapter targets the confirmed university service base `https://trellis.aurilabs.de`; PR #31's adapter tests and patching were verified, but a successful live GLB was not. GroundingDINO and DINOv2 university deployment is tentative. The LiteReality-Agent upstream provides Modal runtimes for DINO and TRELLIS, but issue #18 currently names Modal L4 for GroundingDINO/DINOv2. Reconcile this with the requested university-hosting plan before implementation. No TRELLIS request paths/auth contract, DINO service endpoints, hardware or deployment mechanism are specified here.
