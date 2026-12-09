# Standalone LiteReality — historical reference

> **Historical:** the standalone, non-agent LiteReality pipeline is not the selected or supported Room Twin backend direction. Room Twin uses LiteReality-Agent as the sole target. See [architecture history](architecture-history.md).

## Historical position

Issue [#18](https://github.com/Jonas-Maihoefer/room-twin/issues/18) distinguishes the original non-agent LiteReality experiment (issue [#19](https://github.com/Jonas-Maihoefer/room-twin/issues/19)) from LiteReality-Agent and records that the standalone experiment is not the chosen direction for further reconstruction development.

The upstream standalone project is the earlier RGB-D scene-reconstruction codebase, separate from the LiteReality-Agent repository. Its repository, papers and historical instructions are available at [LiteReality](https://github.com/LiteReality/LiteReality). Those upstream materials are not a Room Twin service contract and are not an active dependency.

## Room Twin artifacts and limits

The inspected `main` branch contains no maintained standalone LiteReality runner, service adapter or deployment integration. The retained LiteReality-Agent PoC converter prepares a Room Twin scan for the **agent** repository's input layout; it does not run the standalone LiteReality pipeline. No standalone inference endpoint, transfer method, job lifecycle or output delivery was agreed for Room Twin.

The prior discussion is preserved here to distinguish the two upstream projects and explain the selection. Do not treat standalone LiteReality as a supported alternative backend or use this historical note to infer implementation details absent from the repository.
