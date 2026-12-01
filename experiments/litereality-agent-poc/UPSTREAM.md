# Upstream-Pin: LiteReality-Agent

- Repository: https://github.com/LiteReality/LiteReality-Agent
- Gepinnter Commit: 28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1
- Commit-Datum: 2026-10-03T11:50:55+01:00
- Lizenz: Apache License, Version 2.0
- Geprüft am: 2026-11-23

Der Commit ist fest eingetragen, damit der Versuch später mit exakt diesem Code wiederholbar ist.

## University TRELLIS integration

The upstream package is not vendored into this repository. `install_upstream.py` applies the PoC integration only to a checkout at the pinned commit: it adds `RemoteTrellisService`, changes the model registry, disables the ordinary reconstruction launcher's local fallback, routes chair repair through the registry, passes through `decimation` for explicit-option validation, and refreshes staged references so changed image bytes reach cache validation. The standalone `generate-3d` command already uses the model registry and therefore resolves to the same remote service.

This keeps the experiment reproducible without a second upstream snapshot or dependency lockfile. The installer refuses a different upstream commit or unexpected source layout.
