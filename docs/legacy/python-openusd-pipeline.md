# Python/OpenUSD furniture replacement — legacy

> **Legacy implementation:** retained in the repository as a historical/reference processor. It is not the active backend architecture. New reconstruction work targets LiteReality-Agent. See [architecture history](architecture-history.md).

## Historical design

The native RoomPlan scanner exported `room.usdz`, `room.json` and metadata. A local Python CLI read those files, matched RoomPlan furniture identifiers to USD scene prims, selected a backend-owned `.usdc` catalog asset by category/attributes, and replaced supported furniture. OpenUSD packaged the result as a standalone enhanced USDZ with a JSON report. Unsupported furniture and room architecture were preserved.

This was a bounded deterministic replacement workflow, not a full room-reconstruction/authoring pipeline. For the checked-in eight-object scan and its then-current default catalog, six objects (three chairs, two tables and one shelf) had replacements; one cabinet and one bed remained placeholders. Tests checked transforms, bounds, UUID identity, package dependencies and scene preservation. They did not establish rendered/perceptual quality or Apple Quick Look compatibility.

The Python API scaffold exposes `GET /health` and a JSON-only `POST /scans` validation stub. The stub does not transfer scan files, persist scans, start the replacement CLI or deliver results. The iOS app and processor were separate tools with a manual local-file boundary.

## Historical local run instructions

The following commands operate the retained legacy processor. They are preserved for reference and do not represent the active backend workflow.

```powershell
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m app.usd.cli replace `
  --usdz testdata/room.usdz `
  --json testdata/room.json `
  --metadata testdata/metadata.json `
  --output output/testscan-enhanced.usdz
.\.venv\Scripts\python.exe -m pytest
```

The metadata argument was optional. Dependencies pinned `usd-core==26.11`; the catalog defaulted to `backend/assets/catalog.json`. The CLI wrote a sibling `.report.json`, protected existing output pairs unless `--force` was used, and validated the package before exit. Historical full instructions remain in [Windows setup](../development/windows.md); asset rules are in [`backend/docs/adding-assets.md`](../../backend/docs/adding-assets.md), and implementation details remain in [`backend/app/usd/README.md`](../../backend/app/usd/README.md).

The retained code, tests, catalog and fixture have not been removed as part of the backend direction change. Their continued presence does not indicate active development support.
