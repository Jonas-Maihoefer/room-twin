import hashlib
import json
import math
import subprocess
import sys
import types
from pathlib import Path

import pytest

from install_upstream import (
    _install_layout_checkpoint_policy,
    _install_shell_geometry_fix,
    _remove_layout_fidelity_clamp,
)
from migrate_layout_checkpoint import FLOOR_POLICY, PIN, migrate


def _legacy_clamp_source():
    return '''import math
def _room_twin_clamp_fidelity(shell, baseline, max_horizontal=0.59):
    """Keep deterministic repairs inside the existing 0.6 m scan-fidelity gate."""
    originals = dict(baseline["objects"])
    for obj in baseline["objects"].values():
        originals.update(obj.get("merged_members", {}))
    for object_id, obj in shell["objects"].items():
        original = originals.get(object_id)
        if original is None:
            continue
        dx = obj["center"][0] - original["center"][0]
        dy = obj["center"][1] - original["center"][1]
        distance = math.hypot(dx, dy)
        if distance > max_horizontal:
            scale = max_horizontal / distance
            obj["center"][0] = round(original["center"][0] + dx * scale, 4)
            obj["center"][1] = round(original["center"][1] + dy * scale, 4)
    return shell


def solve(shell, baseline, *, use_agent, max_rounds=6):
    from .repair import repair
    current, moves, log = repair(shell)
    current = _room_twin_clamp_fidelity(current, baseline)
    return current, moves, log, {}
'''


def test_installer_migrates_existing_clamp_idempotently():
    source = _legacy_clamp_source()

    migrated = _remove_layout_fidelity_clamp(source, "converge.py")
    assert "_room_twin_clamp_fidelity" not in migrated
    assert "current, moves, log = repair(shell)\n" in migrated
    assert _remove_layout_fidelity_clamp(migrated, "converge.py") == migrated


def test_excessive_deterministic_candidate_is_not_clamped():
    baseline = [0.0, 0.0]
    proposed = [0.6008, 0.0]
    migrated = _remove_layout_fidelity_clamp(_legacy_clamp_source(), "converge.py")
    assert "max_horizontal" not in migrated
    assert math.dist(baseline, proposed) > 0.6
    # The upstream fidelity gate rejects this candidate; no 0.59 m clamp is used.


def _migration_modules(monkeypatch, compatible=False):
    def module(name, **attrs):
        value = types.ModuleType(name)
        for key, item in attrs.items():
            setattr(value, key, item)
        monkeypatch.setitem(sys.modules, name, value)
        return value

    module("litereality_agent")
    module("litereality_agent.pipeline")
    module("litereality_agent.pipeline.scene_init")
    module("litereality_agent.pipeline.scene_init.layout")
    module("litereality_agent.pipeline.scene_init.layout.stage",
           layout_checkpoint_current=lambda scene: compatible and (Path(scene) / "layout_report.json").is_file())
    module("litereality_agent.pipeline.scene_init.ingest")
    module("litereality_agent.pipeline.scene_init.ingest.merge_boxes",
           policy_current=lambda scene: True)
    class Context:
        def __init__(self, scene, output):
            self.scene_dir = scene
            self.output_root = output
            self.state_path = scene / ".litereality" / "pipeline.json"
            self.environment = {"LITEREALITY_FINAL": str(output), "LITEREALITY_OUTPUT": str(output)}
    class RunContext:
        @classmethod
        def resolve(cls, scan, *, output_root):
            output = Path(output_root)
            return Context(output / scan, output)
    module("litereality_agent.pipeline.context", RunContext=RunContext)
    def scene_data_dir(scan):
        output = Path(__import__("os").environ["LITEREALITY_FINAL"])
        return output / scan / "scene_init" / "obj_stage" / "object_init" / "input" / "scene_data" / scan
    module("litereality_agent.pipeline.scene_init.paths", scene_data_dir=scene_data_dir,
           set_scan=lambda _scan: None)
    def shell_from_scene_data(probe):
        return {"objects": {"Storage0": {"center": [0, 0, 0], "size": [1, 1, 1], "yaw": 0}}}
    module("litereality_agent.pipeline.scene_init.layout.adapter",
           shell_from_scene_data=shell_from_scene_data)


