import hashlib
import json

import pytest

from docs.restart_preflight.check import PIN, STATE_A, STATE_B, accepted, check_inventory, check_package


@pytest.mark.parametrize("key", [
    "passed", "baseline_fingerprint", "reconciled_layout_fingerprint", "upstream_revision"
])
def test_identity_fail_closed(key):
    report = dict(passed=True, baseline_fingerprint=STATE_A,
                  reconciled_layout_fingerprint=STATE_B, upstream_revision=PIN)
    assert accepted(report)
    report[key] = None
    assert not accepted(report)


def test_private_boundary(tmp_path):
    scene = tmp_path / "office_room"
    state = scene / ".litereality"
    reports = state / "spatial_fidelity"
    reports.mkdir(parents=True)
    for name in ("ingest", "reconstruct", "seed"):
        (reports / f"{name}.json").touch()
    for name in ("spatial_baseline", "spatial_baseline.usdz-v2",
                 "reconciled_layout", "model-selection"):
        (state / f"{name}.json").touch()
    (scene / "capture").mkdir()
    preview = scene / "scene_init/scene_stage/room_init/room_preview"
    preview.mkdir(parents=True)
    assets = []
    for name in ("Table0", "Table1", "ChairCluster0", "ChairCluster1",
                 "Wall1_Door_0", "Wall5_Window_0"):
        assets.append(dict(object=name, glb=name + ".glb"))
        (preview / assets[-1]["glb"]).touch()
    (preview / "manifest.json").write_text(json.dumps(dict(assets=assets)))
    manifest = scene / "scene.json"
    roots = dict(output=str(tmp_path), final=str(tmp_path), scans=str(scene / "capture"))
    package = dict(roots=roots, paths={"capture": "capture/office_room"},
                   capture={"source": str(scene / "capture/office_room")})
    manifest.write_text(json.dumps(package))
    check_package(scene)
    with pytest.raises(ValueError, match="External"):
        manifest.write_text(json.dumps(dict(roots=dict(roots, final=str(scene)))))
        check_package(scene)
    manifest.write_text(json.dumps(package))
    (state / "pipeline.json").touch()
    with pytest.raises(ValueError, match="checkpoint"):
        check_package(scene)
    (state / "pipeline.json").unlink()
    (scene / "realism_authoring").mkdir()
    with pytest.raises(ValueError, match="scene contents"):
        check_package(scene)
    (scene / "realism_authoring").rmdir()
    (tmp_path / "shared").hardlink_to(preview / "Table0.glb")
    with pytest.raises(ValueError, match="Shared"):
        check_package(scene)


def test_inventory_drift(tmp_path):
    scene = tmp_path / "run/output/office_room"
    scene.mkdir(parents=True)
    file = scene / "seed"
    file.write_bytes(b"seed")
    digest = hashlib.sha256(b"seed").hexdigest()
    row = dict(destination=str(file), copy_id=file.stat().st_ino,
               copy_sha256=digest, sha256=digest)
    inventory = dict(destination=str(scene), changed_sources=[], files=[row])
    check_inventory(scene, inventory)
    file.write_bytes(b"edit")
    with pytest.raises(ValueError, match="content"):
        check_inventory(scene, inventory)
    (scene / "extra").touch()
    with pytest.raises(ValueError, match="file set"):
        check_inventory(scene, inventory)
