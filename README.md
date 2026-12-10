# Room Twin

Room Twin captures semantic room scans on iOS and is pursuing **LiteReality-Agent as its sole backend reconstruction pipeline**. The Swift app and backend are not connected: there is no agreed transfer, job, or result-delivery contract yet.

## Current status

- **Implemented on `main`:** a native Swift/SwiftUI RoomPlan scanner with conditional ARKit frame/depth/confidence and classified mesh export; local USDZ preview and ZIP sharing.
- **Implemented PoC utilities:** scan conversion, the university TRELLIS.2 adapter, and the Modal L4 adapter with per-asset university-first auto routing. PR #46 is under independent review; its integrated single-object live verification is separate from the complete room-pipeline acceptance in issue #30. This is not yet a complete Room Twin end-to-end run.
- **Target backend:** upstream LiteReality-Agent, adapted to a LangChain Deep Agents harness and LiteLLM model gateway. The full pipeline run, Deep Agents harness and integrated model gateway are not yet operational on `main`.
- **Legacy code:** the Python/OpenUSD furniture replacement backend remains in the repository for historical/reference purposes. The standalone, non-agent LiteReality approach is not a supported development direction.

## Start here

- [Active architecture and open decisions](docs/architecture/architecture.md)
- [LiteReality-Agent stages, model configuration and status](docs/architecture/litereality-agent.md)
- [System and deployment diagrams](docs/architecture/system-flow.md)
- [Contributor setup for functionality currently available](docs/how-to-dev.md)
- [Documentation index](docs/README.md)
- [Legacy architecture and implementation notes](docs/legacy/architecture-history.md)

Development targets `main` through individual feature branches and pull requests.

## Issues

- [#18 — LiteReality-Agent end-to-end PoC](https://github.com/Jonas-Maihoefer/room-twin/issues/18)
- [#28 — Deep Agents harness](https://github.com/Jonas-Maihoefer/room-twin/issues/28)
- [#29 — LiteLLM Gateway](https://github.com/Jonas-Maihoefer/room-twin/issues/29)
- [#30 — End-to-end verification and cost reporting](https://github.com/Jonas-Maihoefer/room-twin/issues/30)

See the architecture pages for status distinctions and decisions that remain open. Room scans and camera frames can contain sensitive spatial data; only use scans approved for repository use.