def _legacy_migration_scene(tmp_path):
    scan = "kitchen-north"
    output = tmp_path / "output"
    scene = output / scan
    scene.mkdir(parents=True)
    scene_data = scene / "scene_init" / "obj_stage" / "object_init" / "input" / "scene_data" / scan
    scene_data.mkdir(parents=True)
    upstream = tmp_path / "upstream"
    (upstream / ".git").mkdir(parents=True)
    extracted = scene_data / "objects.extracted.pkl"
    extracted.write_bytes(b"original-extraction")
    pre_layout = scene_data / "objects.pre_layout.pkl"
    pre_layout.write_bytes(b"merged-original-layout-input")
    (scene_data / "objects.pkl").write_bytes(b"legacy-clamped-layout")
    baseline = {"source_key": hashlib.sha256(extracted.read_bytes() + FLOOR_POLICY).hexdigest(),
                "shell": {"objects": {"Storage0": {"center": [0, 0, 0],
                                                            "size": [1, 1, 1], "yaw": 0}}}}
    (scene_data / "layout_baseline.json").write_text(json.dumps(baseline), encoding="utf-8")
    (scene_data / "merge_review.json").write_text("{}", encoding="utf-8")
    (scene_data / "layout_report.json").write_text('{"after": 0}', encoding="utf-8")
    state = {"run_id": "synthetic", "stages": {name: {"status": "completed"}
             for name in ("ingest", "reconstruct", "seed", "author", "publish", "simulate", "extra")}}
    (scene / ".litereality").mkdir()
    (scene / ".litereality" / "pipeline.json").write_text(json.dumps(state), encoding="utf-8")
    (scene / ".litereality" / "spatial_baseline.json").write_text(
        '{"immutable": "original-source-baseline"}', encoding="utf-8")
    (scene / ".litereality" / "reconciled_layout.json").write_text(
        '{"stale": "previous-accepted-layout"}', encoding="utf-8")
    stale_spatial = scene / ".litereality" / "spatial_fidelity" / "seed.json"
    stale_spatial.parent.mkdir(parents=True)
    stale_spatial.write_text('{"stale": "seed-attestation"}', encoding="utf-8")
    prior_archive = scene / ".layout-migrations" / "previous-v2"
    prior_preview = prior_archive / "realism_authoring" / "room_preview" / "Room.png"
    prior_preview.parent.mkdir(parents=True)
    prior_preview.write_bytes(b"quarantined-prior-preview")
    (scene / "scene_init" / "scene_stage" / "room_init").mkdir(parents=True)
    (scene / "scene_init" / "scene_stage" / "room_init" / "Room.py").write_text("seed", encoding="utf-8")
    (scene / "realism_authoring" / "room").mkdir(parents=True)
    (scene / "realism_authoring" / "room" / "Room.py").write_text("authored", encoding="utf-8")
    (scene / "scene_init" / "obj_stage" / "object_init" / "object_refs" / scan / "Chair0").mkdir(parents=True)
    (scene / "scene_init" / "obj_stage" / "object_init" / "object_refs" / scan / "Chair0" / "reference.png").write_bytes(b"unaffected-reference")
    (scene / "scene_init" / "obj_stage" / "reconstructed_objs").mkdir(parents=True)
    (scene / "scene_init" / "obj_stage" / "reconstructed_objs" / "Chair0.glb").write_bytes(b"unaffected-asset")
    (scene / "scene_init" / "obj_stage" / "reconstructed_objs" / "Storage0.glb").write_bytes(b"geometry-dependent-asset")
    return scene, scene_data, upstream, baseline, scan


