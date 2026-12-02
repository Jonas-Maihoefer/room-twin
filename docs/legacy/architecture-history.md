# Architecture history — historical reference

> **Historical:** this file records previous approaches. It is not the active system architecture. The current backend direction is LiteReality-Agent; see the [active architecture](../architecture/architecture.md).

## Evolution

1. **Native scan plus deterministic Python/OpenUSD replacement.** The first integrated Room Twin workflow exported a RoomPlan scene and used a local Python catalog to replace recognized furniture. It was independently runnable and had structural/geometry tests, but it operated as a bounded asset-substitution processor rather than the reconstruction direction selected in issue #18.
2. **Standalone LiteReality experiment.** The original non-agent LiteReality codebase was considered separately from LiteReality-Agent (issue #19). It was not selected as the Room Twin backend direction. The main branch does not contain a maintained standalone LiteReality pipeline integration; see [historical note](standalone-litereality.md).
3. **LiteReality-Agent PoC.** Issue #18 selected LiteReality-Agent as the sole backend processing direction. The issue #18 PoC branch was merged into `main` by PR #34. The merged main branch contains scan-input conversion and compatibility notes, not a fully integrated end-to-end pipeline.
4. **Room Twin adaptations in progress.** PR #31 merged the university TRELLIS.2 adapter, pinned-upstream installer and cache/retry changes. Issues #28 and #29 define Deep Agents and LiteLLM adaptations, which remain unfinished. GroundingDINO/DINOv2 hosting and model-provider details remain subject to the discrepancies documented in the [active architecture](../architecture/architecture.md).

## Earlier system diagram

This diagram preserves the former local workflow and is not supported as the active reconstruction architecture:

```mermaid
flowchart LR
    APP["Swift/SwiftUI scanner<br/>RoomPlan + ARKit"] --> SCAN["room.usdz + room.json<br/>+ metadata.json"]
    SCAN --> CLI["Local Python CLI<br/>OpenUSD / usd-core"]
    CATALOG["Backend-owned catalog<br/>catalog.json + .usdc models"] --> CLI
    CLI --> ENHANCED["Standalone enhanced USDZ<br/>+ replacement report"]
    ENHANCED --> VIEWER["Compatible USDZ viewer"]
```

The earlier API proposal added planned arrows from Swift to a FastAPI transport and from the processor back to Swift. Those links were not implemented; the existing `/scans` endpoint is only a JSON validation stub. Current integration is still unresolved, but the selected backend is now LiteReality-Agent.

This was the earlier proposed transport flow; dashed links were planned only:

```mermaid
flowchart LR
    IOS["Swift app"] -. "planned scan upload" .-> API["FastAPI JSON validation stub"]
    API -. "planned local processing orchestration" .-> CLI["Python/OpenUSD processor"]
    CLI -. "planned result download" .-> IOS
```

## Previous LiteReality-Agent upstream architecture

At pinned upstream commit [`28ffe1fd`](https://github.com/LiteReality/LiteReality-Agent/tree/28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1), LiteReality-Agent's agent provider layer included **Claude Code** and **Codex** harnesses. The harness owned the agent loop, tools, hooks and normalized event stream, while model inference was a separate concern. The upstream architecture documents capability differences: Claude Code could host tools in process and support hooks/allowlists/cost reporting; Codex used an out-of-process MCP bridge and had different shell/step/cost limitations. These are descriptions of that upstream revision, not Room Twin's chosen operational setup.

Room Twin issue #28 specifies replacing both original harnesses with LangChain Deep Agents. Issue #29 specifies LiteLLM between the harness and external model providers. This isolates agent orchestration from inference and allows configurable model/provider changes. These adaptations are planned work and must not be read as already running on `main`.

## Previous deployment concepts

The upstream LiteReality-Agent reference used hosted Modal runtimes for TRELLIS and DINO workloads, with a local Linux/NVIDIA GPU alternative documented upstream. Room Twin issue #18 moves TRELLIS.2 to the university API. Its latest issue text still names Modal L4 for GroundingDINO/DINOv2, while the requested architecture in this task treats university hosting as a tentative plan for those services. The target must be reconciled before deployment; neither a service endpoint nor hardware contract is documented here.

The active target and current status are maintained once in [LiteReality-Agent architecture](../architecture/litereality-agent.md).
