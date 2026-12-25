# Room Twin

Room Twin captures semantic room scans on iOS and is pursuing **LiteReality-Agent as its sole backend reconstruction pipeline**. The Swift app and backend are not connected: there is no agreed transfer, job, or result-delivery contract yet.

## Current status

- **Implemented on `main`:** a native Swift/SwiftUI RoomPlan scanner with conditional ARKit frame/depth/confidence and classified mesh export; local USDZ preview and ZIP sharing.
- The [supervised pipeline](experiments/litereality-agent-poc/README.md) integrates Deep Agents, LiteLLM, CPU DINO, university and Modal TRELLIS.2, spatial validation and native Blender previews. Office Room reached an accepted seed with six assets. Materials authoring, final acceptance and publication remain open under #30.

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