def test_legacy_clamped_checkpoint_restores_immutable_baseline_and_invalidates_dependents(
        tmp_path, monkeypatch):
    scene, scene_data, upstream, baseline, scan = _legacy_migration_scene(tmp_path)
    _migration_modules(monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1\n"))
    baseline_bytes = (scene_data / "layout_baseline.json").read_bytes()

    assert migrate(scene, upstream, scan) == "migrated"
    # This is the regression: the path passed by run_pipeline.ps1 is the pipeline
    # scene root, while the actual layout checkpoint is nested in object_init/input.
    assert not (scene / "objects.pkl").exists()
    assert (scene_data / "objects.pkl").read_bytes() == (scene_data / "objects.pre_layout.pkl").read_bytes()
    assert (scene_data / "layout_baseline.json").read_bytes() == baseline_bytes
    assert (scene / ".litereality" / "spatial_baseline.json").read_text(encoding="utf-8") == '{"immutable": "original-source-baseline"}'
    assert not (scene / ".litereality" / "reconciled_layout.json").exists()
    assert not (scene / ".litereality" / "spatial_fidelity" / "seed.json").exists()
    assert not (scene_data / "layout_report.json").exists()
    state = json.loads((scene / ".litereality" / "pipeline.json").read_text())
    assert set(state["stages"]) == {"extra"}
    migration_dirs = [path for path in (scene / ".layout-migrations").iterdir()
                      if path.name != "previous-v2"]
    assert len(migration_dirs) == 1
    assert (migration_dirs[0] / "realism_authoring" / "room" / "Room.py").is_file()
    assert (migration_dirs[0] / "scene_init" / "scene_stage" / "room_init" / "Room.py").is_file()
    assert (migration_dirs[0] / "scene_init" / "obj_stage" / "object_init" / "input" / "scene_data" / scan / "layout_report.json").is_file()
    assert (migration_dirs[0] / "scene_data" / "objects.pkl.before-migration").read_bytes() == b"legacy-clamped-layout"
    assert (migration_dirs[0] / str(Path(".litereality") / "reconciled_layout.json")).is_file()
    assert (migration_dirs[0] / str(Path(".litereality") / "spatial_fidelity" / "seed.json")).is_file()
    assert (scene / ".layout-migrations" / "previous-v2" / "realism_authoring"
            / "room_preview" / "Room.png").read_bytes() == b"quarantined-prior-preview"
    assert (scene / "scene_init" / "obj_stage" / "object_init" / "object_refs" / scan / "Chair0" / "reference.png").read_bytes() == b"unaffected-reference"
    assert (scene / "scene_init" / "obj_stage" / "reconstructed_objs" / "Chair0.glb").read_bytes() == b"unaffected-asset"
    assert (scene / "scene_init" / "obj_stage" / "reconstructed_objs" / "Storage0.glb").read_bytes() == b"geometry-dependent-asset"
    # A resumed pipeline may write a failed attempt record before it reaches layout.
    state["stages"]["ingest"] = {"status": "failed"}
    state_path = scene / ".litereality" / "pipeline.json"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    assert migrate(scene, upstream, scan) == "migrated"  # safe on resume after partial progress
    assert json.loads(state_path.read_text())["stages"]["ingest"]["status"] == "failed"


def test_fresh_run_without_layout_checkpoint_is_allowed(tmp_path, monkeypatch):
    scene = tmp_path / "output" / "studio-scan"
    scene.mkdir(parents=True)
    upstream = tmp_path / "upstream"
    (upstream / ".git").mkdir(parents=True)
    _migration_modules(monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1\n"))
    assert migrate(scene, upstream, "studio-scan") == "fresh"
    assert not (scene / ".litereality" / "layout_checkpoint_migration.json").exists()
    assert not (scene / ".litereality" / "layout_checkpoint_migration_v3.json").exists()


def test_completed_v2_migration_history_and_quarantined_preview_survive_v3_migration(tmp_path, monkeypatch):
    scene, scene_data, upstream, _baseline, scan = _legacy_migration_scene(tmp_path)
    _migration_modules(monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout=PIN + "\n"))
    old_objects = (scene_data / "objects.pkl").read_bytes()
    archive = scene / ".layout-migrations" / "prior-v2-migration"
    archived_objects = archive / "scene_data" / "objects.pkl.before-migration"
    archived_objects.parent.mkdir(parents=True)
    archived_objects.write_bytes(b"old-v2-layout")
    preview = archive / "realism_authoring" / "room_preview" / "Room.png"
    preview.parent.mkdir(parents=True)
    preview.write_bytes(b"v2-quarantined-preview")
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    legacy_ledger = {
        "schema": "room-twin-layout-migration/2", "phase": "complete",
        "migration_id": "prior-v2-migration", "scene_data": str(scene_data),
        "extraction_sha256": digest(scene_data / "objects.extracted.pkl"),
        "pre_layout_sha256": digest(scene_data / "objects.pre_layout.pkl"),
        "baseline_sha256": digest(scene_data / "layout_baseline.json"),
        "legacy_objects_sha256": digest(archived_objects),
        "objects_sha256": digest(scene_data / "objects.pkl"),
        "quarantine_items": ["realism_authoring/room_preview/Room.png"],
    }
    legacy_ledger_path = scene / ".litereality" / "layout_checkpoint_migration.json"
    legacy_ledger_path.write_text(json.dumps(legacy_ledger), encoding="utf-8")
    old_journal_bytes = legacy_ledger_path.read_bytes()

    assert migrate(scene, upstream, scan) == "migrated"
    assert legacy_ledger_path.read_bytes() == old_journal_bytes
    assert preview.read_bytes() == b"v2-quarantined-preview"
    assert (scene_data / "objects.pkl").read_bytes() == (scene_data / "objects.pre_layout.pkl").read_bytes()
    assert old_objects == b"legacy-clamped-layout"
    v3_ledger = json.loads((scene / ".litereality" / "layout_checkpoint_migration_v3.json").read_text())
    assert v3_ledger["schema"] == "room-twin-layout-migration/3"
    assert v3_ledger["layout_policy"] == "room-twin-layout-v3"


def test_objects_only_checkpoint_is_incomplete_not_fresh(tmp_path, monkeypatch):
    scene = tmp_path / "output" / "capture"
    scene.mkdir(parents=True)
    scene_data = scene / "scene_init" / "obj_stage" / "object_init" / "input" / "scene_data" / "capture"
    scene_data.mkdir(parents=True)
    (scene_data / "objects.pkl").write_bytes(b"ambiguous-existing-geometry")
    upstream = tmp_path / "upstream"
    (upstream / ".git").mkdir(parents=True)
    _migration_modules(monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1\n"))
    with pytest.raises(RuntimeError, match="Conflicting/incomplete layout checkpoint"):
        migrate(scene, upstream, "capture")
    assert (scene_data / "objects.pkl").read_bytes() == b"ambiguous-existing-geometry"


def test_interrupted_migration_resumes_from_journal_without_losing_evidence(tmp_path, monkeypatch):
    scene, scene_data, upstream, _, scan = _legacy_migration_scene(tmp_path)
    _migration_modules(monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1\n"))
    from migrate_layout_checkpoint import _atomic_copy
    real_atomic_copy = _atomic_copy
    failed = False

    def interrupt_restore(source, destination):
        nonlocal failed
        if destination == scene_data / "objects.pkl" and not failed:
            failed = True
            raise OSError("simulated interruption after preserving legacy objects")
        return real_atomic_copy(source, destination)

    monkeypatch.setattr("migrate_layout_checkpoint._atomic_copy", interrupt_restore)
    with pytest.raises(OSError, match="simulated interruption"):
        migrate(scene, upstream, scan)
    ledger_path = scene / ".litereality" / "layout_checkpoint_migration_v3.json"
    assert json.loads(ledger_path.read_text())["phase"] == "prepared"
    quarantine = next((scene / ".layout-migrations").iterdir())
    assert (quarantine / "realism_authoring" / "room" / "Room.py").is_file()
    assert (quarantine / "scene_data" / "objects.pkl.before-migration").read_bytes() == b"legacy-clamped-layout"

    monkeypatch.setattr("migrate_layout_checkpoint._atomic_copy", real_atomic_copy)
    assert migrate(scene, upstream, scan) == "migrated"
    assert (scene_data / "objects.pkl").read_bytes() == (scene_data / "objects.pre_layout.pkl").read_bytes()
    assert json.loads(ledger_path.read_text())["phase"] == "complete"


def test_complete_migration_allows_only_a_rejected_semantic_baseline_rewrite(tmp_path, monkeypatch):
    scene, scene_data, upstream, _, scan = _legacy_migration_scene(tmp_path)
    _migration_modules(monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout=PIN + "\n"))
    assert migrate(scene, upstream, scan) == "migrated"

    # The deterministic layout probe can rewrite pickle bytes without changing geometry.
    # Its unaccepted report must not make the completed migration permanently unresumable.
    candidate = scene_data / "objects.pkl"
    candidate.write_bytes(b"reserialized-source-objects")
    (scene_data / "layout_report.json").write_text(
        json.dumps({"validation": {"passed": False}, "repair_decision": "rejected"}),
        encoding="utf-8",
    )
    assert migrate(scene, upstream, scan) == "migrated"
    assert candidate.read_bytes() == b"reserialized-source-objects"

    adapter = sys.modules["litereality_agent.pipeline.scene_init.layout.adapter"]

    def changed_geometry(probe):
        data = (Path(probe) / "objects.pkl").read_bytes()
        center = [0.2, 0, 0] if data == b"changed-layout-geometry" else [0, 0, 0]
        return {"objects": {"Storage0": {"center": center, "size": [1, 1, 1], "yaw": 0}}}

    monkeypatch.setattr(adapter, "shell_from_scene_data", changed_geometry)
    candidate.write_bytes(b"changed-layout-geometry")
    with pytest.raises(RuntimeError, match="marked complete but its fingerprints"):
        migrate(scene, upstream, scan)
    assert candidate.read_bytes() == b"changed-layout-geometry"


def test_corrupt_baseline_provenance_fails_before_mutation(tmp_path, monkeypatch):
    scene, scene_data, upstream, _, scan = _legacy_migration_scene(tmp_path)
    _migration_modules(monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1\n"))
    baseline_path = scene_data / "layout_baseline.json"
    baseline = json.loads(baseline_path.read_text())
    baseline["source_key"] = "conflicting-extraction"
    baseline_path.write_text(json.dumps(baseline))
    before = (scene_data / "objects.pkl").read_bytes()
    with pytest.raises(RuntimeError, match="Immutable layout baseline does not match"):
        migrate(scene, upstream, scan)
    assert (scene_data / "objects.pkl").read_bytes() == before
    assert (scene / "realism_authoring" / "room" / "Room.py").is_file()


def test_current_compatible_layout_checkpoint_is_reused_without_mutation(tmp_path, monkeypatch):
    scene, scene_data, upstream, _, scan = _legacy_migration_scene(tmp_path)
    _migration_modules(monkeypatch, compatible=True)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1\n"))
    before = (scene_data / "objects.pkl").read_bytes()
    assert migrate(scene, upstream, scan) == "current"
    assert (scene_data / "objects.pkl").read_bytes() == before
    assert (scene_data / "layout_report.json").is_file()


def test_v1_layout_checkpoint_migrates_only_when_every_fingerprint_matches(tmp_path, monkeypatch):
    scene, scene_data, upstream, baseline, scan = _legacy_migration_scene(tmp_path)
    _migration_modules(monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1\n"))
    shell_path = scene_data / "layout_shell.json"
    shell_path.write_text("{}", encoding="utf-8")
    digest = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
    record = {
        "policy": "room-twin-layout-v1",
        "baseline_source_key": baseline["source_key"],
        "baseline_sha256": digest(scene_data / "layout_baseline.json"),
        "extraction_sha256": digest(scene_data / "objects.extracted.pkl"),
        "pre_layout_sha256": digest(scene_data / "objects.pre_layout.pkl"),
        "accepted_objects_sha256": digest(scene_data / "objects.pkl"),
        "accepted_shell_sha256": digest(shell_path),
    }
    (scene_data / "layout_report.json").write_text(json.dumps({"layout_checkpoint": record}), encoding="utf-8")
    assert migrate(scene, upstream, scan) == "migrated"


def test_v1_layout_checkpoint_with_stale_fingerprints_is_preserved(tmp_path, monkeypatch):
    scene, scene_data, upstream, baseline, scan = _legacy_migration_scene(tmp_path)
    _migration_modules(monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1\n"))
    shell_path = scene_data / "layout_shell.json"
    shell_path.write_text("{}", encoding="utf-8")
    (scene_data / "layout_report.json").write_text(json.dumps({"layout_checkpoint": {
        "policy": "room-twin-layout-v1", "baseline_source_key": baseline["source_key"],
        "accepted_shell_sha256": "stale",
    }}), encoding="utf-8")
    original = (scene_data / "objects.pkl").read_bytes()
    with pytest.raises(RuntimeError, match="legacy layout checkpoint fingerprints do not match"):
        migrate(scene, upstream, scan)
    assert (scene_data / "objects.pkl").read_bytes() == original
    assert {path.name for path in (scene / ".layout-migrations").iterdir()} == {"previous-v2"}


def test_unknown_layout_provenance_fails_closed_without_mutation(tmp_path, monkeypatch):
    scene, scene_data, upstream, _, scan = _legacy_migration_scene(tmp_path)
    _migration_modules(monkeypatch)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: types.SimpleNamespace(stdout="28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1\n"))
    (scene_data / "objects.pre_layout.pkl").unlink()
    before = (scene_data / "objects.pkl").read_bytes()
    with pytest.raises(RuntimeError, match="Conflicting/incomplete layout checkpoint"):
        migrate(scene, upstream, scan)
    assert (scene_data / "objects.pkl").read_bytes() == before
    assert (scene_data / "layout_baseline.json").is_file()


def test_installed_layout_policy_guards_all_downstream_completion_checks(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    layout = package / "pipeline" / "scene_init" / "layout"
    layout.mkdir(parents=True)
    (layout / "converge.py").write_text(
        "import math\ndef fidelity_errors(shell, baseline):\n"
        "    if False or math.dist(obj['center'][:2], old['center'][:2]) > 0.6: return []\n",
        encoding="utf-8",
    )
    (layout / "stage.py").write_text(
        'import json\ndef run_layout(scan, scene_data_dir=None):\n'
        '    if not before and not fidelity_errors:\n'
        '            _publish_shell(shell, scene_data_dir, [])\n'
        '            baseline_violations = check(baseline)\n'
        '            drawn = _visualize(scan, baseline, shell, scene_data_dir)\n'
        '        _publish_shell(repaired, scene_data_dir, changed["dropped"])\n'
        '        drawn = _visualize(scan, shell, repaired, scene_data_dir)\n'
        'def _publish_shell(shell, scene_data_dir, dropped): pass\n', encoding="utf-8")
    ingest = package / "pipeline" / "scene_init" / "ingest"
    ingest.mkdir(parents=True)
    (ingest / "__init__.py").write_text(
        'from litereality_agent.pipeline.context import RunContext\n'
        'def complete(context: RunContext) -> bool:\n    return True\n'
        '\ndef run(context: RunContext, options: dict): pass\n', encoding="utf-8")
    for relative in (
        "pipeline/scene_init/reconstruct/__init__.py",
        "pipeline/scene_init/seed.py",
        "pipeline/realism_authoring/author/__init__.py",
        "pipeline/room_qc/publish/__init__.py",
    ):
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            'from litereality_agent.pipeline.context import RunContext\n'
            'def complete(context: RunContext) -> bool:\n    return True\n'
            '\ndef run(context, options): pass\n', encoding="utf-8")

    _install_layout_checkpoint_policy(package)
    installed = {path: path.read_text(encoding="utf-8") for path in package.rglob("*.py")}
    _install_layout_checkpoint_policy(package)
    assert {path: path.read_text(encoding="utf-8") for path in installed} == installed
    assert "layout_checkpoint_current" in installed[layout / "stage.py"]
    assert 'LAYOUT_CHECKPOINT_POLICY = "room-twin-layout-v3"' in installed[layout / "stage.py"]
    assert '"horizontal_m": 0.60' in installed[layout / "stage.py"]
    assert "layout_checkpoint_current" in installed[ingest / "__init__.py"]
    for relative in (
        "pipeline/scene_init/reconstruct/__init__.py",
        "pipeline/scene_init/seed.py",
        "pipeline/realism_authoring/author/__init__.py",
        "pipeline/room_qc/publish/__init__.py",
    ):
        path = package / relative
        source = path.read_text(encoding="utf-8")
        compile(source, str(path), "exec")
        assert "_room_twin_original_complete" in source
        assert "if not layout_checkpoint_current" in source


def test_installer_restores_marked_five_millimeter_policy_to_upstream_limit(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    layout = package / "pipeline" / "scene_init" / "layout"
    layout.mkdir(parents=True)
    (layout / "converge.py").write_text(
        "import math\n# room-twin: seed spatial fidelity limit v2\n"
        "def fidelity_errors(shell, baseline):\n"
        "    if math.dist(obj['center'][:2], old['center'][:2]) > 0.005: return []\n",
        encoding="utf-8",
    )
    (layout / "stage.py").write_text(
        'import json\ndef run_layout(scan, scene_data_dir=None):\n'
        '    if not before and not fidelity_errors:\n'
        '            _publish_shell(shell, scene_data_dir, [])\n'
        '            baseline_violations = check(baseline)\n'
        '            drawn = _visualize(scan, baseline, shell, scene_data_dir)\n'
        '        _publish_shell(repaired, scene_data_dir, changed["dropped"])\n'
        '        drawn = _visualize(scan, shell, repaired, scene_data_dir)\n'
        'def _publish_shell(shell, scene_data_dir, dropped): pass\n', encoding="utf-8")
    ingest = package / "pipeline" / "scene_init" / "ingest"
    ingest.mkdir(parents=True)
    (ingest / "__init__.py").write_text(
        'from litereality_agent.pipeline.context import RunContext\n'
        'def complete(context: RunContext) -> bool:\n    return True\n'
        '\ndef run(context: RunContext, options: dict): pass\n', encoding="utf-8")
    for relative in (
        "pipeline/scene_init/reconstruct/__init__.py",
        "pipeline/scene_init/seed.py",
        "pipeline/realism_authoring/author/__init__.py",
        "pipeline/room_qc/publish/__init__.py",
    ):
        path = package / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            'from litereality_agent.pipeline.context import RunContext\n'
            'def complete(context: RunContext) -> bool:\n    return True\n'
            '\ndef run(context, options): pass\n', encoding="utf-8")

    _install_layout_checkpoint_policy(package)
    converge = (layout / "converge.py").read_text(encoding="utf-8")
    assert "> 0.6" in converge
    assert "0.005" not in converge
    assert "seed spatial fidelity" not in converge
    _install_layout_checkpoint_policy(package)
    assert (layout / "converge.py").read_text(encoding="utf-8") == converge


def test_mesh_vertex_bounds_are_combined_with_transform_scale_and_center(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    extract = package / "room_ops" / "export" / "extract_shell.py"
    export = package / "room_ops" / "export" / "export_room.py"
    extract.parent.mkdir(parents=True)
    export.parent.mkdir(parents=True, exist_ok=True)
    extract.write_text('''def box_frame(o, prefer_long=True):
    cols = [o.matrix_world.to_3x3().col[i] for i in range(3)]
    L = [c.length for c in cols]
    vert = max(range(3), key=lambda i: abs(cols[i].normalized().z))
    horis = [i for i in range(3) if i != vert]
    if prefer_long:
        # walls: the long horizontal axis IS the wall direction — pick it.
        wi, di = horis if L[horis[0]] >= L[horis[1]] else horis[::-1]
    else:
        # objects: keep the object's OWN local axes (local X = wi). Picking by length
        # rotates objects whose local-Y is longer by 90° — that is the chair-orientation
        # bug. The local frame already carries the RoomPlan rotation; don't re-derive it.
        wi, di = horis[0], horis[1]
    up = cols[vert].normalized()
    if up.z < 0:
        up = -up
    wdir = Vector((cols[wi].x, cols[wi].y, 0.0))
    if wdir.length < 1e-6:
        wdir = Vector((1.0, 0.0, 0.0))
    wdir.normalize()
    return o.matrix_world.translation.copy(), up, wdir, up.cross(wdir), L[wi], L[di], L[vert]


def shell_loop(o):
    name = o.name
    c, up, wdir, ddir, W, D, H = box_frame(o)
''', encoding="utf-8")
    export.write_text('def main():\n    shell = extract_shell_json(usdz)\n', encoding="utf-8")

    _install_shell_geometry_fix(package)
    patched = extract.read_text(encoding="utf-8")
    _install_shell_geometry_fix(package)
    assert extract.read_text(encoding="utf-8") == patched
    assert '"semantic_shell.json"' in export.read_text(encoding="utf-8")

    # Keep this test independent of Blender by executing only box_frame with a tiny
    # mathutils-compatible vector and transform fixture.
    import ast

    class Vec:
        def __init__(self, values):
            self.values = tuple(float(v) for v in values)

        def __getitem__(self, index):
            return self.values[index]
        def __setitem__(self, index, value):
            values = list(self.values)
            values[index] = float(value)
            self.values = tuple(values)

        @property
        def x(self): return self.values[0]
        @property
        def y(self): return self.values[1]
        @property
        def z(self): return self.values[2]
        @property
        def length(self): return math.sqrt(sum(v * v for v in self.values))
        def normalized(self): return Vec(v / self.length for v in self.values)
        def normalize(self): self.values = self.normalized().values
        def __neg__(self): return Vec(-v for v in self.values)
        def __sub__(self, other): return Vec(a - b for a, b in zip(self.values, other.values))
        def __add__(self, other): return Vec(a + b for a, b in zip(self.values, other.values))
        def __mul__(self, scalar): return Vec(v * scalar for v in self.values)
        def cross(self, other):
            a, b, c = self.values
            d, e, f = other.values
            return Vec((b * f - c * e, c * d - a * f, a * e - b * d))
        def copy(self): return Vec(self.values)

    tree = ast.parse(patched)
    function = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "box_frame")
    module = ast.Module(body=[function], type_ignores=[])
    namespace = {"Vector": Vec}
    exec(compile(module, str(extract), "exec"), namespace)

    class Matrix3:
        def __init__(self, columns): self.col = columns

    class Matrix4:
        def __init__(self, columns, translation): self.columns, self.translation = columns, translation
        def to_3x3(self): return Matrix3(self.columns)
        def __matmul__(self, local):
            return self.translation + sum((self.columns[i] * local[i] for i in range(3)), Vec((0, 0, 0)))

    class Mesh:
        def __init__(self, vertices): self.vertices = [type("Vertex", (), {"co": Vec(v)}) for v in vertices]

    class Obj:
        type = "MESH"
        name = "Door0"
        def __init__(self, vertices, columns, origin):
            self.data = Mesh(vertices)
            self.matrix_world = Matrix4(columns, Vec(origin))

    # Measured vertices (0.735 x 2.235 x 0.08 m), Y-up source mapped to Blender Z-up.
    mesh_vertices = [(x, y, z) for x in (-0.3675, 0.3675)
                     for y in (-1.1175, 1.1175) for z in (-0.08, 0.0)]
    columns = [Vec((1, 0, 0)), Vec((0, 0, 1)), Vec((0, -1, 0))]
    geometry = namespace["box_frame"](Obj(mesh_vertices, columns, (2, 0, 3)), prefer_long=False)
    assert geometry[0].values == pytest.approx((2.0, 0.04, 3.0))
    assert (geometry[4], geometry[5], geometry[6]) == pytest.approx((0.735, 0.08, 2.235))

    # A centered unit mesh scaled by its transform still yields the same dimensions.
    unit_vertices = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (-0.5, 0.5)]
    scaled_columns = [Vec((0.735, 0, 0)), Vec((0, 0, 2.235)), Vec((0, -0.08, 0))]
    scaled = namespace["box_frame"](Obj(unit_vertices, scaled_columns, (2, 0, 3)), prefer_long=False)
    assert (scaled[4], scaled[5], scaled[6]) == pytest.approx((0.735, 0.08, 2.235))

    # A wall's vertices can be one-sided and asymmetric in local plan coordinates.
    # Its RoomPlan transform origin remains the centerline while mesh bounds provide size.
    wall_vertices = [(x, y, z) for x in (0, 2) for y in (0, 2) for z in (-0.16, 0)]
    wall = namespace["box_frame"](
        Obj(wall_vertices, [Vec((1, 0, 0)), Vec((0, 0, 1)), Vec((0, -1, 0))], (5, 0, 6)),
        center_on_plane=True,
    )
    assert wall[0].values == pytest.approx((5, 0, 7))
    assert (wall[4], wall[5], wall[6]) == pytest.approx((2, 0.16, 2))


def test_kitchen_usdz_door_geometry_and_wall_mapping_match_roomplan():
    import json
    import re
    import zipfile
    from pathlib import Path

    scan = Path(__file__).resolve().parents[3] / "backend" / "testdata"
    room = json.loads((scan / "room.json").read_text(encoding="utf-8"))
    walls = {wall["identifier"]: f"Wall{index}" for index, wall in enumerate(room["walls"])}
    expected = {
        "Door0": ("Wall6", 0.7351, 2.2353),
        "Door1": ("Wall0", 0.9219, 2.2208),
    }
    with zipfile.ZipFile(scan / "room.usdz") as archive:
        for name, (wall_name, width, height) in expected.items():
            path = next(p for p in archive.namelist() if p.endswith(f"/{wall_name}/{name}.usda"))
            source = archive.read(path).decode("utf-8")
            points_match = re.search(r"point3f\[\] points = \[(.*?)\]", source, re.S)
            assert points_match
            coords = [tuple(map(float, item.split(","))) for item in
                      re.findall(r"\(([^()]*)\)", points_match.group(1))]
            extents = [max(p[i] for p in coords) - min(p[i] for p in coords) for i in range(3)]
            assert extents == pytest.approx((width, height, 0.08), abs=0.001)

            transform_start = source.index("matrix4d xformOp:transform =")
            transform_text = source[transform_start:].split("uniform token[] xformOpOrder", 1)[0]
            translation = [float(v) for v in re.findall(
                r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", transform_text)][-4:-1]
            door = next(item for item in room["doors"] if item["identifier"] in source)
            assert door["parentIdentifier"] in room["walls"][int(wall_name[4:])]["identifier"]
            assert walls[door["parentIdentifier"]] == wall_name
            assert translation == pytest.approx(door["transform"][12:15], abs=1e-5)
