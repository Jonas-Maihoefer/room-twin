"""Additional independent strict validation, exclusion and relocation controls."""

from copy import deepcopy
import json
import math
import shutil
import subprocess
import sys

import pytest

import procedural_checkpoint as cache
from runtime import RunLock, RuntimeStop
from spatial_fidelity.core import Policy, _orientation, compare, from_room_layout
from .test_geometry import scene


@pytest.mark.parametrize("reverse", [False, True])
def test_source_claims(reverse):
    original = scene()
    original["objects"]["Twin"] = dict(original["objects"]["Desk"], id="Twin", position=[3, 3, .7])
    trial = deepcopy(original)
    if reverse:
        trial["objects"] = dict(reversed(trial["objects"].items()))
    assert compare(original, trial)["passed"]
    trial["objects"]["Desk"]["source_uuid"] = "shared"
    assert compare(original, trial)["passed"]
    for claim in ("shared", "Desk"):
        trial["objects"]["Twin"]["source_uuid"] = claim
        assert not compare(original, trial)["passed"]


@pytest.mark.parametrize("case", ["path", "contradiction", "duplicate", "basename", "valid"])
def test_mapping_decision(case):
    row = dict(id="Desk", source_glb="item.glb", center=[1, 2, 1], size=[1, 1, 1])
    assets = [dict(glb="right/item.glb", maps_to_prim="Desk")]
    base = from_room_layout({"objects": [row]}, manifest={"assets": assets})
    assert not base["diagnostics"]
    if case == "path":
        row["source_glb"] = "wrong/item.glb"
    if case == "contradiction":
        assets[0].update(maps_to_prim="Seat", represents_prims=["Desk", "Twin"])
    if case == "duplicate":
        assets.append(dict(glb="second.glb", maps_to_prim="Desk"))
    if case == "basename":
        assets.append(dict(glb="wrong/item.glb", maps_to_prim="Seat"))
    for order in (assets, assets[::-1]):
        trial = from_room_layout({"objects": [row]}, manifest={"assets": order})
        measured = scene()
        measured["diagnostics"] = trial["diagnostics"]
        assert compare(scene(), measured)["passed"] == (case == "valid")


@pytest.mark.parametrize("factor", [.99, 1, 1.01])
def test_wall_and_shear(factor):
    base = scene()
    trial = deepcopy(base)
    trial["walls"]["W"]["thickness"] += factor * Policy.strict().wall_endpoint_m
    assert compare(base, trial)["passed"] == (factor <= 1)
    dot = .001 * factor
    matrix = [1, dot, 0, 0, 0, math.sqrt(1 - dot**2), 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
    if factor <= 1:
        _orientation(matrix)
    else:
        with pytest.raises(ValueError, match="shear"):
            _orientation(matrix)


def test_interrupted_writer(tmp_path):
    lock = tmp_path / ".reliability/run.lock"
    lock.parent.mkdir()
    lock.write_bytes(b"stale")
    code = (
        "import sys,os; from runtime import RunLock; "
        "owner=RunLock(sys.argv[1]); owner.acquire(); print('held', flush=True); "
        "sys.stdin.readline(); os._exit(17)"
    )
    child = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert child.stdout.readline().strip() == b"held"
        with pytest.raises((RuntimeStop, OSError)):
            with RunLock(tmp_path):
                pytest.fail("second writer entered")
    finally:
        child.communicate(b"exit\n", timeout=15)
    assert child.returncode == 17
    with RunLock(tmp_path):
        assert lock.stat().st_nlink == 1


@pytest.mark.parametrize("change", ["texture", "missing", "geometry", "route", "duplicate",
                                    "identity", "traversal", "reference"])
def test_routed_copy(tmp_path, change):
    root = tmp_path / "source"
    obj = "reconstructed_objs/Desk"
    ref = "object_init/object_refs/scan/Desk/reference_1024.png"
    geometry = "object_init/input/scene_data/scan/objects.pkl"
    routing = "object_init/routing/routing_manifest.json"
    for name in [ref, geometry, routing] + [obj + "/" + item for item in (
            "Desk.glb", "object.py", "object.md", "previews/a.png", "previews/b.png", "textures/map")]:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name)
    row = dict(name="Desk", category="desk", route="procedural", reference=str(root / ref))
    rows = [row]
    (root / routing).write_text(json.dumps({"scans": {"scan": rows}}))
    cache.publish_checkpoint(root / obj, root / ref)
    copy = shutil.copytree(root, tmp_path / "moved")
    assert cache.checkpoint_current(copy / obj, copy / ref)
    if change == "missing":
        (copy / obj / "object.md").unlink()
    elif change == "texture":
        (copy / obj / "textures/map").write_text("different")
    elif change == "geometry":
        (copy / geometry).write_text("different")
    elif change == "reference":
        (copy / ref).write_text("different")
    elif change == "duplicate":
        rows.append(row)
    elif change == "route":
        row["route"] = "mesh"
    elif change == "identity":
        row["reference"] = ref.replace("Desk", "Twin")
    elif change == "traversal":
        row["reference"] = "../" + ref
    (copy / routing).write_text(json.dumps({"scans": {"scan": rows}}))
    assert not cache.checkpoint_current(copy / obj, copy / ref)


def test_linked_lock_directory(tmp_path):
    history = tmp_path / "historical"
    history.mkdir()
    original = history / "run.lock"
    original.write_bytes(b"historical")
    alias = tmp_path / ".reliability"
    if sys.platform == "win32":
        import _winapi
        _winapi.CreateJunction(str(history), str(alias))
    else:
        alias.symlink_to(history, target_is_directory=True)
    try:
        try:
            with RunLock(tmp_path):
                pass
        except (RuntimeStop, OSError):
            pass
        assert original.read_bytes() == b"historical"
    finally:
        if sys.platform == "win32":
            alias.rmdir()
        else:
            alias.unlink()
