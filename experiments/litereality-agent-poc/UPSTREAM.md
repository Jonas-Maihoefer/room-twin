# Upstream-Pin: LiteReality-Agent

- Repository: https://github.com/LiteReality/LiteReality-Agent
- Gepinnter Commit: 28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1
- Commit-Datum: 2026-10-03T11:50:55+01:00
- Lizenz: Apache License, Version 2.0
- Geprüft am: 2026-11-23

Der Commit ist fest eingetragen, damit der Versuch später mit exakt diesem Code wiederholbar ist.

## University TRELLIS integration

The upstream package is not vendored into this repository. `install_upstream.py` applies the PoC integration only to a checkout at the pinned commit: it adds `RemoteTrellisService`, changes the model registry, disables the local reconstruction fallback, patches reconstruction completion to validate all routed branches using the upstream scene-init helpers, and records the configured mode in the reconstruction cache identity. The standalone `generate-3d` command already uses the model registry and therefore resolves to the same remote service.

The university API is the exclusive TRELLIS.2 provider. Ordinary chair reconstruction remains supported. Automatic chair-quality repair is intentionally gated off for the initial PoC: public `litereality run` and `litereality stage` CLIs default `chair_qc` to false, `--no-chair-qc` remains accepted, explicit `--chair-qc` reaches the patched scene-init CLI and fails with a clear unsupported message, and `--full` no longer invokes repair. Direct `repair_scan` calls also stop with a clear unsupported message. The installer upgrades CLI defaults on older adapter installations before reporting them as current. The upstream repair code remains intact for future re-enablement. A pending repair sidecar from an earlier version is preserved and requires deliberate manual recovery before ordinary reconstruction can continue. Findings M (repeated interruption could overwrite repair references/backups) and N (resume could mismatch configured mode) are deferred limitations of this disabled functionality and are tracked in [issue #35](https://github.com/Jonas-Maihoefer/room-twin/issues/35). This follow-up is not required for the first end-to-end pipeline run.

This keeps the experiment reproducible without a second upstream snapshot or dependency lockfile. The installer refuses a different upstream commit or unexpected source layout.

## Layout repair and checkpoint policy

The installer restores the pinned layout solver's original `0.60 m` horizontal, `0.08 m` vertical,
`15%` furniture and `35%` other-category dimension bounds. A Room-Twin `5 mm` patch from older
installations is migrated back to the pinned horizontal limit, and an unmarked/ambiguous patch fails
explicitly. The installer remains idempotent and upgrades the layout checkpoint identity to
`room-twin-layout-v3`.

The original RoomPlan source baseline is immutable. A successful upstream repair becomes a separately
fingerprinted accepted layout only after upstream geometric validation and Room-Twin architectural
checks pass. Strict reconstruction fidelity is then measured against that accepted layout; cumulative
source deviations are still checked and reported against the original baseline. The v3 migration
archives stale room assemblies and policy attestations while preserving prior migration archives,
source/pre-layout baselines, and reusable standalone assets. See the [spatial-fidelity guide](spatial_fidelity/README.md)
for the resume command and office-room handover behavior.
