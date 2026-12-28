"""Offline inspection for a private Office Room seed on the pinned adapter."""
import hashlib
import json
import sys
from pathlib import Path

STATE_A = "6a833e88038c9bb36f066264dab156f562d52bd347cf1542c3376a2e8a3288dd"
STATE_B = "58b3aea22386a8872f8764e2da0c420030b65d37d83bf86db583c4d33f99cac2"
PIN = "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"


def check_inventory(scene, inventory):
    """Compare every staged file with a trusted inventory stored outside the run."""
    run = scene.parents[1]
    if Path(inventory["destination"]) != scene or inventory["changed_sources"]:
        raise ValueError("Inventory source or destination mismatch")
    expected = {Path(row["destination"]): row for row in inventory["files"]
                if "destination" in row}
    actual = set()
    for path in run.rglob("*"):
        if path.is_junction() or path.is_symlink():
            raise ValueError(f"Shared path: {path}")
        if path.is_file():
            actual.add(path)
    if not expected or actual != expected.keys():
        raise ValueError("Staged file set changed")
    for path, row in expected.items():
        stat = path.stat()
        if stat.st_nlink != 1 or stat.st_ino != row["copy_id"]:
            raise ValueError(f"Changed file identity: {path}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if digest != row["copy_sha256"] or (
            path != scene / "scene.json" and digest != row["sha256"]
        ):
            raise ValueError(f"Changed file content: {path}")


def check_package(scene):
    # Reject links before reading manifests. Only inspect the dedicated restart.
    for path in (scene, *scene.rglob("*")):
        if path.is_symlink() or path.is_junction() or (
            path.is_file() and path.stat().st_nlink != 1
        ):
            raise ValueError(f"Shared path: {path}")
    if {p.name for p in scene.iterdir()} != {
        ".litereality", "capture", "scene_init", "scene.json"
    }:
        raise ValueError("Unexpected scene contents")
    state = scene / ".litereality"
    if {p.name for p in state.iterdir()} != {
        "spatial_baseline.json", "spatial_baseline.usdz-v2.json",
        "reconciled_layout.json", "spatial_fidelity", "model-selection.json"
    }:
        raise ValueError("Unexpected checkpoint contents")
    if {p.name for p in (state / "spatial_fidelity").iterdir()} != {
        "ingest.json", "reconstruct.json", "seed.json"
    }:
        raise ValueError("Unexpected stage evidence")
    package = json.loads((scene / "scene.json").read_text(encoding="utf-8"))
    for name in ("output", "final"):
        if Path(package["roots"][name]).resolve() != scene.parent.resolve():
            raise ValueError(f"External {name} root")
    for key, value in package["paths"].items():
        if Path(value).is_absolute() or not (scene / value).resolve().is_relative_to(scene):
            raise ValueError(f"External scene path: {key}")
    if (Path(package["roots"]["scans"]) != scene / "capture"
            or Path(package["capture"]["source"]) != scene / "capture/office_room"):
        raise ValueError("External capture source")
    preview = scene / "scene_init/scene_stage/room_init/room_preview"
    assets = json.loads((preview / "manifest.json").read_text())["assets"]
    if len(assets) != 6 or {a["object"] for a in assets} != {
        "Table0", "Table1", "ChairCluster0", "ChairCluster1",
        "Wall1_Door_0", "Wall5_Window_0"
    }:
        raise ValueError("Unexpected Office Room assets")
    for asset in assets:
        path = (preview / asset["glb"]).resolve(strict=True)
        if not path.is_relative_to(preview.resolve()) or not path.is_file():
            raise ValueError(f"Invalid asset: {path}")


def accepted(report):
    return (
        report.get("passed") is True
        and report.get("baseline_fingerprint") == STATE_A
        and report.get("reconciled_layout_fingerprint") == STATE_B
        and report.get("upstream_revision") == PIN
    )


def inspect(scene):
    check_package(scene)
    inventory = scene.parents[2] / "restart-inventory.json"
    check_inventory(scene, json.loads(inventory.read_text(encoding="utf-8")))
    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.runner import PipelineRunner
    from spatial_fidelity.pipeline import checkpoint_current, validate_checkpoint

    context = RunContext.resolve(scene, output_root=scene.parent)
    if context.capture_dir != (scene / "capture/office_room").resolve():
        raise ValueError("External capture")
    runner = PipelineRunner()
    if runner._read_state(context)["stages"]:
        raise ValueError("Unexpected prior stages")
    selected = runner._selection("author", "publish")
    result = {
        "selection": [s.name for s in selected],
        "requires": list(selected[0].prerequisites),
        "complete": {n: runner.by_name[n].is_complete(context)
                     for n in ("seed", "reconstruct", "ingest", "author", "publish")},
    }
    report = validate_checkpoint(context, "seed", write_report=False)
    result["seed_current"] = accepted(report) and checkpoint_current(context, "seed")
    result["seed_prerequisite_met"] = bool(
        result["seed_current"] and result["complete"]["seed"]
        and result["requires"] == ["seed"]
    )
    print(json.dumps(result, indent=2))
    return (
        result["seed_current"] and result["selection"] == ["author", "publish"]
        and result["requires"] == ["seed"]
        and result["complete"] == dict(seed=True, reconstruct=True, ingest=True,
                                       author=False, publish=False)
    )


if __name__ == "__main__":
    sys.exit(0 if inspect(Path(sys.argv[1]).absolute()) else 1)
