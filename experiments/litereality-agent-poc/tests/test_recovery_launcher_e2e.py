"""Offline process-boundary recovery through the production PowerShell launcher.

Run with LITEREALITY_UPSTREAM_CHECKOUT set to an isolated checkout at install_upstream.PIN.
Only Blender subprocesses, the upstream layout checkpoint oracle, and the outbound VLM call are
replaced at review time. Publication runs the actual pinned upstream exporter through the isolated
Docker Blender proxy. The recovery planner, candidate store, launcher, acceptance orchestration,
Room Twin spatial validator, accepted pointer, and upstream publish stage remain production code.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
EXPERIMENT = ROOT / "experiments" / "litereality-agent-poc"
PIN = "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def _source_fixture(scan: Path) -> None:
    scan.mkdir(parents=True)
    room = {
        "objects": [{
            "identifier": "fixture-box",
            "transform": [1,0,0,0,0,1,0,0,0,0,1,0,0,0.5,0,1],
            "dimensions": [0.5,1.0,0.5], "category": {"storage": {}},
        }], "walls": [], "doors": [], "windows": [], "openings": [],
        "floors": [{
            "identifier": "fixture-floor",
            "transform": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
            "dimensions": [4.0, 0.1, 3.0],
            "category": {"floor": {}},
        }],
        "floor_polygon": [[-2.0, -1.5], [2.0, -1.5], [2.0, 1.5], [-2.0, 1.5]],
        "ceiling_elevation": 2.5,
    }
    (scan / "room.json").write_text(json.dumps(room), encoding="utf-8")
    (scan / "metadata.json").write_text('{"scanID":"m1-positive-control"}', encoding="utf-8")
    frames = scan / "evidence"
    frames.mkdir()
    (frames / "frame_0001.jpg").write_bytes(b"offline-source-frame")
    (frames / "frame_0001.json").write_text("{}", encoding="utf-8")
    (frames / "depth_0001.png").write_bytes(b"depth-fixture")
    (frames / "conf_0001.png").write_bytes(b"confidence-fixture")


def _recipe(room: Path) -> None:
    room.mkdir(parents=True, exist_ok=True)
    (room / "textures").mkdir(exist_ok=True)
    (room / "textures" / "fixture.png").write_bytes(b"candidate-texture-fixture")
    (room / "Room.py").write_text(
        "import json, sys\nfrom pathlib import Path\n"
        "SHELL = {'objects': {'fixture-box': {'center':[0,0,0.5], 'size':[0.5,0.5,1.0], "
        "'category':'storage'}}, 'walls': {}, 'openings': {}, 'floor_z': 0.0, "
        "'ceiling_z': 2.5, 'floor': {'verts': [[-2,-1.5,0],[2,-1.5,0],"
        "[2,1.5,0],[-2,1.5,0]], 'faces': [[0,1,2,3]]}}\n"
        "if __name__ == '__main__':\n"
        "    import bpy\n"
        "    args = sys.argv[sys.argv.index('--') + 1:]\n"
        "    preview, glb = Path(args[1]), Path(args[2])\n"
        "    for obj in list(bpy.data.objects): bpy.data.objects.remove(obj, do_unlink=True)\n"
        "    bpy.context.scene.unit_settings.system = 'METRIC'\n"
        "    bpy.context.scene.unit_settings.scale_length = 1.0\n"
        "    def cube(name, size, center, category):\n"
        "        bpy.ops.mesh.primitive_cube_add(size=1, location=center)\n"
        "        obj = bpy.context.object; obj.name = name; obj.dimensions = size\n"
        "        obj['category'] = category; bpy.context.view_layer.update()\n"
        "    cube('Floor', (4.0, 3.0, 0.1), (0, 0, -0.05), 'floor')\n"
        "    cube('fixture-box', (0.5, 0.5, 1.0), (0, 0, 0.5), 'storage')\n"
        "    cube('Ceiling', (4.0, 3.0, 0.1), (0, 0, 2.55), 'ceiling')\n"
        "    bpy.ops.wm.save_as_mainfile(filepath=str(preview / 'Room.blend'))\n"
        "    bpy.ops.export_scene.gltf(filepath=str(glb), export_format='GLB')\n"
        "    layout = {'scene':'m1-positive-control', 'ceiling_elevation':2.5,"
        " 'coordinate_frame':{'units':'meters','up':'Z'},"
        " 'objects':[{'id':'Floor','category':'floor','center':[0,0,-0.05], 'size':[4,3,0.1],"
        " 'bbox_min':[-2,-1.5,-0.1], 'bbox_max':[2,1.5,0]},"
        " {'id':'Ceiling','category':'ceiling','center':[0,0,2.55], 'size':[4,3,0.1],"
        " 'bbox_min':[-2,-1.5,2.5], 'bbox_max':[2,1.5,2.6]},"
        " {'id':'fixture-box','category':'storage','center':[0,0,0.5], 'size':[0.5,0.5,1.0],"
        " 'bbox_min':[-0.25,-0.25,0], 'bbox_max':[0.25,0.25,1.0], 'rests_on':'Floor'}]}\n"
        "    (preview / 'room_layout.json').write_text(json.dumps(layout), encoding='utf-8')\n",
        encoding="utf-8",
    )
    (room / "manifest.json").write_text('{"assets":[]}', encoding="utf-8")


def _install_hooks(hooks: Path) -> None:
    hooks.mkdir()
    (hooks / "sitecustomize.py").write_text(
        r'''import ast, hashlib, json, os, sys
from pathlib import Path
import trimesh

root = Path(os.environ["M1_FIXTURE_ROOT"])
log = root / "instrumentation.jsonl"

# Faults are confined to the disposable publication worker. They terminate the
# actual process, leaving the supervisor to report failure and the next launcher
# to recover from the files that were persisted at that boundary.
fault = os.environ.get("M1_PUBLICATION_FAULT")
if fault and Path(sys.argv[0]).name == "publish_candidate.py":
    import subprocess
    real_replace = os.replace
    real_run = subprocess.run
    def interrupt_replace(source, destination):
        publication = Path(destination).name == "publication.json"
        if publication and fault == "metadata":
            os._exit(86)
        real_replace(source, destination)
        if publication and fault == "after-publication":
            os._exit(86)
    def interrupt_export(command, *args, **kwargs):
        publishing = isinstance(command, list) and "litereality_agent.cli" in command
        if publishing and fault == "before-export":
            os._exit(86)
        result = real_run(command, *args, **kwargs)
        if publishing and fault == "after-export" and result.returncode == 0:
            os._exit(86)
        return result
    os.replace = interrupt_replace
    subprocess.run = interrupt_export

def record(kind, **fields):
    with log.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"pid": os.getpid(), "kind": kind, **fields}) + "\n")

from litereality_agent.pipeline import support
import litereality_agent.pipeline.realism_authoring.acceptance as acceptance
import litereality_agent.pipeline.scene_init.layout.stage as layout_stage
import litereality_agent.pipeline.room_qc.publish as publish_stage
from litereality_agent.room_ops import api
from litereality_agent.models.gateway_vlm import vlm
import litereality_agent.models.gateway_vlm as gateway
import spatial_fidelity.pipeline as spatial

def module_run(context, module, args, log_name=None):
    record("stage", stage=log_name or module, module=module)
    args = [str(value) for value in args]
    if module.endswith("build_from_room"):
        out = Path(args[args.index("--out") + 1])
        out.mkdir(parents=True, exist_ok=True)
        # GLB uses Y-up; the real upstream validator maps it to authored Blender Z-up.
        floor = trimesh.creation.box(extents=[4.0, 0.1, 3.0])
        floor.apply_translation([0.0, -0.05, 0.0])
        box = trimesh.creation.box(extents=[0.5, 1.0, 0.5])
        box.apply_translation([0.0, 0.5, 0.0])
        compiled_scene = trimesh.Scene()
        compiled_scene.add_geometry(floor, node_name="Floor", geom_name="Floor")
        compiled_scene.add_geometry(box, node_name="fixture-box", geom_name="fixture-box")
        (out / "Room.glb").write_bytes(compiled_scene.export(file_type="glb"))
        blend = out / "Room.blend"
        blend.write_bytes(b"deterministic-offline-blend")
        layout = {"bounds":{"min":[-2.0,-1.5,-0.1]}, "objects":[
            {"id":"Floor","category":"floor","bbox_min":[-2,-1.5,-0.1],
             "bbox_max":[2,1.5,0],"top_z":0.0},
            {"id":"fixture-box","category":"storage","bbox_min":[-0.25,-0.25,0],
             "bbox_max":[0.25,0.25,1.0],"center":[0,0,0.5],"rests_on":"Floor"},
        ]}
        (out / "room_layout.json").write_text(json.dumps(layout), encoding="utf-8")
        (out / "manifest.json").write_text('{"assets":[]}', encoding="utf-8")
        room_path = Path(args[args.index("--room") + 1]) / "Room.py"
        tree = ast.parse(room_path.read_text(encoding="utf-8"))
        shell = ast.literal_eval(next(node.value for node in tree.body
                                      if isinstance(node, ast.Assign)
                                      and any(isinstance(target, ast.Name) and target.id == "SHELL"
                                              for target in node.targets)))
        from spatial_fidelity.core import from_shell
        snapshot = from_shell(shell)
        snapshot["evidence"] = "evaluated_blender_meshes"
        evidence = {"schema":"room-twin-compiled-spatial-evidence/v1",
                    "artifact":{"path":"Room.blend","sha256":"sha256:" + hashlib.sha256(blend.read_bytes()).hexdigest()},
                    "layout_sha256":"sha256:" + hashlib.sha256((out / "room_layout.json").read_bytes()).hexdigest(),
                    "manifest_sha256":"sha256:" + hashlib.sha256((out / "manifest.json").read_bytes()).hexdigest(),
                    "snapshot":snapshot}
        (out / "spatial_evidence.json").write_text(json.dumps(evidence), encoding="utf-8")
    elif module.endswith("render_vs_capture"):
        out = Path(args[args.index("--out") + 1]) / "pairs"
        out.mkdir(parents=True, exist_ok=True)
        for number in range(1, 7):
            (out / f"pair_{number:05d}.png").write_bytes(b"offline-render-pair")
    return 0, f"offline {log_name or module}"

real_run_module = support.run_module

def instrumented_run_module(context, module, args, log_name=None):
    if log_name == "publish_compile":
        record("stage", stage=log_name, module=module)
        return real_run_module(context, module, args, log_name=log_name)
    return module_run(context, module, args, log_name=log_name)

support.run_module = instrumented_run_module
acceptance.run_module = module_run
publish_stage.run_module = instrumented_run_module
api.bake_room = lambda *_args, **_kwargs: 0
spatial._upstream_layout_checkpoint_current = lambda _path: True
spatial._inspect_upstream_layout = lambda _path: {"passed": True, "fixture": "pinned layout oracle"}
layout_stage.layout_checkpoint_current = lambda _path: True

def ask(role, parts, **kwargs):
    record("provider", role=role, mode=os.environ.get("M1_PROVIDER_MODE"))
    if os.environ.get("M1_PROVIDER_MODE") == "502":
        raise RuntimeError("HTTP 502 Bad Gateway (deterministic offline fixture)")
    return json.dumps({"pass": True, "score": 9, "issues": [], "all_objects_reviewed": True})

vlm.ask = ask
gateway.select_for_pipeline_run = lambda _state, _state_path: "offline-test-model"
''',
        encoding="utf-8",
    )


def _make_layout_reference(scene: Path, capture: Path) -> None:
    sys.path.insert(0, str(EXPERIMENT))
    from spatial_fidelity.core import Policy, compare, from_shell
    from spatial_fidelity.pipeline import (
        _establish_reconciled_reference,
        _layout_artifact_fingerprints,
        ensure_baseline,
    )

    state_dir = scene / ".litereality"
    baseline, _ = ensure_baseline(capture, state_dir, capture / "evidence")
    shell = {"objects": {"fixture-box":{"center":[0,0,0.5],"size":[0.5,0.5,1.0],
                                      "category":"storage"}},
             "walls": {}, "openings": {}, "floor_z": 0.0,
             "ceiling_z": 2.5,
             "floor": {"verts": [[-2,-1.5,0],[2,-1.5,0],[2,1.5,0],[-2,1.5,0]],
                       "faces": [[0,1,2,3]]}}
    candidate = from_shell(shell)
    source_result = compare(baseline, candidate, Policy.upstream(), checkpoint="fixture-ingest")
    assert source_result["passed"], source_result["blocking_violations"]
    layout_data = scene / "scene_init/obj_stage/object_init/input/scene_data" / scene.name
    layout_data.mkdir(parents=True)
    for name in ("objects.extracted.pkl", "objects.pre_layout.pkl", "objects.pkl",
                 "layout_baseline.json", "layout_report.json", "layout_validation.json",
                 "layout_shell.json"):
        if name == "layout_report.json":
            (layout_data / name).write_text('{"agent_calls":0}', encoding="utf-8")
        else:
            (layout_data / name).write_bytes(b"deterministic accepted layout checkpoint")
    artifacts = _layout_artifact_fingerprints(layout_data)
    _establish_reconciled_reference(
        state_dir, baseline, candidate, source_result, {"passed": True}, artifacts,
        {"agent_calls": 0},
    )


def _launcher(python: Path, scan: Path, output: Path, candidate: str,
              action: str, hooks: Path, fixture_root: Path, provider_mode: str,
              publication_fault: str | None = None) -> subprocess.CompletedProcess:
    command = [
        "pwsh", "-NoLogo", "-NoProfile", "-File", str(EXPERIMENT / "run_pipeline.ps1"),
        "-Scan", str(scan), "-OutputRoot", str(output), "-RoomPlanSource", str(scan),
        "-CandidateId", candidate, action,
    ]
    env = os.environ.copy()
    env["LR_PYTHON"] = str(python)
    env["LR_UPSTREAM_ROOT"] = os.environ["LITEREALITY_UPSTREAM_CHECKOUT"]
    env["LR_SPATIAL_EVIDENCE_DIR"] = str(scan / "evidence")
    env["M1_FIXTURE_ROOT"] = str(fixture_root)
    env["M1_PROVIDER_MODE"] = provider_mode
    if publication_fault:
        env["M1_PUBLICATION_FAULT"] = publication_fault
    else:
        env.pop("M1_PUBLICATION_FAULT", None)
    env["PYTHONPATH"] = str(hooks) + os.pathsep + str(EXPERIMENT) + os.pathsep + env.get("PYTHONPATH", "")
    env["COMPARE_FRAMES"] = "0"
    # Docker cold starts and shared CPU contention can exceed several minutes.
    # Give the supervisor time to stop its worker tree before pytest's outer deadline.
    env["LR_STAGE_TIMEOUT_SECONDS"] = "600"
    label = f"{action} {candidate} fault={publication_fault} mode={provider_mode}"
    started = time.monotonic()
    print(f"Starting {label}", flush=True)
    try:
        result = subprocess.run(command, cwd=ROOT, env=env, text=True, capture_output=True, timeout=900)
    except subprocess.TimeoutExpired as exc:
        progress = output / scan.name / ".reliability/progress.json"
        state = progress.read_text() if progress.is_file() else "no progress file"
        pytest.fail(f"{label} timed out: {state}, stderr={exc.stderr!r}")
    print(f"Finished {label} rc={result.returncode} in {time.monotonic()-started:.1f}s", flush=True)
    return result


@pytest.mark.parametrize(("failure_count", "publication_fault"), [
    (1, None), (2, None), (1, "before-export"), (1, "after-export"),
    (1, "metadata"), (1, "after-publication"),
])
def test_fresh_process_502_retry_spatial_acceptance_and_pinned_publish(tmp_path, monkeypatch, failure_count, publication_fault):
    upstream_value = os.environ.get("LITEREALITY_UPSTREAM_CHECKOUT")
    if not upstream_value:
        pytest.fail("LITEREALITY_UPSTREAM_CHECKOUT is required for the pinned recovery integration")
    upstream = Path(upstream_value).resolve()
    revision = subprocess.run(["git", "-C", str(upstream), "rev-parse", "HEAD"],
                              check=True, capture_output=True, text=True).stdout.strip()
    assert revision == PIN

    blender_proxy = str((EXPERIMENT / "docker-blender.cmd").resolve())
    for key, value in {
        "LR_UPSTREAM_REVISION": PIN,
        "LR_RENDER_BACKEND": "docker",
        "LR_HEARTBEAT_SECONDS": "0.5",
        # Match the canonical providers exported by LiteRealitySettings.load() for
        # the initial checkpoint capture and every later launcher process.
        "LR_AUTHOR_PROVIDER": "deepagents",
        "LR_QUALITY_PROVIDER": "deepagents",
        # The pinned pipeline checks that a gateway key is configured before the
        # mocked ask() boundary. This sentinel is never sent over the network.
        "TUDAGPT2_API_KEY_1": "offline-test-sentinel",
        "LR_AUTHOR_RENDER_RES_DIV": "2",
        "LR_DEEPSEEK_REASONING_EFFORT": "high",
        "LR_LAYOUT_DEEPSEEK_REASONING_EFFORT": "high",
        "LR_GATEWAY_MAX_TOKENS": "16384",
        "BLENDER_PATH": blender_proxy,
        "LITEREALITY_BLENDER": blender_proxy,
    }.items():
        monkeypatch.setenv(key, value)

    python = Path(sys.executable)
    fixture_root = tmp_path / "m1-offline-fixture"
    scan = fixture_root / "capture"
    output = fixture_root / "output"
    scene = output / scan.name
    hooks = fixture_root / "hooks"
    _source_fixture(scan)
    _install_hooks(hooks)
    _recipe(scene / "realism_authoring/room")
    _recipe(scene / "scene_init/scene_stage/room_init/room")
    # A supported scene package lets the pinned RunContext resolve this disposable capture.
    sys.path.insert(0, str(upstream / "src"))
    from litereality_agent.room_ops.manifest import write

    write(scene, scan=scan.name, paths={
        "capture": scan,
        "room_init": scene / "scene_init/scene_stage/room_init/room",
        "room_init_preview": scene / "scene_init/scene_stage/room_init/room_preview",
        "room_py": scene / "scene_init/scene_stage/room_init/room/Room.py",
        "room_glb": scene / "scene_init/scene_stage/room_init/room_preview/Room.glb",
        "refroot": scene / "scene_init/obj_stage/object_init/object_refs" / scan.name,
        "authoring": scene / "realism_authoring",
        "authoring_room": scene / "realism_authoring/room",
        "authoring_preview": scene / "realism_authoring/room_preview",
    }, roots={"output": output, "final": output, "scans": scan.parent})
    _make_layout_reference(scene, scan)
    from reliability import capture_candidate, verify_candidate

    parent = capture_candidate(
        scene, [scene / "realism_authoring/room"], stage="materials",
        stage_status="completed", candidate_id="materials-positive-control",
    )

    first = _launcher(python, scan, output, parent["candidate_id"],
                      "-ResumeAuthorReview", hooks, fixture_root, "502")
    assert first.returncode == 1, first.stdout + first.stderr
    candidates = json.loads((scene / ".reliability/candidates" /
                             json.loads((scene / ".reliability/latest_completed.json").read_text())["candidate_id"] /
                             "manifest.json").read_text())
    assert candidates["candidate_id"] != parent["candidate_id"], first.stdout + first.stderr
    assert candidates["review"]["status"] == "provider_error", first.stdout + first.stderr
    assert candidates["review"]["result"]["classification"] == "gateway_502"
    assert candidates["validation"]["status"] != "passed"
    assert not (scene / ".reliability/accepted.json").exists()
    assert verify_candidate(scene, parent["candidate_id"])["artifacts"] == parent["artifacts"]
    assert (scene / ".reliability/candidates" / parent["candidate_id"] / "manifest.json").is_file()
    after_502 = [json.loads(line) for line in (fixture_root / "instrumentation.jsonl").read_text().splitlines()]
    after_502_stages = [item["stage"] for item in after_502 if item["kind"] == "stage"]
    assert after_502_stages.count("acceptance_build") == 1
    assert after_502_stages.count("acceptance_render") == 1

    if failure_count == 2:
        again = _launcher(python, scan, output, parent["candidate_id"],
                          "-ResumeAuthorReview", hooks, fixture_root, "502")
        assert again.returncode == 1, again.stdout + again.stderr
        failed_id = json.loads((scene / ".reliability/latest_completed.json").read_text())["candidate_id"]
        failed = json.loads((scene / ".reliability/candidates" / failed_id / "manifest.json").read_text())
        assert failed["review"]["status"] == "provider_error"
        assert failed["review"]["result"]["classification"] == "gateway_502"
        assert failed["validation"]["status"] != "passed"
        failed_input = json.loads((scene / ".reliability/candidates" /
                                   failed["parent_candidate"] / "manifest.json").read_text())
        assert failed_input["parent_candidate"] == parent["candidate_id"]
        assert not (scene / ".reliability/accepted.json").exists()
        assert verify_candidate(scene, parent["candidate_id"])["artifacts"] == parent["artifacts"]

    retry = _launcher(python, scan, output, parent["candidate_id"],
                      "-ResumeAuthorReview", hooks, fixture_root, "success")
    assert retry.returncode == 0, retry.stdout + retry.stderr
    accepted_id = json.loads((scene / ".reliability/accepted.json").read_text())["candidate_id"]
    accepted = json.loads((scene / ".reliability/candidates" / accepted_id / "manifest.json").read_text())
    review_input = json.loads((scene / ".reliability/candidates" /
                               accepted["parent_candidate"] / "manifest.json").read_text())
    assert review_input["parent_candidate"] == parent["candidate_id"]
    assert accepted["review"]["status"] == "passed"
    assert accepted["validation"]["status"] == "passed"
    assert len(accepted["render_provenance"]["review_render_sha256"]) == 6
    assert accepted["render_provenance"]["backend_attested"] is False

    accepted_pointer = (scene / ".reliability/accepted.json").read_bytes()
    if publication_fault:
        interrupted = _launcher(python, scan, output, accepted_id,
                                "-PublishAcceptedCandidate", hooks, fixture_root, "success", publication_fault)
        assert interrupted.returncode == 86, interrupted.stdout + interrupted.stderr
        assert (scene / ".reliability/accepted.json").read_bytes() == accepted_pointer
        assert verify_candidate(scene, accepted_id)["artifacts"] == accepted["artifacts"]
        from publish_candidate import current_publication
        before_retry = current_publication(scene, accepted_id)
        assert (before_retry is not None) == (publication_fault == "after-publication")

    publish = _launcher(python, scan, output, accepted_id,
                        "-PublishAcceptedCandidate", hooks, fixture_root, "success")
    assert publish.returncode == 0, publish.stdout + publish.stderr
    progress = json.loads((scene / ".reliability/progress.json").read_text())
    assert progress["renderer"] == "docker-blender-proxy"
    publication = json.loads((scene / ".reliability/publication.json").read_text())
    assert publication["candidate_id"] == accepted_id
    assert publication["status"] == "published"
    assert (scene / ".reliability/accepted.json").read_bytes() == accepted_pointer
    assert verify_candidate(scene, accepted_id)["artifacts"] == accepted["artifacts"]
    assert publication["output_glb_sha256"] == _sha(scene / "realism_authoring/room_preview/Room.glb")
    assert (scene / "realism_authoring/room_preview/Room.glb").stat().st_size > 0

    events = [json.loads(line) for line in (fixture_root / "instrumentation.jsonl").read_text().splitlines()]
    provider = [item for item in events if item["kind"] == "provider"]
    extra_review = publication_fault in {"after-export", "metadata"}
    assert [item["mode"] for item in provider] == ["502"] * failure_count + ["success"] * (2 + extra_review)
    process_ids = {item["pid"] for item in provider}
    assert len(process_ids) == failure_count + 2 + extra_review
    stage_calls = [item["stage"] for item in events if item["kind"] == "stage"]
    assert stage_calls.count("acceptance_build") == failure_count + 1
    assert stage_calls.count("acceptance_render") == failure_count + 2 + extra_review
    assert stage_calls.count("publish_compile") == 1 + extra_review
    assert not any(name in stage_calls for name in (
        "ingest", "reconstruct", "seed", "author", "materials", "object_refine",
    ))

    repeated = _launcher(python, scan, output, accepted_id,
                         "-PublishAcceptedCandidate", hooks, fixture_root, "success")
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    events_after_repeat = (fixture_root / "instrumentation.jsonl").read_text().splitlines()
    assert sum('"stage": "publish_compile"' in line for line in events_after_repeat) == 1 + extra_review
    print("M1_E2E_EVIDENCE=" + json.dumps({
        "provider_process_ids": sorted(process_ids),
        "materials_candidate": parent["candidate_id"],
        "accepted_candidate": accepted_id,
        "published_candidate": publication["published_candidate_id"],
        "stage_counts_after_502": {name: after_502_stages.count(name) for name in sorted(set(after_502_stages))},
        "stage_counts_after_retry_and_publication": {
            name: stage_calls.count(name) for name in sorted(set(stage_calls))
        },
        "stage_counts_after_repeat": {
            "publish_compile": sum('"stage": "publish_compile"' in line for line in events_after_repeat)
        },
    }, sort_keys=True))
