from pathlib import Path

from procedural_checkpoint import checkpoint_current, publish_checkpoint


def test_procedural_checkpoint_rejects_changed_or_incomplete_artifacts(tmp_path):
    root = tmp_path / "asset"
    previews = root / "previews"
    previews.mkdir(parents=True)
    reference = tmp_path / "reference.png"
    for path in (root / "asset.glb", root / "object.py", root / "object.md",
                 previews / "front.png", previews / "closed.png", reference):
        path.write_bytes(path.name.encode())
    assert not checkpoint_current(root)
    publish_checkpoint(root, reference)
    assert checkpoint_current(root)
    assert not checkpoint_current(root, tmp_path / "different-reference.png")
    reference.write_bytes(b"changed")
    assert not checkpoint_current(root)
    publish_checkpoint(root, reference)
    (root / "object.py").write_text("changed", encoding="utf-8")
    assert not checkpoint_current(root)
    publish_checkpoint(root, reference)
    (root / "textures").mkdir()
    (root / "textures" / "new.png").write_bytes(b"texture")
    assert not checkpoint_current(root)


def test_procedural_checkpoint_rejects_unexpected_extra_glb(tmp_path):
    root = tmp_path / "asset"
    previews = root / "previews"
    previews.mkdir(parents=True)
    reference = tmp_path / "reference.png"
    for path in (root / "asset.glb", root / "object.py", root / "object.md",
                 previews / "front.png", previews / "closed.png", reference):
        path.write_bytes(b"data")
    publish_checkpoint(root, reference)
    (root / "other.glb").write_bytes(b"other")
    assert not checkpoint_current(root)
