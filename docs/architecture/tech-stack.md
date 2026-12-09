# Technology and implementation status

| Area | Target technology or format | Status on `main` |
| --- | --- | --- |
| iOS application | Native Swift/SwiftUI, RoomPlan, ARKit, Core Image; Quick Look and ShareLink | Scan, export, local preview and sharing implemented; details in [RoomScanner documentation](../../RoomScanner/RoomScanner/README.md) |
| Scan package | `room.usdz`, `room.json`, `metadata.json`, `frames.json`, `mesh.obj`, `frames/` | Exported by the app; ARKit depth/frame/mesh fields are conditional on supported hardware and available session data |
| Scan preparation and inference adapter | Convert Room Twin frames to upstream inputs; adapt pinned TRELLIS.2 path to the university API | Converter, adapter, installer and standalone smoke tool implemented; successful live GLB not verified |
| Backend pipeline | Pinned upstream LiteReality-Agent | Sole supported backend direction; integration remains in progress |
| Agent orchestration | LangChain Deep Agents | Agreed replacement for upstream Codex/Claude Code harnesses; not operational on `main` |
| Model routing | LiteLLM Gateway with independent provider/model config | Agreed architecture; model factory and Deep Agents integration remain incomplete |
| Coding model | Requested initial PoC: `deepseek-v4.1-flash-1017` through OpenRouter/LiteLLM | Provider identifier not verified in repo config; latest #18/#28/#29 call for owner-provided DeepSeek V4.1 API and actual endpoint/model verification. Discrepancy documented in [active architecture](architecture.md). |
| 3D generation | TRELLIS.2, university server/API | Adapter and pinned-upstream integration are on `main` via merged #31; live result remains unverified |
| Detection/features | GroundingDINO and DINOv2 | Upstream supports Modal runtime; university deployment is tentative and issue #18 currently also names Modal L4 |
| Image generation | University-hosted model or Pollinations | Decision pending |
| Legacy backend | Python 3.12, FastAPI scaffold, OpenUSD through `usd-core==26.11`, catalog, replacement CLI | Existing, tested implementation retained as historical code; not the supported backend architecture |

The requested model/deployment table is an initial PoC target, not a permanent constraint. Gateway/provider config should permit independent changes without embedding provider logic in agent code. See [LiteReality-Agent architecture](litereality-agent.md) for role boundaries and unresolved choices.

## Available setup

The currently available Room Twin-to-LiteReality pieces are native scan/export, scan-input conversion, and the university TRELLIS.2 adapter with a pinned-upstream installer and standalone image-to-GLB smoke tool. These do not provide the full Room Twin scan-to-result pipeline. The converter needs Python with `numpy` and `opencv-python-headless`; adapter setup is documented in the [PoC guide](../../experiments/litereality-agent-poc/README.md). Deep Agents and the integrated LiteLLM model factory remain incomplete. The retained Python/OpenUSD backend has separate legacy dependencies and instructions; see [legacy documentation](../legacy/python-openusd-pipeline.md).

See [development quick start](../how-to-dev.md) for commands, [open architectural decisions](architecture.md#open-architectural-decisions), and [system/deployment diagrams](system-flow.md).
