# Active architecture

Room Twin captures a semantic and visual scan on an iOS device. The target backend is the upstream **LiteReality-Agent** pipeline with Room Twin's agreed harness and model-gateway adaptations. The connection between the iOS app and that backend is unresolved; the diagram marks it as an open boundary.

## Components and status

| Component | Responsibility | Status on `main` |
| --- | --- | --- |
| Native Swift frontend | RoomPlan semantic room capture; ARKit RGB/depth/confidence frames and classified mesh where device/session support allows; local export, preview and sharing | Implemented |
| Scan preparation and inference adapter | Convert Room Twin frames to LiteReality-Agent inputs; adapt the pinned upstream TRELLIS.2 path to the university API | Converter, adapter, installer and standalone smoke utility implemented; a successful live GLB has not been verified |
| LiteReality-Agent | Ingest, reconstruct, create a seed room, agentic authoring and publish | Upstream is pinned and input compatibility was checked; full pipeline is not integrated or run by Room Twin on `main` |
| Agent harness | LangChain Deep Agents replaces upstream Codex/Claude Code execution for Room Twin | Agreed in [#28](https://github.com/Jonas-Maihoefer/room-twin/issues/28); implementation/integration remains work in progress |
| Model gateway | LiteLLM separates agent/model clients from provider-specific APIs and credentials | Agreed in [#29](https://github.com/Jonas-Maihoefer/room-twin/issues/29); gateway and joint harness integration are not complete on `main` |
| Inference | TRELLIS.2, GroundingDINO, DINOv2 and reference-image generation | TRELLIS.2 university adapter is implemented; GroundingDINO/DINOv2 hosting and image generation remain unresolved |

The former Python/OpenUSD asset-replacement implementation remains in the repository as legacy code. It is not the active backend direction. See [architecture history](../legacy/architecture-history.md) and [legacy pipeline notes](../legacy/python-openusd-pipeline.md).

## Overall system boundary

```mermaid
flowchart LR
    IOS["Swift iOS app<br/>RoomPlan + ARKit"] --> SCAN["Local scan export<br/>RoomPlan + RGB-D + mesh"]
    SCAN -. "transfer contract unresolved" .-> PREP["LiteReality-Agent input preparation"]
    PREP --> AGENT["LiteReality-Agent pipeline"]
    AGENT --> RESULT["Reconstructed room output<br/>format and delivery to iOS unresolved"]
    RESULT -. "result delivery unresolved" .-> IOS
    AGENT --> MODELS["External / hosted inference services<br/>see deployment diagram"]
```

The dashed links are not implemented or specified. The existing FastAPI `/scans` endpoint is only a JSON validation stub (`accepted-stub`); it accepts no scan files, stores no scan, starts no job and returns no reconstruction.

## Development workflow

All new work starts from the latest `main`, uses an individual feature branch and a pull request targeting `main`. The merged issue #18 PoC branch is historical; it is not the base for future development.

## Related work

- [#18 — end-to-end LiteReality-Agent PoC and architecture decision](https://github.com/Jonas-Maihoefer/room-twin/issues/18)
- [#27 — GroundingDINO/DINOv2 inference work](https://github.com/Jonas-Maihoefer/room-twin/issues/27)
- [#28 — Deep Agents harness](https://github.com/Jonas-Maihoefer/room-twin/issues/28)
- [#29 — LiteLLM model gateway](https://github.com/Jonas-Maihoefer/room-twin/issues/29)
- [#30 — end-to-end verification and cost reporting](https://github.com/Jonas-Maihoefer/room-twin/issues/30)

## Open architectural decisions

These are intentionally unresolved:

1. **Frontend/backend integration:** communication protocol and API contract.
2. **Scan transfer:** whether and how the exported directory or ZIP is transferred and stored.
3. **Job lifecycle:** job creation, progress/state reporting, cancellation, failure reporting and result retrieval.
4. **Image generation:** final model and hosting provider. University hosting and a low-cost Pollinations service are candidates, not a decision.
5. **GroundingDINO and DINOv2 hosting:** university hosting is a plan to evaluate, not a confirmed deployment. Issue #18 currently also names the upstream Modal L4 service; reconcile the deployment record before implementation.
6. **Production model selection:** evaluate the PoC for quality, capability and cost before selecting production models.
7. **Coding model/provider discrepancy:** the requested initial configuration names `deepseek-v4.1-flash-1017` through OpenRouter/LiteLLM. The latest text in [#18](https://github.com/Jonas-Maihoefer/room-twin/issues/18), [#28](https://github.com/Jonas-Maihoefer/room-twin/issues/28) and [#29](https://github.com/Jonas-Maihoefer/room-twin/issues/29) instead says owner-provided DeepSeek V4.1 API access and requires verifying its actual model identifier and endpoint. No checked-in `main` configuration verifies `deepseek-v4.1-flash-1017`; the model/provider plan needs reconciliation. No identifier or provider is silently substituted here.
