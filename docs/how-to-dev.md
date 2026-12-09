# Contributor quick start

New work targets the latest `main` through an individual feature branch and pull request. The active backend direction is LiteReality-Agent, but `main` does not yet run the full backend pipeline. This guide only covers the scanner and input-preparation utility currently available.

## iOS scanner

The app requires macOS with Xcode and a supported iPhone/iPad. Real RoomPlan scans require supported Apple hardware; ARKit depth and classified mesh exports depend on device/session support.

1. Open `RoomScanner/RoomScanner.xcodeproj` in Xcode.
2. Select the app target, configure signing and a compatible device, then build and run.
3. Grant camera access, scan a room, stop capture, then preview `room.usdz` or share the scan ZIP.

The output directory and contents are described in [RoomScanner's export reference](../RoomScanner/RoomScanner/README.md).

## Prepare LiteReality-Agent inputs

This utility converts the approved fixture or a compatible Room Twin scan directory to the pinned upstream frame layout. It requires Python 3.12, NumPy and OpenCV; these are experiment-only dependencies and are not installed into the OpenUSD backend environment.

From the repository root in PowerShell:

```powershell
py -3.12 -m venv .venv-lr-poc
.\.venv-lr-poc\Scripts\python.exe -m pip install numpy opencv-python-headless
.\.venv-lr-poc\Scripts\python.exe experiments/litereality-agent-poc/cli.py `
  --scan backend/testdata `
  --output ..\room-twin-lr-input
```

On macOS/Linux, create a Python 3.12 venv and use its `python` executable with the same `pip install` and CLI arguments. Choose an output directory outside the repository. The converter reads `frames.json`, `room.usdz` and referenced RGB/depth/confidence files; it writes one JSON/JPEG/depth-PNG/confidence-PNG set per frame plus `room.usdz`.

The converter command stops at input conversion. The full LiteReality-Agent run, Deep Agents harness, integrated LiteLLM model factory, university GroundingDINO/DINOv2 services, frontend transfer and result delivery are not currently operable from Room Twin `main`. Follow [architecture status and open decisions](architecture/architecture.md) for what remains.

## University TRELLIS.2 adapter

The PoC also includes an adapter and installer for the university TRELLIS.2 API, plus a single-image smoke command. Follow the [adapter guide](../experiments/litereality-agent-poc/README.md) for the pinned upstream checkout, local `.env` setup, dependency installation, smoke command and offline behavioral checks. The upstream patching and tests are implemented, but the latest live smoke did not verify a successful GLB. This adapter does not provide the full Room Twin scan-to-result run, and the API's actual charges are not known.

## Legacy backend

The Python/OpenUSD furniture-replacement CLI remains in the repository as a historical implementation. Its old setup and run instructions are preserved under [legacy documentation](legacy/python-openusd-pipeline.md); they are not the current backend path.

## Branch workflow and data handling

Branch from the latest `main`, keep one feature per branch, and open a PR targeting `main`. Use the merged PoC only as historical context. Only use scans approved for repository use; room layouts and camera frames can be sensitive.
