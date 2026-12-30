import json
import shutil
from concurrent.futures import ThreadPoolExecutor

import pytest

import procedural_checkpoint as cache
import reliability as registry


@pytest.mark.parametrize(
    "file",
    [
        "mesh.glb",
        "object.py",
        "textures/map",
        "previews/b.png",
        "ref",
        cache.CHECKPOINT,
    ],
)
def test_content_binding(tmp_path, file):
    asset = tmp_path / "asset"
    ref = tmp_path / "ref"
    ref.write_bytes(b"input")
    for name in (
        "mesh.glb",
        "object.py",
        "object.md",
        "textures/map",
        "previews/a.png",
        "previews/b.png",
    ):
        target = asset / name
        target.parent.mkdir(exist_ok=True, parents=True)
        target.write_bytes(name.encode())
    cache.publish_checkpoint(asset, ref)
    assert cache.checkpoint_current(asset, ref)
    moved = shutil.copytree(asset, tmp_path / "copy")
    # Path-bound records cannot prove independence from their old reference.
    new_ref = tmp_path / "new"
    shutil.copyfile(ref, new_ref)
    assert not cache.checkpoint_current(moved, new_ref)
    target = ref if file == "ref" else asset / file
    target.write_bytes(b"changed")
    assert not cache.checkpoint_current(asset, ref)


def prepare(root, source):
    room = root / "realism_authoring/room"
    (room / "textures").mkdir(parents=True)
    (room / "textures/map").write_bytes(b"map")
    (room / "Room.py").write_text(root.name)
    (root / "scene.json").write_text(json.dumps({"legacy": str(source.resolve())}))
    registry.capture_candidate(root, [room], stage="materials", candidate_id="base")
    return room


def test_rejected_then_interrupted(tmp_path):
    room = prepare(tmp_path, tmp_path)
    pointer = tmp_path / ".reliability/accepted.json"
    pointer.write_text('{"candidate_id":"base"}')
    (room / "Room.py").write_text("bad")
    registry.capture_candidate(
        tmp_path, [room], stage="author", parent="base", candidate_id="bad", iteration=1
    )
    (tmp_path / "observation.json").write_text('{"passed":true,"candidate_id":"bad"}')
    with pytest.raises(registry.RecoveryError):
        registry.promote(tmp_path, "bad", kind="accepted")
    registry.record_review(tmp_path, "bad", status="failed", result={"reason": "moved"})
    with pytest.raises(registry.RecoveryError):
        registry.promote(tmp_path, "bad", kind="accepted")
    assert not registry.recovery_plan(tmp_path, "publication", "bad")["safe_to_run"]
    assert json.loads(pointer.read_bytes())["candidate_id"] == "base"
    registry.capture_candidate(
        tmp_path,
        [room],
        stage="materials",
        candidate_id="partial",
        iteration=2,
        stage_status="interrupted",
    )
    auto = registry.recovery_plan(tmp_path, "author-review")
    assert auto["candidate"] != "partial" or not auto["safe_to_run"]
    assert registry.recovery_plan(tmp_path, "author-review", "base")["safe_to_run"]
    registry.restore_candidate(tmp_path, "base", dry_run=False)
    assert (room / "Room.py").read_text() == tmp_path.name
    assert (
        registry.verify_candidate(tmp_path, "bad")["review"]["result"]["reason"]
        == "moved"
    )
    (tmp_path / "scene.json").write_text("{}")
    assert not registry.recovery_plan(tmp_path, "author-review", "base")["safe_to_run"]


def test_relocated_concurrent_restore(tmp_path):
    source = tmp_path / "historical"
    source.mkdir()
    original = source / "Room.py"
    original.write_bytes(b"shared")

    def check(name):
        root = tmp_path / name
        prepare(root, source)
        with pytest.raises(registry.RecoveryError):
            registry.capture_candidate(root, [source], stage="author")
        moved = tmp_path / (name + "-moved")
        root.rename(moved)
        recipe = moved / "realism_authoring/room/Room.py"
        recipe.unlink()
        recipe.hardlink_to(original)
        registry.restore_candidate(moved, "base", dry_run=False)
        assert recipe.read_text() == name
        assert not recipe.samefile(original)

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(check, ["one", "two"]))
    assert original.read_bytes() == b"shared"
    assert list(source.iterdir()) == [original]


def test_stale_manifest(tmp_path):
    prepare(tmp_path, tmp_path)
    path = next((tmp_path / ".reliability").rglob("manifest.json"))
    manifest = json.loads(path.read_bytes())
    manifest["candidate_id"] = "unrelated"
    path.write_text(json.dumps(manifest))
    with pytest.raises(registry.RecoveryError):
        registry.recovery_plan(tmp_path, "author-review", "base")


def test_publish_preflight_identity_and_bytes(tmp_path):
    from publish_candidate import _assert_working_candidate

    room = prepare(tmp_path, tmp_path)
    registry.restore_candidate(tmp_path, "base", dry_run=False)
    manifest = registry.verify_candidate(tmp_path, "base")
    _assert_working_candidate(tmp_path, "base", manifest)
    with pytest.raises(registry.RecoveryError):
        _assert_working_candidate(tmp_path, "other", manifest)
    (room / "textures/map").write_bytes(b"changed")
    with pytest.raises(registry.RecoveryError):
        _assert_working_candidate(tmp_path, "base", manifest)


def test_damaged_blob_cannot_be_restored(tmp_path):
    room = prepare(tmp_path, tmp_path)
    candidate = registry.verify_candidate(tmp_path, "base")
    digest = candidate["artifacts"][0]["sha256"]
    blob = next((tmp_path / ".reliability/objects").rglob(digest))
    blob.write_bytes(b"stale")
    with pytest.raises(registry.RecoveryError):
        registry.restore_candidate(tmp_path, "base", dry_run=False)
    assert (room / "Room.py").read_text() == tmp_path.name


def test_shared_lock_cannot_modify_historical_bytes(tmp_path):
    from runtime import RunLock, RuntimeStop

    history = tmp_path / "history"
    history.mkdir()
    original = history / "run.lock"
    original.write_bytes(b"historical owner")
    root = tmp_path / "relocated"
    lock = root / ".reliability/run.lock"
    lock.parent.mkdir(parents=True)
    lock.hardlink_to(original)
    try:
        with RunLock(root, run_id="new"):
            pass
    except (RuntimeStop, OSError):
        pass
    assert original.read_bytes() == b"historical owner"
