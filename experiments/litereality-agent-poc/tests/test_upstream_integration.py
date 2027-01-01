"""Behavioral checks against the pinned checkout after applying the real installer.

Set LITEREALITY_UPSTREAM_CHECKOUT to a fresh checkout at install_upstream.PIN to run
these focused integration checks. They use mocked HTTP and small settings shims so
the tests stay offline and do not load unrelated GPU, Modal, or image model stacks.
"""

from __future__ import annotations

import importlib
import json
import os
import struct
import sys
import types
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace

import pytest

from install_upstream import (
    PIN,
    _install_procedural_preview_framing,
    _install_procedural_validation_fail_closed,
    _install_procedural_workspace,
    _install_procedural_artifact_freshness,
    _install_sim_validation_checkpoints,
    _install_mesh_wall_evidence,
    _install_evidence_copy_fallback,
    _install_authoring_prompt_efficiency,
    _install_material_render_recovery,
    _install_refinement_session_recovery,
    _install_resume_author_profile,
    _install_acceptance_repair_efficiency,
    _install_texture_metadata_cache,
    install,
)


def test_authoring_prompt_uses_bounded_recipe_reads_and_existing_evidence(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    author = package / "agent" / "author.py"
    author.parent.mkdir(parents=True)
    old = "FIRST Read `Room.md` and `Room.py` IN FULL to learn the helper API"
    open_prompt = (
        "engine could pick it up and simulate it without being told anything else.\n\n"
        "THE ROOM. `Room.py` in your working directory"
    )
    author.write_text(
        old + ".\n" + old + " (how shell materials are assigned).\n" + old + ".\n" + open_prompt,
        encoding="utf-8",
    )
    _install_authoring_prompt_efficiency(package)
    patched = author.read_text(encoding="utf-8")
    _install_authoring_prompt_efficiency(package)
    assert author.read_text(encoding="utf-8") == patched
    assert patched.count("ROOM TWIN RECOVERY v5: fast saved-evidence repair") == 3
    assert patched.count("one `analyze_images` call") == 3
    assert "Do not enumerate directories" in patched
    assert patched.count("ROOM TWIN RECOVERY: open authoring from validated seed") == 1
    assert "Do not start a new scan survey" in patched
    assert "author_resume_summary.md" not in patched
    assert "The `open` profile is a new authoring pass" in patched
    assert "IN FULL" not in patched


def test_legacy_open_profile_migrates_away_required_resume_summary(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    author = package / "agent" / "author.py"
    author.parent.mkdir(parents=True)
    old = "FIRST Read `Room.md` and `Room.py` IN FULL to learn the helper API"
    legacy_open = (
        "engine could pick it up and simulate it without being told anything else.\n\n"
        "ROOM TWIN RECOVERY: fast continuation of saved room. Read exactly `author_resume_summary.md`; "
        "stop if it is absent.\n\nTHE ROOM. `Room.py` in your working directory"
    )
    author.write_text(old + ".\n" + old + ".\n" + old + ".\n" + legacy_open, encoding="utf-8")

    _install_authoring_prompt_efficiency(package)
    patched = author.read_text(encoding="utf-8")

    assert "ROOM TWIN RECOVERY: fast continuation of saved room" not in patched
    assert "ROOM TWIN RECOVERY: open authoring from validated seed" in patched
    assert "author_resume_summary.md" not in patched


def test_resume_author_profile_is_compact_and_registered_with_cli(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    author = package / "agent" / "author.py"
    cli = package / "cli.py"
    author.parent.mkdir(parents=True)
    author.write_text(
        'PROFILES = {"base": PROMPT, "detail": DETAIL_PROMPT, "simulation": SIMULATION_PROMPT, "open": OPEN_PROMPT}\n',
        encoding="utf-8",
    )
    cli.write_text('--author-profile", choices=["base", "detail", "simulation", "open"],', encoding="utf-8")

    _install_resume_author_profile(package)
    patched_author = author.read_text(encoding="utf-8")
    patched_cli = cli.read_text(encoding="utf-8")
    _install_resume_author_profile(package)

    assert author.read_text(encoding="utf-8") == patched_author
    assert patched_author.count("ROOM TWIN RECOVERY: compact saved-scene profile") == 1
    assert '"resume": RESUME_PROMPT' in patched_author
    assert "Do not list or" in patched_author
    assert "Choose one high-impact listed finding." in patched_author
    assert "one bounded Read" in patched_author
    assert "If the summary says the saved review is unavailable" in patched_author
    assert "If a path is `BLOCKED:` or `NOT_FOUND:`" in patched_author
    resume_start = patched_author.index("RESUME_PROMPT =")
    profiles_start = patched_author.index("PROFILES =", resume_start)
    assert "author_resume_summary.md" in patched_author[resume_start:profiles_start]
    assert 'choices=["base", "detail", "simulation", "open", "resume"]' in patched_cli


def test_refinement_recovery_installer_exposes_resume_targets_and_session_reason(tmp_path, monkeypatch):
    package = tmp_path / "src" / "litereality_agent"
    refine = package / "pipeline" / "realism_authoring" / "author" / "refine_objects.py"
    cli = package / "cli.py"
    refine.parent.mkdir(parents=True)
    refine.write_text(
        '''import os
def build_server(obj_dir, targets, blender, tag, counter):
    @sdk_tool("render_object", "Build the current object.py and return a montage: the REAL capture "
                              "photo(s) next to 4 turntable views of your build. Read it to compare.", {})
    async def render_object(args):
        res = await asyncio.to_thread(_render_object_sync, obj_dir, targets, blender, tag, counter)
        return {"content": [{"type": "text", "text": json.dumps(res)}], "is_error": "error" in res}

async def refine_one():
    spec = SessionSpec(
        step_budget=40, timeout_seconds=600,
    )
    for attempt in range(1, 2):
        terminal_ok = False
        try:
            async with _SEM:
                async for m in harness.run(spec):
                    for block in getattr(m, "content", []) or []:
                        if type(block).__name__ == "ToolUseBlock":
                            calls += 1
                            nm = (getattr(block, "name", "?") or "?").split("__")[-1]
                            counts[nm] = counts.get(nm, 0) + 1
                            # Objects refine concurrently, so the line leads with WHICH object.
                            hint = hint_for(nm, getattr(block, "input", {}) or {}, 34)
                            print(f"  [{name}] {nm:<14} {hint}".rstrip(), flush=True)
                    if isinstance(m, providers.SessionResult):
                        terminal_ok = not m.is_error and not m.stopped
                        summary = m.result or ""
                        cost = m.total_cost_usd
            if not terminal_ok:
                raise RuntimeError("refinement session incomplete: " + summary[:200])
        except Exception as exc:
            last_err = exc
''',
        encoding="utf-8",
    )
    cli.write_text(
        "import os\n"
        "def _author_options(args):\n"
        "    opts = {}\n"
        "    return opts\n\n\n"
        "def _reconstruct_options(args) -> dict:\n"
        "    return {}\n",
        encoding="utf-8",
    )

    _install_refinement_session_recovery(package)
    patched_refine = refine.read_text(encoding="utf-8")
    patched_cli = cli.read_text(encoding="utf-8")
    _install_refinement_session_recovery(package)

    assert refine.read_text(encoding="utf-8") == patched_refine
    assert cli.read_text(encoding="utf-8") == patched_cli
    compile(patched_refine, str(refine), "exec")
    assert 'LR_REFINE_SESSION_TIMEOUT_SECONDS", "1200"' in patched_refine
    assert 'print(f"  [{tag}] render_object failed:' in patched_refine
    assert 'getattr(m, "stopped", "")' in patched_refine
    assert 'startswith("<think>")' in patched_refine
    assert "missing terminal result" in patched_refine
    assert 'LR_REFINE_OBJECTS", "").strip()' in patched_cli

    namespace = {}
    exec(compile(patched_cli, str(cli), "exec"), namespace)
    monkeypatch.setenv("LR_REFINE_OBJECTS", "Wall1_Door_0,Wall5_Window_0")
    assert namespace["_author_options"](SimpleNamespace())["objects"] == "Wall1_Door_0,Wall5_Window_0"


def test_acceptance_repair_prompt_acts_on_saved_findings_within_budget(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    acceptance = package / "pipeline" / "realism_authoring" / "acceptance.py"
    acceptance.parent.mkdir(parents=True)
    acceptance.write_text(
        '''prompt=f"""Repair this room's remaining support and visual defects.
Read {report} and its referenced validation/review evidence. Read Room.md and capture evidence
under {scan}. Edit only this room directory. Fix support FIRST: floor contacts, appropriate
table/shelf surfaces, wall attachments, every member of merged groups and chair stacks.
Use actual geometry, not bounding-box top heights. For articulated furniture declare
support_part on each supported group so it follows the correct moving link.
Preserve manifest identities, represents_prims, source neural meshes and articulated joints.
Do not delete difficult objects, add invisible supports, change checks or edit reports.
Inspect renders against photographs. Save valid Room.py frequently. Do not launch another
model. The supervisor will rebuild and independently check your result. Budget: {steps} tool
calls / {seconds} seconds. Return a concise summary of fixes and unresolved problems.""",
''',
        encoding="utf-8",
    )
    _install_acceptance_repair_efficiency(package)
    patched = acceptance.read_text(encoding="utf-8")
    _install_acceptance_repair_efficiency(package)
    compile(patched, str(acceptance), "exec")
    assert acceptance.read_text(encoding="utf-8") == patched
    assert patched.count("ROOM TWIN RECOVERY: focused acceptance repair") == 1
    assert "save Room.py immediately after each coherent fix" in patched
    assert "Do not render or analyze the same unchanged recipe twice." in " ".join(patched.split())
    assert "The saved support check is authoritative" in patched


def test_mesh_wall_evidence_fallback_parses_wall_meshes_and_ignores_openings(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    parser = package / "agent" / "tools" / "shared" / "stitch_wall_image" / "stitch_wall.py"
    parser.parent.mkdir(parents=True)
    parser.write_text(
        "import re, zipfile\nfrom pathlib import Path\nfrom dataclasses import dataclass\nimport numpy as np\n"
        "@dataclass\nclass WallPlane:\n    name: str\n    center: np.ndarray\n    u_axis: np.ndarray\n    v_axis: np.ndarray\n    normal: np.ndarray\n    width_m: float\n    height_m: float\n"
        "def _parse_numbers(text): return [float(v) for v in re.findall(r'[-+]?\\d*\\.?\\d+', text)]\n"
        "def _parse_matrix4d(text): return np.eye(4)\n"
        "def load_wall_planes(usdz_path):\n"
        "    planes=[]\n    with zipfile.ZipFile(usdz_path) as archive:\n"
        "        for name in archive.namelist():\n"
        "            if not re.search(r'assets/Parametric/Walls/(Wall\\d+)/(Wall\\d+)\\.usda$', name): continue\n"
        "    # Existing parser leaves planes empty for mesh-only exports.\n"
        "    planes.sort(key=lambda p: p.name)\n    return planes\n",
        encoding="utf-8",
    )
    _install_mesh_wall_evidence(package)
    patched = parser.read_text(encoding="utf-8")
    _install_mesh_wall_evidence(package)
    assert parser.read_text(encoding="utf-8") == patched

    import importlib.util
    spec = importlib.util.spec_from_file_location("mesh_wall_test_parser", parser)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    wall_points = "[(0, 0, 0), (3, 0, 0), (3, 2.4, 0), (0, 2.4, 0), (0, 0, -0.1), (3, 0, -0.1), (3, 2.4, -0.1), (0, 2.4, -0.1)]"
    scan = tmp_path / "mesh-only.usdz"
    import zipfile
    with zipfile.ZipFile(scan, "w") as archive:
        archive.writestr("assets/Mesh/Walls/Wall0/Wall0.usda", f"point3f[] points = {wall_points}")
        archive.writestr("assets/Mesh/Walls/Wall0/Window0.usda", f"point3f[] points = {wall_points}")
    planes = module.load_wall_planes(scan)
    assert [plane.name for plane in planes] == ["Wall0"]
    assert planes[0].width_m == pytest.approx(3.0)
    assert planes[0].height_m == pytest.approx(2.4)


def test_evidence_pack_copies_directories_when_windows_denies_symlinks(tmp_path, monkeypatch):
    package = tmp_path / "src" / "litereality_agent"
    source = package / "agent" / "evidence_pack.py"
    source.parent.mkdir(parents=True)
    source.write_text(
        "import os, shutil\nfrom pathlib import Path\n"
        "def _link(link: Path, target: Path) -> None:\n"
        "    if link.is_symlink() or link.exists():\n"
        "        if link.is_symlink() or link.is_file():\n            link.unlink()\n"
        "        else:\n            shutil.rmtree(link)\n"
        "    os.symlink(os.path.realpath(target), link)\n"
        "def has_capture(path): raise AssertionError('cached capture must not be enumerated')\n"
        "def build(authoring_root, scan_dir, surface_ref, *, sheets=True, force=False, scene_dir=None):\n"
        "    from litereality_agent import evidence_kit\n"
        "    pack=Path(authoring_root)/'evidence'\n"
        '    if pack.is_dir() and not force and (pack / "README.md").is_file() and has_capture(pack / "scan"):\n'
        "        return pack\n"
        "    raise AssertionError('complete evidence pack must be reused')\n",
        encoding="utf-8",
    )
    _install_evidence_copy_fallback(package)
    import importlib.util
    spec = importlib.util.spec_from_file_location("evidence_pack_test", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    denied = OSError("symlink privilege unavailable")
    denied.winerror = 1314

    def deny_symlink(*args, **kwargs):
        raise denied

    monkeypatch.setattr(module.os, "symlink", deny_symlink)
    target = tmp_path / "scan"
    target.mkdir()
    (target / "frame_00001.json").write_text("{}", encoding="utf-8")
    link = tmp_path / "evidence" / "scan"
    link.parent.mkdir()
    module._link(link, target)
    assert (link / "frame_00001.json").read_text(encoding="utf-8") == "{}"
    assert not link.is_symlink()

    removal_attempted = False

    def deny_remove(*args, **kwargs):
        nonlocal removal_attempted
        removal_attempted = True
        raise PermissionError("scan copy is currently open")

    monkeypatch.setattr(module.shutil, "rmtree", deny_remove)
    module._link(link, target)
    assert (link / "frame_00001.json").read_text(encoding="utf-8") == "{}"
    assert removal_attempted is False
    (link.parent / "README.md").write_text("complete", encoding="utf-8")
    fake_package = types.ModuleType("litereality_agent")
    fake_package.evidence_kit = types.SimpleNamespace(__file__=str(tmp_path / "evidence_kit.py"))
    monkeypatch.setitem(sys.modules, "litereality_agent", fake_package)
    assert module.build(tmp_path, target, None) == link.parent


def test_polyhaven_metadata_cache_survives_module_restart_without_network(tmp_path, monkeypatch):
    package = tmp_path / "src" / "litereality_agent"
    materializer = package / "room_ops" / "compile" / "fetch_textures.py"
    materializer.parent.mkdir(parents=True)
    materializer.write_text(
        "import hashlib, requests\nfrom pathlib import Path\n"
        "CACHE=Path('unused')\n_FILES_CACHE={}\nAPI='https://example.invalid/{id}'\n"
        "def _api_files(asset_id: str) -> dict:\n"
        "    if asset_id not in _FILES_CACHE:\n"
        "        r = requests.get(API.format(id=asset_id), timeout=30)\n"
        "        r.raise_for_status()\n"
        "        _FILES_CACHE[asset_id] = r.json()\n"
        "    return _FILES_CACHE[asset_id]\n",
        encoding="utf-8",
    )
    _install_texture_metadata_cache(package)
    import importlib.util
    spec = importlib.util.spec_from_file_location("texture_cache_test", materializer)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.CACHE = tmp_path / "texcache"
    expected = {"Diffuse": {"1k": {"jpg": {"url": "https://cdn.invalid/wood.jpg", "md5": "abc"}}}}
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return expected

    monkeypatch.setattr(module.requests, "get", lambda *a, **k: calls.append(a[0]) or Response())
    assert module._api_files("oak_veneer_01") == expected
    assert len(calls) == 1
    module._FILES_CACHE.clear()

    def offline(*args, **kwargs):
        raise AssertionError("cached metadata must not issue another request")

    monkeypatch.setattr(module.requests, "get", offline)
    assert module._api_files("oak_veneer_01") == expected


def test_procedural_workspace_patch_is_idempotent_and_job_scoped(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    generator = package / "models" / "object_generation" / "generate.py"
    generator.parent.mkdir(parents=True)
    generator.write_text(
        "    spec = providers.SessionSpec(\n"
        "        prompt=prompt,\n"
        "        cwd=AGENT_PKG,\n"
        "        read_roots=(job.image.parent, job.glb.parent),\n"
        "        file_tools=(\"Bash\",),\n"
        "    )\n",
        encoding="utf-8",
    )

    _install_procedural_workspace(package)
    patched = generator.read_text(encoding="utf-8")
    _install_procedural_workspace(package)

    assert generator.read_text(encoding="utf-8") == patched
    assert "cwd=job.glb.parent" in patched
    assert "read_roots=(job.image, AGENT_PKG / '.claude' / 'skills' / SKILL_NAME)" in patched
    assert 'capability_tools=("fetch_material",)' in patched
    assert "capability_scene=job.glb.parent" in patched
    assert "controlled PBR texture retrieval" in patched
    assert "call mcp__cap__fetch_material" in patched


def test_procedural_workspace_patch_rejects_unknown_layout(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    generator = package / "models" / "object_generation" / "generate.py"
    generator.parent.mkdir(parents=True)
    generator.write_text("providers.SessionSpec(prompt=prompt, cwd=somewhere_else)", encoding="utf-8")
    with pytest.raises(RuntimeError, match="incompatible upstream layout"):
        _install_procedural_workspace(package)


def test_procedural_workspace_patch_migrates_broad_legacy_read_roots(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    generator = package / "models" / "object_generation" / "generate.py"
    generator.parent.mkdir(parents=True)
    generator.write_text(
        '    spec = providers.SessionSpec(\n'
        '        prompt=prompt,\n'
        '        cwd=job.glb.parent,\n'
        '        read_roots=(job.image.parent, AGENT_PKG),\n'
        '        capability_tools=("fetch_material",),\n'
        '        capability_scene=job.glb.parent,\n'
        '    )\n',
        encoding="utf-8",
    )

    _install_procedural_workspace(package)
    patched = generator.read_text(encoding="utf-8")
    _install_procedural_workspace(package)

    assert generator.read_text(encoding="utf-8") == patched
    assert "read_roots=(job.image, AGENT_PKG / '.claude' / 'skills' / SKILL_NAME)" in patched


def test_procedural_workspace_patch_accepts_read_only_source_evidence_root(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    generator = package / "models" / "object_generation" / "generate.py"
    generator.parent.mkdir(parents=True)
    installed = (
        "    spec = providers.SessionSpec(\n"
        "        prompt=prompt,\n"
        "        cwd=job.glb.parent,\n"
        "        read_roots=tuple([job.image, job.glb.parent, AGENT_PKG / '.claude' / 'skills' / SKILL_NAME]\n"
        "                         + ([Path(source_evidence).resolve()]\n"
        "                            if source_evidence and Path(source_evidence).is_dir() else [])),\n"
        '        capability_tools=("fetch_material",),\n'
        "        capability_scene=job.glb.parent,\n"
        "    )\n"
    )
    generator.write_text(installed, encoding="utf-8")

    _install_procedural_workspace(package)
    patched = generator.read_text(encoding="utf-8")
    _install_procedural_workspace(package)
    assert generator.read_text(encoding="utf-8") == patched
    assert "read_roots=tuple([job.image, job.glb.parent" in patched
    assert "controlled PBR texture retrieval" in patched


def test_preview_framing_patch_is_repeatable_and_keeps_tall_objects_in_frame(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    renderer = (package / "models" / "object_generation" / "articulated-glb-agent" / ".claude"
                / "skills" / "image-to-articulated-glb" / "scripts" / "render_glb_preview.py")
    renderer.parent.mkdir(parents=True)
    renderer.write_text("    cam.location = center + direction * radius * 2.6\n", encoding="utf-8")

    _install_procedural_preview_framing(package)
    patched = renderer.read_text(encoding="utf-8")
    _install_procedural_preview_framing(package)

    assert renderer.read_text(encoding="utf-8") == patched
    assert "radius * 4.2" in patched
    assert "camera framing fits object height" in patched


def test_sim_validation_checkpoint_reuses_only_unchanged_passing_artifacts(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    sim_package = package / "models" / "object_generation" / "sim"
    sim_package.mkdir(parents=True)
    pipeline = sim_package / "pipeline.py"
    pipeline.write_text(
        "from pathlib import Path\nimport json\n"
        "def compile_object(glb, run_checks=True):\n    return {'object': glb.stem, 'status': 'compiled'}\n"
        "def compile_directory(recon_dir: Path, *, run_checks: bool = True) -> dict:\n"
        "    recon_dir = Path(recon_dir)\n"
        "    glbs = sorted(recon_dir.glob('*/*.glb')) + sorted(recon_dir.glob('*.glb'))\n"
        "    rows = [compile_object(glb, run_checks=run_checks) for glb in glbs]\n"
        "    return {'rows': rows, 'passed': sum(row.get('check') == 'pass' for row in rows)}\n",
        encoding="utf-8",
    )
    for name in ("checks.py", "properties.py", "urdf.py"):
        (sim_package / name).write_text("# stable validator\n", encoding="utf-8")

    _install_sim_validation_checkpoints(package)
    patched = pipeline.read_text(encoding="utf-8")
    _install_sim_validation_checkpoints(package)
    assert pipeline.read_text(encoding="utf-8") == patched
    assert "_reuse_sim_checkpoint(glb) if run_checks else None" in patched

    glb = tmp_path / "reconstruct" / "Chair0.glb"
    glb.parent.mkdir()
    glb.write_bytes(b"valid glb fixture")
    out = glb.parent / "sim"
    out.mkdir()
    for name in ("Chair0.physics.json", "Chair0.urdf", "Chair0_drop.xml",
                 "Chair0_release.xml", "Chair0_tilt.xml"):
        (out / name).write_text("valid artifact", encoding="utf-8")
    (out / "Chair0.sim_check.json").write_text(
        json.dumps({"object": "Chair0", "pass": True, "findings": []}), encoding="utf-8"
    )

    namespace = {"__file__": str(pipeline), "Path": Path, "json": json}
    exec(compile(patched, str(pipeline), "exec"), namespace)
    result = namespace["compile_directory"](glb.parent)
    assert result["rows"] == [{"object": "Chair0", "status": "ok", "check": "pass", "cached": True}]
    checkpoint = out / "Chair0.validation_checkpoint.json"
    assert json.loads(checkpoint.read_text(encoding="utf-8"))["schema"] == 1

    restarted = {"__file__": str(pipeline), "Path": Path, "json": json}
    exec(compile(patched, str(pipeline), "exec"), restarted)
    result = restarted["compile_directory"](glb.parent)
    assert result["rows"][0]["cached"] is True

    glb.write_bytes(b"changed glb fixture")
    result = restarted["compile_directory"](glb.parent)
    assert result["rows"] == [{"object": "Chair0", "status": "compiled"}]


def test_procedural_validation_patch_is_repeatable_and_fails_closed(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    generator = package / "models" / "object_generation" / "generate.py"
    generator.parent.mkdir(parents=True)
    generator.write_text(
        'PROBE_SCRIPT = AGENT_PKG / ".claude" / "probe_glb.py"\n'
        'COMPLETENESS_SCRIPT = AGENT_PKG / ".claude" / "completeness_check.py"\n'
        '    completeness: dict = field(default_factory=dict)  # last reference-vs-render VLM report\n'
        '        return json.loads(proc.stdout)\n'
        '    except Exception as e:  # noqa: BLE001\n'
        '        return {"pass": True, "violations": [], "probe_error": f"{type(e).__name__}: {e}"}\n'
        '    if not job.image or not Path(job.image).is_file() or not renders:\n'
        '        return {"pass": True, "missing": [], "notes": "no reference or renders"}\n'
        '        return json.loads(proc.stdout)\n'
        '    except Exception as e:  # noqa: BLE001\n'
        '        return {"pass": True, "missing": [], "notes": f"completeness error: {type(e).__name__}"}\n'
        'report.get("pass", True)\nreport.get("pass", True)\n'
        '            if await asyncio.to_thread(verify, job):\n'
        '                # Passed geometry; now the completeness gate (VLM: does it match the reference?).\n'
        '                comp = (\n'
        '                    {"pass": True}\n'
        '                    if getattr(args, "no_completeness", False)\n'
        '                    else await asyncio.to_thread(completeness_report, job)\n'
        '                )\n'
        'if comp.get("pass", True):\n',
        encoding="utf-8",
    )
    checker = (package / "models" / "object_generation" / "articulated-glb-agent" / ".claude"
               / "skills" / "image-to-articulated-glb" / "scripts" / "completeness_check.py")
    checker.parent.mkdir(parents=True)
    checker.write_text(
        'if m else {"pass": True, "missing": [], "notes": "unparsed"}\n'
        'return {"pass": True, "missing": [], "notes": "no renders to compare", "error": "no_renders"}\n'
        'return {"pass": True, "missing": [], "notes": f"vlm error: {type(e).__name__}", "error": str(e)}\n'
        '    data.setdefault("pass", True)\n'
        '    data.setdefault("missing", [])\n'
        '    data.setdefault("notes", "")\n'
        '    return data\n', encoding="utf-8")

    _install_procedural_validation_fail_closed(package)
    patched = generator.read_text(encoding="utf-8")
    _install_procedural_validation_fail_closed(package)

    assert generator.read_text(encoding="utf-8") == patched
    assert '"pass": False' in patched
    assert 'report.get("pass", False)' in patched
    assert "probe exited" in patched and "completeness check exited" in patched
    assert "preserve structured completeness rejection" in patched
    assert "reference image or rendered previews unavailable" in patched
    assert 'if comp.get("pass", False):' in patched
    assert 'job.physics = physics' in patched
    assert 'physics simulation failed' in patched
    assert 'no_completeness' not in patched
    checker_text = checker.read_text(encoding="utf-8")
    assert "completeness fails closed" in checker_text
    assert 'setdefault("pass", False)' in checker_text
    assert '"pass": False' in checker_text
    assert 'if not Path(gateway_dir).is_dir()' in checker_text
    assert '"deferred": True' in checker_text
    assert "mandatory host-side final gate" in checker_text


def test_procedural_artifact_freshness_patch_is_idempotent_and_rejects_stale_pairs(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    generator = package / "models" / "object_generation" / "generate.py"
    generator.parent.mkdir(parents=True)
    generator.write_text(
        'def verify_reasons(job: Job) -> list[str]:\n'
        '    d = job.glb.parent\n'
        '    previews = d / "previews"\n'
        '    n_prev = len(list(previews.glob("*.png"))) if previews.is_dir() else 0\n'
        '    missing = []\n'
        '    if not job.glb.is_file():\n'
        '        missing.append("no glb")\n'
        '    if n_prev < 2:\n'
        '        missing.append(f"{n_prev} preview(s), need 2")\n'
        '    return missing\n'
        'def verify(job: Job) -> bool:\n'
        '    d = job.glb.parent\n'
        '    previews = d / "previews"\n'
        '    n_prev = len(list(previews.glob("*.png"))) if previews.is_dir() else 0\n'
        '    files_ok = (\n'
        '        job.glb.is_file()\n'
        '        and n_prev >= 2\n'
        '        and (d / "object.py").is_file()\n'
        '        and (d / "object.md").is_file()\n'
        '    )\n'
        '    return files_ok\n'
        'async def process(job):\n'
        '    async with sem:\n'
        '        if args.skip_existing and job.glb.parent.exists():\n'
        '            saved = resume_note(job)\n'
        '            if saved:\n'
        '                # room-twin: procedural interrupted-work recovery\n'
        '                feedback = saved\n'
        '            feedback = resume_note(job) + probe_feedback(job.probe)\n',
        encoding="utf-8",
    )

    _install_procedural_artifact_freshness(package)
    patched = generator.read_text(encoding="utf-8")
    _install_procedural_artifact_freshness(package)

    assert generator.read_text(encoding="utf-8") == patched
    compile(patched, str(generator), "exec")
    assert "_artifact_staleness_reasons(job)" in patched
    assert "STALE BUILD OR RENDER ARTIFACTS" in patched
    assert "Rebuild the GLB from the current object.py recipe" in patched


class _Settings:
    def __init__(self, **values):
        self.__dict__.update(values)
        self.dino_backend = values.get("dino_backend", os.environ.get("LR_DINO_BACKEND", "auto"))
        self.dino_model = values.get("dino_model", os.environ.get("LR_DINO_MODEL", "IDEA-Research/grounding-dino-tiny"))
        self.dino_embed_model = values.get("dino_embed_model", os.environ.get("LR_DINO_EMBED_MODEL", "facebook/dinov2-small"))
        self.repo_root = Path.cwd()
        self.final_root = None
        self.image_model = values.get(
            "image_model", "black-forest-labs/flux-3-image-klein"
        )

    def modal_configured(self):
        return bool(getattr(self, "modal_token_id", None) and getattr(self, "modal_token_secret", None))

    def modal_credentials(self):
        return {"token_id": getattr(self, "modal_token_id", None), "token_secret": getattr(self, "modal_token_secret", None)}

    def as_environment(self):
        return {}

    def resolved_output_root(self):
        return Path(os.environ.get("LITEREALITY_OUTPUT", Path.cwd() / "upstream-test-output"))

    def resolved_scans_dir(self):
        return Path(os.environ.get("LR_SCANS_DIR", Path.cwd() / "upstream-test-scans"))


class _ApiResponse:
    def __init__(self, status, content, content_type="application/json"):
        self.status_code = status
        self.content = content
        self.headers = {"Content-Type": content_type}

    def json(self):
        return json.loads(self.content)

    def iter_content(self, chunk_size):
        yield self.content

    def close(self):
        pass


@pytest.fixture(autouse=True)
def isolate_model_selection(monkeypatch):
    # Model selection has its own transport-injected tests. Stage tests must not probe
    # the developer's gateway or consume a live TUDA quota.
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "model_gateway"))
    from resilience import MODELS
    import resilience

    def select_offline(state, _state_path):
        return state.setdefault("selected_agent_model", MODELS[0])

    monkeypatch.setattr(resilience, "select_for_pipeline_run", select_offline)


@pytest.fixture(scope="module")
def upstream():
    checkout_value = os.environ.get("LITEREALITY_UPSTREAM_CHECKOUT")
    if not checkout_value:
        pytest.fail("LITEREALITY_UPSTREAM_CHECKOUT is required; pinned integration tests must run.")
    checkout = Path(checkout_value).resolve()
    # Match the installer: an incomplete Desktop-injected GIT_CONFIG_COUNT can make
    # this read-only revision check fail before pinned integration coverage starts.
    git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")}
    revision = __import__("subprocess").run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"], capture_output=True, text=True, env=git_env
    )
    if revision.returncode:
        pytest.fail(f"Could not verify pinned upstream revision: {revision.stderr.strip()}")
    head = revision.stdout.strip()
    if head != PIN:
        pytest.fail(f"Expected pinned upstream {PIN}, found {head}.")
    install(checkout)
    # Check the result of the first installation directly. A second invocation
    # would take the migration path and could hide a missing fresh-install write.
    cli_source = (checkout / "src/litereality_agent/cli.py").read_text(encoding="utf-8")
    assert 'getattr(args, "chair_qc", False)' in cli_source
    assert '"--chair-qc", dest="chair_qc", action="store_true", default=False,' in cli_source
    provider_clis = (
        checkout / "src/litereality_agent/cli.py",
        checkout / "src/litereality_agent/models/object_generation/generate.py",
        checkout / "src/litereality_agent/pipeline/realism_authoring/author/entrypoint.py",
        checkout / "src/litereality_agent/pipeline/realism_authoring/author/quality.py",
        checkout / "src/litereality_agent/pipeline/realism_authoring/author/materials.py",
    )
    assert all('choices=["claude", "codex", "deepagents"]' in path.read_text(encoding="utf-8")
               for path in provider_clis)
    installed_files = (
        checkout / "src/litereality_agent/pipeline/runner.py",
        checkout / "src/litereality_agent/pipeline/scene_init/ingest/references/fingerprint.py",
        checkout / "src/litereality_agent/pipeline/scene_init/ingest/__init__.py",
    )
    installed_files += (
        checkout / "src/litereality_agent/pipeline/scene_init/ingest/references/chair_clusters.py",
        checkout / "src/litereality_agent/pipeline/scene_init/ingest/references/opening_references.py",
        checkout / "src/litereality_agent/pipeline/scene_init/reconstruct/__init__.py",
    )
    first_install = [path.read_bytes() for path in installed_files]
    install(checkout)  # repeat on the installed pin to verify idempotence before behavior tests
    assert [path.read_bytes() for path in installed_files] == first_install

    for name in list(sys.modules):
        if name == "litereality_agent" or name.startswith("litereality_agent."):
            del sys.modules[name]
    sys.path.insert(0, str(checkout / "src"))

    settings_module = types.ModuleType("litereality_agent.settings")
    settings_module.LiteRealitySettings = _Settings
    settings_module.load_settings = lambda **_kwargs: _Settings()
    sys.modules["litereality_agent.settings"] = settings_module
    open3d = types.ModuleType("open3d")
    open3d.io = SimpleNamespace(read_triangle_mesh=lambda *_args, **_kwargs: None)
    sys.modules["open3d"] = open3d
    # Use real OpenCV in the stage behavior tests; model and unrelated services remain mocked.
    preprocessing = types.ModuleType(
        "litereality_agent.pipeline.scene_init.ingest.preprocessing.vendor.litereality.scene_preprocessing"
    )
    preprocessing.Colors = type("Colors", (), {})
    for name in (
        "prepare_camera_data_for_retrieval", "process_all_folders", "process_object_images",
        "extract_scene_data", "save_scene_data",
    ):
        setattr(preprocessing, name, lambda *_args, **_kwargs: None)
    sys.modules[preprocessing.__name__] = preprocessing
    roomplan = types.ModuleType(
        "litereality_agent.pipeline.scene_init.ingest.preprocessing.vendor.litereality.roomplan"
    )
    for name in (
        "extract_rgbd", "get_object_pose", "get_scene_usda", "get_wall_and_object_floor_files",
        "get_line_segments_and_walls", "get_objects", "get_wall_holes",
    ):
        setattr(roomplan, name, lambda *_args, **_kwargs: None)
    sys.modules[roomplan.__name__] = roomplan
    stages_module = types.ModuleType("litereality_agent.pipeline.stages")
    stages_module.STAGES = ()
    sys.modules["litereality_agent.pipeline.stages"] = stages_module

    from litereality_agent.models import registry
    from litereality_agent.models.trellis import remote_service
    from litereality_agent.models.trellis import modal_service
    from litereality_agent.pipeline.scene_init.reconstruct import flow, service
    cli = importlib.import_module("litereality_agent.cli")

    remote_service.ENV_CONFIG = {}
    modal_service.ENV_CONFIG = {}
    return SimpleNamespace(
        checkout=checkout,
        registry=registry,
        remote=remote_service,
        modal=modal_service,
        flow=flow,
        service=service,
        stage=importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct"),
        cli=cli,
    )


def _valid_glb() -> bytes:
    chunk = b"{}  "
    return struct.pack("<4sII", b"glTF", 2, 20 + len(chunk)) + struct.pack("<II", len(chunk), 0x4E4F534A) + chunk


def _write_spatial_test_shell(context):
    """Write a minimal candidate matching the immutable synthetic RoomPlan source."""
    from unittest.mock import patch

    paths = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    with patch.dict(os.environ, context.environment, clear=True):
        candidate_scan = Path(context.scene_dir).name
        paths.set_scan(candidate_scan)
        candidate = paths.scene_data_dir(candidate_scan) / "layout_shell.json"
    candidate.parent.mkdir(parents=True, exist_ok=True)
    candidate.write_text(json.dumps({
        "objects": {"Table1": {"center": [0, 0, 0], "size": [1, 1, 1], "yaw": 0, "category": "table"}},
        "walls": {}, "openings": {}, "floor_z": 0, "ceiling_z": 2.5,
        "floor": {"verts": [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]]},
    }), encoding="utf-8")
    return candidate


def _install_spatial_test_evidence(context, monkeypatch, upstream, *, stages=("ingest",)):
    """Provide valid source, identity, geometry and stage attestations for runner tests."""
    import pickle

    root = Path(__file__).resolve().parents[1]
    source = context.capture_dir / "synthetic-roomplan-source"
    source.mkdir(parents=True, exist_ok=True)
    uid = "F9D740F5-2A86-4F5A-9FEB-85763749ECAF"  # stable Table1 mapping in the fixture
    room = {
        "objects": [{"identifier": uid, "category": {"table": {}}, "dimensions": [1, 1, 1],
                     "transform": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]}],
        "walls": [], "doors": [], "windows": [], "openings": [],
        "floors": [{"identifier": "synthetic-floor", "category": {"floor": {}},
                    "dimensions": [2, 0.1, 2],
                    "transform": [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]}],
        "ceiling_elevation": 2.5,
        "floor_polygon": [[-1, -1], [1, -1], [1, 1], [-1, 1]],
    }
    (source / "room.json").write_text(json.dumps(room), encoding="utf-8")
    monkeypatch.setenv("LR_SPATIAL_FIDELITY_ROOT", str(root))
    monkeypatch.setenv("LR_SPATIAL_SOURCE_DIR", str(source))
    monkeypatch.delenv("LR_SPATIAL_EVIDENCE_DIR", raising=False)
    _write_spatial_test_shell(context)
    from spatial_fidelity import pipeline as spatial_pipeline
    scene_data = spatial_pipeline._layout_scene_data(Path(context.scene_dir))
    for name in ("objects.extracted.pkl", "objects.pre_layout.pkl", "objects.pkl"):
        path = scene_data / name
        if not path.exists():
            path.write_bytes(pickle.dumps([]))
    for name in ("layout_baseline.json", "layout_validation.json"):
        path = scene_data / name
        if not path.exists():
            path.write_text("{}\n", encoding="utf-8")
    (scene_data / "layout_report.json").write_text(json.dumps({"agent_calls": 0}), encoding="utf-8")
    monkeypatch.setattr(spatial_pipeline, "_upstream_layout_checkpoint_current", lambda _path: True)
    monkeypatch.setattr(spatial_pipeline, "_inspect_upstream_layout", lambda _path: {"passed": True})
    from spatial_fidelity.pipeline import validate_checkpoint, checkpoint_current
    ordered_stages = ("ingest", *tuple(stage for stage in stages if stage != "ingest"))
    for stage in ordered_stages:
        record = validate_checkpoint(context, stage)
        assert record["passed"], record
        assert checkpoint_current(context, stage)


def _mock_api(monkeypatch, remote_module, *, failed=False):
    calls = []

    class Response:
        def __init__(self, status, content, content_type="application/json"):
            self.status_code = status
            self.content = content
            self.headers = {"Content-Type": content_type}

        def json(self):
            return json.loads(self.content)

        def iter_content(self, chunk_size):
            yield self.content

        def close(self):
            pass

    def request(_session, method, url, **kwargs):
        calls.append((method, url, kwargs))
        if method == "POST":
            return Response(202, b'{"id":"job-1","status":"queued"}')
        if url.endswith("result.glb"):
            return Response(200, _valid_glb(), "model/gltf-binary")
        status = "failed" if failed else "done"
        return Response(200, json.dumps({"status": status, "error": "upstream failure"}).encode())

    monkeypatch.setattr(remote_module.requests.Session, "request", request)
    return calls


def test_real_registry_selects_all_trellis_backends_without_eager_credentials(monkeypatch, upstream):
    settings = _Settings(
        modal_token_id="configured-modal-id",
        modal_token_secret="configured-modal-secret",
        trellis_python=Path(sys.executable),
    )
    monkeypatch.setenv("TRELLIS_BACKEND", "modal")
    service = upstream.registry.gen3d_from_settings(settings)
    assert service.name == "trellis-router"
    assert service.backend == "modal"
    monkeypatch.setenv("TRELLIS_BACKEND", "university")
    assert upstream.registry.gen3d_from_settings(settings).backend == "university"
    monkeypatch.setenv("TRELLIS_BACKEND", "auto")
    assert upstream.registry.gen3d_from_settings(settings).backend == "auto"


def test_real_reconstruction_service_rejects_alternative_injected_provider(upstream):
    with pytest.raises(TypeError, match="backend router"):
        upstream.service.set_service(object())


def test_real_reconstruction_flow_uses_remote_even_with_local_interpreter_and_propagates_failure(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "fast")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    image = tmp_path / "reference.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nreference")
    monkeypatch.setattr(upstream.flow, "collect_references", lambda _scan: [("ChairCluster0", image)])
    monkeypatch.setattr(upstream.flow.config, "set_scan", lambda _scan: None)
    recon_dir = tmp_path / "reconstructed_objs"
    monkeypatch.setattr(upstream.flow.config, "reconstruct_dir", lambda _scan: recon_dir)
    monkeypatch.setattr(upstream.flow, "_run", lambda *_a, **_kw: pytest.fail("local launcher was invoked"))
    upstream.service._SERVICE = None
    calls = _mock_api(monkeypatch, upstream.remote)
    result = upstream.flow.run_for_scan("scan-a", python=sys.executable)
    assert result["backend"] == "trellis-router"
    assert result["python"] is None
    assert len([call for call in calls if call[0] == "POST"]) == 1
    assert calls[0][2]["data"]["pipeline_type"] == "512"
    assert "chair_repair" not in json.loads(
        (recon_dir / "ChairCluster0.trellis.json").read_text(encoding="utf-8")
    )

    upstream.service._SERVICE = None
    monkeypatch.setattr(upstream.flow.config, "reconstruct_dir", lambda _scan: tmp_path / "failed-reconstruct")
    _mock_api(monkeypatch, upstream.remote, failed=True)
    with pytest.raises(RuntimeError, match="job failed"):
        upstream.flow.run_for_scan("scan-a", python=sys.executable)


def test_real_chair_repair_uses_remote_mode_seed_reference_and_validates_options(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "fast")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    monkeypatch.setattr(upstream.service, "_SERVICE", None)
    fake_refs = tmp_path / "refs"
    fake_refs.mkdir()
    first = fake_refs / "reference-one.png"
    second = fake_refs / "reference-two.png"
    first.write_bytes(b"\x89PNG\r\n\x1a\none")
    second.write_bytes(b"\x89PNG\r\n\x1a\ntwo")
    out = tmp_path / "Chair0.glb"

    references = types.ModuleType("litereality_agent.pipeline.scene_init.ingest.references")
    references.chair_clusters = SimpleNamespace()
    monkeypatch.setitem(sys.modules, references.__name__, references)
    checks = types.ModuleType("litereality_agent.pipeline.scene_init.reconstruct.mesh_qc.checks")
    monkeypatch.setitem(sys.modules, checks.__name__, checks)
    chair = importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct.mesh_qc.chair_repair")

    calls = _mock_api(monkeypatch, upstream.remote)
    assert chair._trellis_one("scan-a", first, out, python=sys.executable, seed=7, decimation=50000) == 0
    assert chair._trellis_one("scan-a", second, out, python=None, seed=8, decimation=50000) == 0
    posts = [call for call in calls if call[0] == "POST"]
    assert len(posts) == 2
    assert [call[2]["data"]["seed"] for call in posts] == ["7", "8"]
    assert all(call[2]["data"]["pipeline_type"] == "512" for call in posts)
    assert [call[2]["files"]["image"][1] for call in posts] == [first.read_bytes(), second.read_bytes()]

    with pytest.raises(RuntimeError, match="export settings"):
        chair._trellis_one("scan-a", first, out, python=None, seed=8, decimation=123)
    assert len([call for call in calls if call[0] == "POST"]) == 2


def test_real_standalone_generate_3d_uses_university_registry(monkeypatch, tmp_path, upstream):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    image = tmp_path / "object.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nobject")
    calls = _mock_api(monkeypatch, upstream.remote)
    cli = importlib.import_module("litereality_agent.cli")
    rc = cli._generate_3d(SimpleNamespace(image=str(image), out=str(tmp_path / "object.glb"), seed=99, simplify=0.95))
    assert rc == 0
    post = next(call for call in calls if call[0] == "POST")
    assert post[2]["data"]["seed"] == "99"
    assert post[2]["data"]["pipeline_type"] == "1024_cascade"


def test_real_pipeline_runner_invalidates_fast_mode_and_preserves_downstream_invalidation(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {"TRELLIS_MODE": "normal"})
    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.result import StageResult, StageStatus
    from litereality_agent.pipeline.runner import PipelineRunner
    from litereality_agent.pipeline.stage import Stage

    scene = tmp_path / "scan-a"
    context = RunContext(
        scan="scan-a", capture_dir=tmp_path, scene_dir=scene, output_root=tmp_path,
        repo_root=tmp_path, settings=_Settings(),
    )
    _install_spatial_test_evidence(context, monkeypatch, upstream, stages=("reconstruct",))
    helper = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    from unittest.mock import patch

    with patch.dict(os.environ, context.environment, clear=True):
        helper.set_scan(context.scan)
        routing = helper.work_root() / "routing" / "routing_manifest.json"
        routing.parent.mkdir(parents=True)
        routing.write_text(json.dumps({"scans": {context.scan: [{"name": "Chair0", "route": "trellis"}]}}))
        refs_dir = helper.object_refs_root() / context.scan / "Chair0"
        refs_dir.mkdir(parents=True)
    image = refs_dir / "reference_1024.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nreference")
    root = context.object_root / "reconstructed_objs"
    root.mkdir(parents=True)
    output = root / "Chair0.glb"
    output.write_bytes(_valid_glb())
    fast = upstream.remote.RemoteTrellisService()
    fast.mode = "fast"
    fast.pipeline_type = "512"
    metadata = fast._base_metadata("Chair0", upstream.remote._sha256(image.read_bytes()), 42)
    metadata.update(status="done", job_id="fast-job", glb_sha256=upstream.remote._sha256(output.read_bytes()))
    upstream.remote._atomic_json(root / "Chair0.trellis.json", metadata)
    assert upstream.stage.complete(context) is False

    scene.mkdir(parents=True, exist_ok=True)
    state = {
        "version": 1,
        "scan": "scan-a",
        "stages": {
            "reconstruct": {"stage": "reconstruct", "status": "completed", "input_options": {"trellis_mode": "fast"}},
            "author": {"stage": "author", "status": "completed", "input_options": {}},
        },
    }
    context.state_path.parent.mkdir(parents=True, exist_ok=True)
    context.state_path.write_text(json.dumps(state), encoding="utf-8")
    ran = []
    reconstruct = Stage(
        "reconstruct",
        lambda _context, _options: (ran.append(True) or StageResult("reconstruct", StageStatus.COMPLETED)),
        is_complete=upstream.stage.complete,
    )
    author = Stage("author", lambda _context, _options: StageResult("author", StageStatus.COMPLETED))
    result = PipelineRunner((reconstruct, author)).run_stage(context, "reconstruct")
    saved = json.loads(context.state_path.read_text(encoding="utf-8"))
    assert result.status == StageStatus.COMPLETED, result.error
    assert ran == [True]
    assert "author" not in saved["stages"]
    assert saved["stages"]["reconstruct"]["input_options"]["trellis_mode"] == "normal"


def test_real_completion_uses_run_context_and_pinned_path_helpers_in_fresh_context(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    layout_stage = importlib.import_module("litereality_agent.pipeline.scene_init.layout.stage")
    monkeypatch.setattr(layout_stage, "layout_checkpoint_current", lambda _scene: True)
    from litereality_agent.pipeline.context import RunContext

    output_root = tmp_path / "custom-output"
    context = RunContext(
        scan="scan-custom",
        capture_dir=tmp_path / "capture",
        scene_dir=output_root / "scan-custom",
        output_root=output_root,
        repo_root=upstream.checkout,
        settings=_Settings(),
    )
    _install_spatial_test_evidence(context, monkeypatch, upstream, stages=("reconstruct",))
    helper = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    from unittest.mock import patch

    with patch.dict(os.environ, context.environment, clear=True):
        helper.set_scan(context.scan)
        routing = helper.work_root() / "routing" / "routing_manifest.json"
        routing.parent.mkdir(parents=True)
        routing.write_text(json.dumps({"scans": {context.scan: [{"name": "Chair0", "route": "trellis"}]}}))
        refs_dir = helper.object_refs_root() / context.scan / "Chair0"
        refs_dir.mkdir(parents=True)
    reference = refs_dir / "reference_1024.png"
    reference.write_bytes(b"\x89PNG\r\n\x1a\nreference")
    recon_root = context.object_root / "reconstructed_objs"
    recon_root.mkdir(parents=True)
    output = recon_root / "Chair0.glb"
    output.write_bytes(_valid_glb())
    service = upstream.remote.RemoteTrellisService()
    metadata = service._base_metadata("Chair0", upstream.remote._sha256(reference.read_bytes()), 42)
    metadata.update(status="done", job_id="cached-job", glb_sha256=upstream.remote._sha256(output.read_bytes()))
    upstream.remote._atomic_json(recon_root / "Chair0.trellis.json", metadata)

    monkeypatch.setattr(helper, "_CURRENT_SCAN", None)
    monkeypatch.delenv("LITEREALITY_OUTPUT", raising=False)
    monkeypatch.delenv("LITEREALITY_FINAL", raising=False)
    assert upstream.stage.complete(context) is True
    assert helper.current_scan() == context.scan
    with patch.dict(os.environ, context.environment, clear=True):
        assert helper.reconstruct_dir(context.scan) == recon_root

    from litereality_agent.pipeline.result import StageResult, StageStatus
    from litereality_agent.pipeline.runner import PipelineRunner
    from litereality_agent.pipeline.stage import Stage

    executions = []
    reconstruct_stage = Stage(
        "reconstruct",
        lambda _context, _options: (executions.append(True) or StageResult("reconstruct", StageStatus.COMPLETED)),
        is_complete=upstream.stage.complete,
    )
    runner = PipelineRunner((reconstruct_stage,))
    first = runner.run_stage(context, "reconstruct")
    second = runner.run_stage(context, "reconstruct")
    assert first.status == StageStatus.COMPLETED, first.error
    assert second.status == StageStatus.REUSED
    assert executions == [True]


def test_pipeline_scene_and_nested_scene_data_paths_use_canonical_helpers(tmp_path, upstream):
    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.scene_init import paths
    from unittest.mock import patch

    scan = "studio-scan"
    output_root = tmp_path / "arbitrary-output"
    context = RunContext.resolve(scan, output_root=output_root)
    with patch.dict(os.environ, context.environment, clear=True):
        paths.set_scan(scan)
        scene_data = paths.scene_data_dir(scan)
    assert context.scene_dir == output_root / scan
    assert context.state_path == output_root / scan / ".litereality" / "pipeline.json"
    assert scene_data == (
        output_root / scan / "scene_init" / "obj_stage" / "object_init"
        / "input" / "scene_data" / scan
    )


def test_pipeline_runner_persists_scan_run_and_stage_usage_context(monkeypatch, tmp_path, upstream):
    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.result import StageResult, StageStatus
    from litereality_agent.pipeline.runner import PipelineRunner
    from litereality_agent.pipeline.stage import Stage

    monkeypatch.delenv("LR_RUN_ID", raising=False)
    context = RunContext("scan-usage", tmp_path, tmp_path / "scene", tmp_path, tmp_path, _Settings())
    observed = []

    def run(_context, _options):
        observed.append({key: os.environ.get(key) for key in ("LR_RUN_ID", "LR_STAGE_ID", "LITEREALITY_SCAN")})
        return StageResult("reconstruct", StageStatus.COMPLETED)

    stage = Stage("reconstruct", run, is_complete=lambda _context: False)
    runner = PipelineRunner((stage,))
    runner.run_stage(context, "reconstruct")
    saved = json.loads(context.state_path.read_text(encoding="utf-8"))
    assert observed == [{"LR_RUN_ID": saved["run_id"], "LR_STAGE_ID": "reconstruct", "LITEREALITY_SCAN": "scan-usage"}]
    runner.run_stage(context, "reconstruct")
    assert observed[1]["LR_RUN_ID"] == observed[0]["LR_RUN_ID"]


def test_real_completion_rejects_missing_or_corrupt_references_and_assets(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    layout_stage = importlib.import_module("litereality_agent.pipeline.scene_init.layout.stage")
    monkeypatch.setattr(layout_stage, "layout_checkpoint_current", lambda _scene: True)
    from litereality_agent.pipeline.context import RunContext

    output_root = tmp_path / "output"
    context = RunContext("scan-a", tmp_path, output_root / "scan-a", output_root, tmp_path, _Settings())
    helper = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    from unittest.mock import patch

    with patch.dict(os.environ, context.environment, clear=True):
        helper.set_scan(context.scan)
        routing = helper.work_root() / "routing" / "routing_manifest.json"
        routing.parent.mkdir(parents=True)
        routing.write_text(json.dumps({"scans": {context.scan: [{"name": "Chair0", "route": "trellis"}]}}))
        object_dir = helper.object_refs_root() / context.scan / "Chair0"
        object_dir.mkdir(parents=True)
    recon_root = context.object_root / "reconstructed_objs"
    recon_root.mkdir(parents=True)
    output = recon_root / "Chair0.glb"
    output.write_bytes(_valid_glb())
    assert upstream.stage.complete(context) is False  # required reference is absent

    reference = object_dir / "reference_1024.png"
    reference.write_bytes(b"\x89PNG\r\n\x1a\nreference")
    service = upstream.remote.RemoteTrellisService()
    metadata = service._base_metadata("Chair0", upstream.remote._sha256(reference.read_bytes()), 42)
    metadata.update(status="done", job_id="cached-job", glb_sha256=upstream.remote._sha256(output.read_bytes()))
    upstream.remote._atomic_json(recon_root / "Chair0.trellis.json", metadata)
    assert upstream.stage.complete(context) is True
    metadata["seed"] = 7  # stale sidecar values must not define the effective request
    upstream.remote._atomic_json(recon_root / "Chair0.trellis.json", metadata)
    assert upstream.stage.complete(context) is False

    output.write_bytes(b"corrupt")
    assert upstream.stage.complete(context) is False


def test_real_completion_accepts_procedural_only_reconstruction(monkeypatch, tmp_path, upstream):
    layout_stage = importlib.import_module("litereality_agent.pipeline.scene_init.layout.stage")
    monkeypatch.setattr(layout_stage, "layout_checkpoint_current", lambda _scene: True)
    from litereality_agent.pipeline.context import RunContext

    output_root = tmp_path / "output"
    context = RunContext("procedural-scan", tmp_path, output_root / "procedural-scan", output_root, tmp_path, _Settings())
    helper = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    reconstruction = context.object_root / "reconstructed_objs"
    procedural = reconstruction / "Cabinet0"
    procedural.mkdir(parents=True)
    (procedural / "Cabinet0.glb").write_bytes(_valid_glb())
    (procedural / "object.py").write_text("# built", encoding="utf-8")
    (procedural / "object.md").write_text("built", encoding="utf-8")
    previews = procedural / "previews"
    previews.mkdir()
    (previews / "front.png").write_bytes(b"front")
    (previews / "closed.png").write_bytes(b"closed")
    reference = tmp_path / "reference.png"
    reference.write_bytes(b"reference")
    from litereality_agent.models.object_generation.room_twin_checkpoint import publish_checkpoint
    publish_checkpoint(procedural, reference)
    with __import__("unittest.mock", fromlist=["patch"]).patch.dict(os.environ, context.environment, clear=True):
        helper.set_scan(context.scan)
        routing = helper.work_root() / "routing" / "routing_manifest.json"
        routing.parent.mkdir(parents=True)
        routing.write_text(json.dumps({"scans": {context.scan: [{"name": "Cabinet0", "route": "procedural",
                                                                  "reference": str(reference)}]}}))
    # There is no TRELLIS workload; the procedural GLB plus its source sentinels are complete.
    assert upstream.stage.complete(context) is True


def test_real_completion_checks_mixed_routes_using_upstream_asset_helpers(monkeypatch, tmp_path, upstream):
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    layout_stage = importlib.import_module("litereality_agent.pipeline.scene_init.layout.stage")
    monkeypatch.setattr(layout_stage, "layout_checkpoint_current", lambda _scene: True)
    from litereality_agent.pipeline.context import RunContext
    from unittest.mock import patch

    output_root = tmp_path / "custom-output"
    context = RunContext("mixed-scan", tmp_path / "capture", output_root / "mixed-scan", output_root, tmp_path, _Settings())
    helper = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    with patch.dict(os.environ, context.environment, clear=True):
        helper.set_scan(context.scan)
        routing = helper.work_root() / "routing" / "routing_manifest.json"
        routing.parent.mkdir(parents=True)
        routing.write_text(json.dumps({"scans": {context.scan: [
            {"name": "ChairCluster0", "route": "trellis"},
            {"name": "Cabinet0", "route": "procedural", "reference": str(tmp_path / "procedural-reference.png")},
        ]}}), encoding="utf-8")
        chair_refs = helper.chair_clusters_root() / context.scan / "references"
        chair_refs.mkdir(parents=True)
        reference = chair_refs / "ChairCluster0.png"
        reference.write_bytes(b"\x89PNG\r\n\x1a\nchair")
        data = helper.work_root() / "input" / "scene_data" / context.scan
        data.mkdir(parents=True, exist_ok=True)
        (data / "wall_holes.pkl").write_bytes(b"synthetic opening dimensions")
        opening_refs = helper.opening_refs_root() / context.scan / "Door0"
        opening_refs.mkdir(parents=True)
        (opening_refs / "reference_1024.png").write_bytes(b"\x89PNG\r\n\x1a\nopening")
    recon = context.object_root / "reconstructed_objs"
    recon.mkdir(parents=True)
    assert upstream.stage.complete(context) is False  # required TRELLIS GLB/metadata are missing

    procedural = recon / "Cabinet0"
    procedural.mkdir()
    (procedural / "Cabinet0.glb").write_bytes(_valid_glb())
    (procedural / "object.py").write_text("# built", encoding="utf-8")
    (procedural / "object.md").write_text("built", encoding="utf-8")
    previews = procedural / "previews"
    previews.mkdir()
    (previews / "front.png").write_bytes(b"front")
    (previews / "closed.png").write_bytes(b"closed")
    procedural_reference = tmp_path / "procedural-reference.png"
    procedural_reference.write_bytes(b"reference")
    from litereality_agent.models.object_generation.room_twin_checkpoint import publish_checkpoint
    publish_checkpoint(procedural, procedural_reference)
    assert upstream.stage.complete(context) is False  # required opening is missing
    opening = recon / "Door0"
    opening.mkdir()
    (opening / "Door0.glb").write_bytes(_valid_glb())
    (opening / "object.py").write_text("# built", encoding="utf-8")
    (opening / "object.md").write_text("built", encoding="utf-8")
    opening_previews = opening / "previews"
    opening_previews.mkdir()
    (opening_previews / "front.png").write_bytes(b"front")
    (opening_previews / "closed.png").write_bytes(b"closed")
    publish_checkpoint(opening, opening_refs / "reference_1024.png")
    assert upstream.stage.complete(context) is False  # required TRELLIS asset is still missing

    chair_glb = recon / "ChairCluster0.glb"
    chair_glb.write_bytes(_valid_glb())
    service = upstream.remote.RemoteTrellisService()
    metadata = service._base_metadata("ChairCluster0", upstream.remote._sha256(reference.read_bytes()), 42)
    metadata.update(status="done", job_id="mixed-cache", glb_sha256=upstream.remote._sha256(chair_glb.read_bytes()))
    upstream.remote._atomic_json(recon / "ChairCluster0.trellis.json", metadata)
    assert upstream.stage.complete(context) is True

    (procedural / "Cabinet0.glb").unlink()
    assert upstream.stage.complete(context) is False  # the required procedural object is missing
    (procedural / "Cabinet0.glb").write_bytes(_valid_glb())
    assert upstream.stage.complete(context) is True

    (procedural / "object.md").unlink()
    assert upstream.stage.complete(context) is False  # procedural builder's own completion sentinel
    (procedural / "object.md").write_text("built", encoding="utf-8")
    assert upstream.stage.complete(context) is True
    (opening / "Door0.glb").unlink()
    assert upstream.stage.complete(context) is False
    (opening / "Door0.glb").write_bytes(_valid_glb())
    assert upstream.stage.complete(context) is True

    chair_glb.write_bytes(b"corrupt")
    assert upstream.stage.complete(context) is False
    chair_glb.write_bytes(_valid_glb())
    reference.unlink()
    assert upstream.stage.complete(context) is False


def test_chair_repair_is_gated_and_ordinary_chair_generation_stays_available(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "fast")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    monkeypatch.setattr(upstream.service, "_SERVICE", None)
    import importlib

    chair = importlib.import_module("litereality_agent.pipeline.scene_init.reconstruct.mesh_qc.chair_repair")
    with pytest.raises(RuntimeError, match="temporarily unsupported in this PoC"):
        chair.repair_scan("scan-a")
    with pytest.raises(RuntimeError, match="temporarily unsupported in this PoC"):
        upstream.registry.gen3d_from_settings().reconstruct(
            [tmp_path / "unused.png"], out_dir=str(tmp_path / "disabled"),
            asset_id="ChairCluster0", seed=43, chair_repair=True,
        )

    image = tmp_path / "chair.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nordinary chair")
    calls = _mock_api(monkeypatch, upstream.remote)
    output = upstream.registry.gen3d_from_settings().reconstruct(
        [image], out_dir=str(tmp_path / "out"), asset_id="ChairCluster0", seed=42
    )
    assert Path(output).is_file()
    assert len([call for call in calls if call[0] == "POST"]) == 1
    metadata = json.loads((tmp_path / "out" / "ChairCluster0.trellis.json").read_text())
    assert "chair_repair" not in metadata


def test_explicit_chair_qc_flag_fails_before_pipeline_execution(monkeypatch, tmp_path, upstream, capsys):
    flow = importlib.import_module("litereality_agent.pipeline.scene_init.flow")
    monkeypatch.setattr(flow, "process_scan", lambda *_args: pytest.fail("pipeline ran before rejection"))
    with pytest.raises(SystemExit) as error:
        flow.main(["--scan", str(tmp_path), "--chair-qc"])
    assert error.value.code == 2
    assert "chair repair is temporarily unsupported in this PoC" in capsys.readouterr().err


def test_public_chair_qc_request_reaches_clear_reconstruction_cli_rejection(
    monkeypatch, tmp_path, upstream, capsys
):
    from litereality_agent.pipeline.context import RunContext
    scene_cli_flow = importlib.import_module("litereality_agent.pipeline.scene_init.flow")

    captured = {}

    class Runner:
        def run(self, _context, **kwargs):
            captured.update(kwargs)
            return []

    monkeypatch.setattr(upstream.cli, "PipelineRunner", Runner)
    monkeypatch.setattr(upstream.cli, "_context", lambda _args: object())
    monkeypatch.setattr(
        upstream.cli,
        "_live_viewer",
        lambda _args, _context: nullcontext(lambda _note: None),
    )
    monkeypatch.setattr(upstream.cli, "_print_results", lambda _results: 0)
    args = upstream.cli._parser().parse_args(["run", "scan-a", "--chair-qc"])
    assert args.handler(args) == 0
    assert captured["options"]["reconstruct"] == {"chair_qc": True}

    context = RunContext(
        "scan-a", tmp_path, tmp_path / "scene", tmp_path, tmp_path,
        SimpleNamespace(procedural_model="test-model"),
    )
    monkeypatch.setattr(
        upstream.stage,
        "run_module",
        lambda _context, _module, stage_args, **_kwargs: scene_cli_flow.main(
            [str(value) for value in stage_args]
        ),
    )
    with pytest.raises(SystemExit) as error:
        upstream.stage.run(context, captured["options"]["reconstruct"])
    assert error.value.code == 2
    assert "chair repair is temporarily unsupported in this PoC" in capsys.readouterr().err


@pytest.mark.parametrize("flags", [[], ["--no-chair-qc"]], ids=["default", "explicitly-disabled"])
def test_public_pipeline_cli_propagates_chair_qc_disabled_by_default(
    monkeypatch, upstream, flags
):
    captured = {}

    class Runner:
        def run(self, _context, **kwargs):
            captured.update(kwargs)
            return []

    monkeypatch.setattr(upstream.cli, "PipelineRunner", Runner)
    monkeypatch.setattr(upstream.cli, "_context", lambda _args: object())
    monkeypatch.setattr(
        upstream.cli,
        "_live_viewer",
        lambda _args, _context: nullcontext(lambda _note: None),
    )
    monkeypatch.setattr(upstream.cli, "_print_results", lambda _results: 0)

    args = upstream.cli._parser().parse_args(["run", "scan-a", *flags])
    assert args.handler(args) == 0
    assert captured["options"]["reconstruct"] == {"chair_qc": False}


def test_installer_repairs_older_install_missing_public_cli_defaults(
    monkeypatch, upstream, capsys
):
    cli_path = upstream.checkout / "src/litereality_agent/cli.py"
    installed = cli_path.read_text(encoding="utf-8")
    legacy = installed.replace(
        'getattr(args, "chair_qc", False)', 'getattr(args, "chair_qc", True)'
    ).replace(
        '"--chair-qc", dest="chair_qc", action="store_true", default=False,\n'
        '        help="unsupported in this PoC; requesting automatic chair repair fails clearly",',
        '"--chair-qc", dest="chair_qc", action="store_true", default=True,\n'
        '        help="QC generated chair meshes and regenerate the ones that fail (default)",',
    )
    assert legacy != installed
    cli_path.write_text(legacy, encoding="utf-8")
    try:
        installer_module = importlib.import_module("install_upstream")
        monkeypatch.setattr(
            installer_module.subprocess,
            "run",
            lambda *_args, **_kwargs: SimpleNamespace(stdout=PIN + "\n"),
        )
        install(upstream.checkout)
        assert "Updated LiteReality-Agent CLI defaults" in capsys.readouterr().out
        corrected = cli_path.read_text(encoding="utf-8")
        assert 'getattr(args, "chair_qc", False)' in corrected
        assert '"--chair-qc", dest="chair_qc", action="store_true", default=False,' in corrected
    finally:
        cli_path.write_text(installed, encoding="utf-8")


def test_supported_reconstruction_stage_does_not_enable_chair_qc(monkeypatch, tmp_path, upstream):
    from litereality_agent.pipeline.context import RunContext

    context = RunContext(
        "scan-a", tmp_path, tmp_path / "scene", tmp_path, tmp_path,
        SimpleNamespace(procedural_model="test-model"),
    )
    captured = {}

    def run_module(_context, module, args, **_kwargs):
        captured["module"] = module
        captured["args"] = args
        return 0, ""

    monkeypatch.setattr(upstream.stage, "run_module", run_module)
    result = upstream.stage.run(context, {})
    assert result.status == "completed"
    assert "--chair-qc" not in captured["args"]
    assert "--full" not in captured["args"]


def test_pending_legacy_repair_job_is_preserved_for_manual_recovery(monkeypatch, tmp_path, upstream):
    monkeypatch.setenv("TRELLIS_API_KEY", "integration-test-key")
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.setattr(upstream.remote, "ENV_CONFIG", {})
    image = tmp_path / "reference.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nreference")
    out = tmp_path / "out"
    out.mkdir()
    sidecar = out / "ChairCluster0.trellis.json"
    service = upstream.remote.RemoteTrellisService()
    metadata = service._base_metadata("ChairCluster0", upstream.remote._sha256(image.read_bytes()), 43)
    metadata.update(status="running", job_id="legacy-repair-job", chair_repair=True)
    upstream.remote._atomic_json(sidecar, metadata)
    before = sidecar.read_bytes()
    calls = _mock_api(monkeypatch, upstream.remote)

    with pytest.raises(upstream.remote.TrellisError, match="legacy chair-repair job is pending"):
        service.reconstruct([image], out_dir=str(out), asset_id="ChairCluster0", seed=42)
    assert sidecar.read_bytes() == before
    assert [call for call in calls if call[0] == "POST"] == []

def test_installed_upstream_contains_no_reachable_legacy_launcher_fallback(upstream):
    source = (upstream.checkout / "src/litereality_agent/pipeline/scene_init/reconstruct/flow.py").read_text(encoding="utf-8")
    assert 'raise RuntimeError("The university TRELLIS API is required; local TRELLIS fallback is disabled.")' in source
    assert "if not reconstructor.using_service() and python is None" not in source


def _actual_settings(upstream, tmp_path, monkeypatch):
    settings_path = upstream.checkout / "src/litereality_agent/settings.py"
    spec = importlib.util.spec_from_file_location("pinned_litereality_settings", settings_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    (tmp_path / "models.env").write_text(
        "LR_DINO_BACKEND=auto\nLR_DINO_MODEL=from-models\n", encoding="utf-8"
    )
    (tmp_path / ".env").write_text(
        "LR_DINO_BACKEND=modal\nLR_DINO_MODEL=from-dotenv\nLR_DINO_USAGE_LOG=dotenv.jsonl\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("LR_DINO_BACKEND", "cpu")
    monkeypatch.setenv("LR_DINO_MODEL", "process-detector")
    monkeypatch.setenv("LR_DINO_EMBED_MODEL", "process-embedder")
    monkeypatch.setenv("LR_DINO_PYTHON", sys.executable)
    monkeypatch.setenv("LR_DINO_CPU_THREADS", "4")
    monkeypatch.setenv("LR_DINO_USAGE_LOG", str(tmp_path / "usage.jsonl"))
    return module.LiteRealitySettings.load(root=tmp_path)


def test_real_settings_precedence_and_usage_log_reach_run_context(
    monkeypatch, tmp_path, upstream
):
    settings = _actual_settings(upstream, tmp_path, monkeypatch)
    assert settings.dino_backend == "cpu"  # process env > checkout .env > models.env
    assert settings.dino_model == "process-detector"
    assert settings.dino_embed_model == "process-embedder"
    assert settings.as_environment()["LR_DINO_USAGE_LOG"] == str(tmp_path / "usage.jsonl")
    assert settings.as_environment()["LR_DINO_CPU_THREADS"] == "4"

    from litereality_agent.pipeline.context import RunContext

    context = RunContext(
        "scan-a", tmp_path, tmp_path / "scene", tmp_path, upstream.checkout, settings
    )
    assert context.environment["LR_DINO_USAGE_LOG"] == str(tmp_path / "usage.jsonl")
    assert context.environment["LR_DINO_BACKEND"] == "cpu"
    assert context.environment["LR_DINO_MODEL"] == "process-detector"
    assert context.environment["LR_DINO_EMBED_MODEL"] == "process-embedder"


@pytest.mark.parametrize("value", ["0", "-2", "bad"])
def test_real_settings_reject_invalid_cpu_thread_counts(monkeypatch, tmp_path, upstream, value):
    _actual_settings(upstream, tmp_path, monkeypatch)
    monkeypatch.setenv("LR_DINO_CPU_THREADS", value)
    settings_path = upstream.checkout / "src/litereality_agent/settings.py"
    spec = importlib.util.spec_from_file_location("pinned_settings_invalid", settings_path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    with pytest.raises(Exception):
        module.LiteRealitySettings.load(root=tmp_path)


def test_real_cpu_registry_precedes_modal_and_forces_cpu_with_gpu_available(
    monkeypatch, tmp_path, upstream
):
    from litereality_agent.models import device
    from litereality_agent.models.registry import detection_from_settings

    settings = _actual_settings(upstream, tmp_path, monkeypatch)
    from pydantic import SecretStr

    settings.modal_token_id = SecretStr("configured-id")
    settings.modal_token_secret = SecretStr("configured-secret")
    settings.modal_profile = "configured-profile"
    service = detection_from_settings(settings)
    assert service.force_cpu is True
    assert service.model_id == "process-detector"
    assert service.embed_model_id == "process-embedder"
    assert service.cpu_threads == 4

    torch = types.ModuleType("torch")
    torch.cuda = SimpleNamespace(is_available=lambda: True)
    torch.backends = SimpleNamespace(mps=SimpleNamespace(is_available=lambda: True, is_built=lambda: True))
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setenv("LR_DINO_FORCE_CPU", "1")
    assert device.pick_device() == "cpu"

    settings.dino_backend = "modal"
    modal = detection_from_settings(settings)
    assert modal.name == "dino-modal"
    settings.dino_backend = "local"
    local = detection_from_settings(settings)
    assert local.require_cuda is True and local.force_cpu is False
    settings.dino_backend = "auto"
    automatic_modal = detection_from_settings(settings)
    assert automatic_modal.name == "dino-modal"
    settings.modal_token_id = None
    settings.modal_token_secret = None
    settings.modal_profile = None
    automatic_local = detection_from_settings(settings)
    assert automatic_local.require_cuda is False


def test_actual_chair_and_opening_paths_propagate_cpu_failures_but_keep_empty_results(
    monkeypatch, tmp_path, upstream
):
    monkeypatch.setenv("LR_DINO_BACKEND", "cpu")
    references = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.references.chair_clusters"
    )
    detector = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.detect.detector"
    )
    monkeypatch.setattr(detector, "embed_available", lambda: False)
    assert references.dino_features([[]]) is None  # genuine no-chair workload
    monkeypatch.setattr(detector, "embed_available", lambda: True)
    monkeypatch.setattr(detector, "embed", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("worker failed")))
    with pytest.raises(RuntimeError, match="Explicit CPU DINOv2 embedding failed"):
        references.dino_features([[tmp_path / "chair.jpg"]])

    openings = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.references.opening_references"
    )
    from PIL import Image

    image = tmp_path / "opening.png"
    Image.new("RGB", (32, 32), "white").save(image)
    monkeypatch.setattr(detector, "detect", lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("worker failed")))
    with pytest.raises(RuntimeError, match="Explicit CPU GroundingDINO opening refinement failed"):
        openings.refine_box_with_dino(
            {"type": "door"}, {"path": image, "box": [0, 0, 20, 20]}, "door ."
        )
    monkeypatch.setattr(detector, "detect", lambda *_a, **_kw: [])
    assert openings.refine_box_with_dino(
        {"type": "door"}, {"path": image, "box": [0, 0, 20, 20]}, "door ."
    ) is False  # successful no-detection stays a legitimate empty result

    monkeypatch.setenv("LR_DINO_BACKEND", "modal")
    assert references.dino_features([[tmp_path / "chair.jpg"]]) is None
    assert openings.refine_box_with_dino(
        {"type": "door"}, {"path": image, "box": [0, 0, 20, 20]}, "door ."
    ) is False


def test_cpu_failure_reaches_real_ingest_stage_failure_boundary(monkeypatch, tmp_path, upstream):
    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.result import StageStatus
    from litereality_agent.pipeline.runner import PipelineRunner
    from litereality_agent.pipeline.stage import Stage
    from litereality_agent.pipeline.scene_init import ingest

    monkeypatch.setenv("LR_DINO_BACKEND", "cpu")
    references = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.references.chair_clusters"
    )
    detector = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.detect.detector"
    )
    monkeypatch.setattr(detector, "embed_available", lambda: True)
    monkeypatch.setattr(
        detector, "embed",
        lambda *_a, **_kw: (_ for _ in ()).throw(RuntimeError("injected worker failure")),
    )

    def stage_subprocess(_context, _module, _args, **_kwargs):
        references.dino_features([[tmp_path / "chair.jpg"]])

    monkeypatch.setattr(ingest, "run_module", stage_subprocess)
    context = RunContext(
        "scan-failed", tmp_path, tmp_path / "scene", tmp_path, tmp_path,
        _Settings(dino_backend="cpu"),
    )
    result = PipelineRunner((Stage("ingest", ingest.run),)).run_stage(
        context, "ingest", options={"use_dino": True}
    )
    assert result.status == StageStatus.FAILED
    assert "Explicit CPU DINOv2 embedding failed" in result.error


def test_actual_bbox_refinement_and_chair_grouping_use_cpu_registry_worker(
    monkeypatch, tmp_path, upstream
):
    from PIL import Image

    from litereality_agent.models import registry
    from litereality_agent.models.grounding_dino import service as service_module
    from litereality_agent.pipeline.scene_init import paths as config

    settings = _Settings(
        dino_backend="cpu", dino_model="detector-id", dino_embed_model="embedder-id",
        dino_python=Path(sys.executable), dino_cpu_threads=2,
        modal_token_id="configured-modal-id", modal_token_secret="configured-modal-secret",
    )
    child = '''import json, sys
for line in sys.stdin:
    req = json.loads(line)
    op = req.get("op")
    result = {"ok": True, "device": "cpu", "cuda": False}
    if op == "detect":
        result["detections"] = [{"label": "chair", "box": [5, 5, 25, 25], "score": 0.95}]
    if op == "embed":
        result["embeddings"] = [[1.0] + [0.0] * 383 for _ in req["image_paths"]]
    print(json.dumps(result), flush=True)
'''
    real_service = service_module.DinoSubprocessService
    monkeypatch.setattr(
        service_module,
        "DinoSubprocessService",
        lambda **kwargs: real_service(
            **kwargs, command=[sys.executable, "-u", "-c", child]
        ),
    )
    service = registry.detection_from_settings(settings)
    assert service.force_cpu and service.embed_model_id == "embedder-id"
    detector = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.detect.detector"
    )
    monkeypatch.setattr(detector, "_SERVICE", service)

    full_image = tmp_path / "frame.jpg"
    Image.new("RGB", (32, 32), "white").save(full_image)
    obj_dir = tmp_path / "parsed" / "Cabinet0"
    camera = obj_dir / "camera"
    camera.mkdir(parents=True)
    crop = obj_dir / "frame_0001_ranking_0.jpg"
    Image.new("RGB", (20, 20), "gray").save(crop)
    (camera / "frame_0001_ranking_0.json").write_text(json.dumps({
        "original_image_path": str(full_image),
        "resized_bbox": [0, 0, 20, 20],
    }), encoding="utf-8")
    bbox = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.detect.bbox_polish"
    )
    polished = bbox.polish_object(obj_dir)
    assert polished["refined"] == 1
    assert json.loads((camera / "frame_0001_ranking_0.json").read_text())["dino_refined"] is True

    openings = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.references.opening_references"
    )
    candidate = {"path": full_image, "box": [0, 0, 20, 20]}
    assert openings.refine_box_with_dino({"type": "door"}, candidate, "door .") is True
    assert candidate["dino_iou"] > 0.2

    parsed = tmp_path / "parsed-chairs"
    chair_dir = parsed / "Chair0"
    chair_dir.mkdir(parents=True)
    chair_image = chair_dir / "frame_0001_ranking_0.jpg"
    Image.new("RGB", (64, 64), "white").save(chair_image)
    scene_data = tmp_path / "scene-data"
    scene_data.mkdir()
    import pickle

    (scene_data / "objects.pkl").write_bytes(pickle.dumps([
        {"mesh_id": "Chair0", "bbox": [0.5, 0.5, 0.8], "position": [0, 0, 0]}
    ]))
    monkeypatch.setattr(config, "parsed_images_dir", lambda _scan: parsed)
    monkeypatch.setattr(config, "scene_data_dir", lambda _scan: scene_data)
    clusters = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.references.chair_clusters"
    )
    monkeypatch.setattr(clusters, "USE_JUDGE", False)
    result = clusters.cluster_scan("scan-a", tmp_path / "out", use_dino=True)
    assert result["chair_count"] == 1
    assert result["clusters"][0]["members"] == ["Chair0"]
    service.close()


def test_cpu_worker_usage_records_success_startup_and_rpc_failures(monkeypatch, tmp_path, upstream):
    from litereality_agent.models.grounding_dino.service import DinoSubprocessService

    usage = tmp_path / "usage.jsonl"
    monkeypatch.setenv("LR_DINO_USAGE_LOG", str(usage))
    child = '''import json, sys
for line in sys.stdin:
    req = json.loads(line)
    op = req.get("op")
    result = {"ok": True, "device": "cpu", "cuda": False}
    if op == "detect": result["detections"] = []
    if op == "embed": result["embeddings"] = [[1.0] + [0.0] * 383 for _ in req["image_paths"]]
    print(json.dumps(result), flush=True)
'''
    service = DinoSubprocessService(
        python=sys.executable,
        command=[sys.executable, "-u", "-c", child],
        model_id="detector-id",
        embed_model_id="embedder-id",
        force_cpu=True,
        cpu_threads=2,
    )
    assert service.detect("unused.png", "chair .") == []
    pid = service._proc.pid
    assert service.embed(["unused.png"])[0][0] == 1.0
    assert service.detect("unused.png", "chair .") == []
    assert service._proc.pid == pid  # one persistent worker serves both models
    service.close()
    assert service.detect("unused.png", "chair .") == []
    service.close()

    class BrokenStartup(DinoSubprocessService):
        def _ensure(self):
            raise RuntimeError("injected worker startup failure")

    broken = BrokenStartup(python=sys.executable, force_cpu=True, model_id="detector-id")
    with pytest.raises(RuntimeError, match="injected worker startup failure"):
        broken.detect("unused.png", "chair .")

    invalid = DinoSubprocessService(python="relative-python", force_cpu=True, model_id="detector-id")
    with pytest.raises(RuntimeError, match="must be an absolute interpreter path"):
        invalid.detect("unused.png", "chair .")

    model_failure = '''import json, sys
for line in sys.stdin:
    json.loads(line)
    print(json.dumps({"ok": False, "error": "injected model initialization failure"}), flush=True)
'''
    failed_start = DinoSubprocessService(
        python=sys.executable,
        command=[sys.executable, "-u", "-c", model_failure],
        force_cpu=True,
        model_id="detector-id",
    )
    with pytest.raises(RuntimeError, match="worker failed to start"):
        failed_start.detect("unused.png", "chair .")

    fail_rpc = '''import json, sys
for line in sys.stdin:
    req = json.loads(line)
    result = {"ok": True, "device": "cpu", "cuda": False}
    if req.get("op") == "detect": result = {"ok": False, "error": "injected RPC failure"}
    print(json.dumps(result), flush=True)
'''
    rpc = DinoSubprocessService(
        python=sys.executable, command=[sys.executable, "-u", "-c", fail_rpc], force_cpu=True
    )
    with pytest.raises(RuntimeError, match="injected RPC failure"):
        rpc.detect("unused.png", "chair .")
    rpc.close()

    records = [json.loads(line) for line in usage.read_text(encoding="utf-8").splitlines()]
    assert [r["operation"] for r in records] == [
        "detection", "embedding", "detection", "detection",
        "detection", "detection", "detection", "detection",
    ]
    assert [r["cold"] for r in records[:4]] == [True, True, False, True]
    assert all(r["backend"] == "cpu" and r["success"] is True for r in records[:4])
    assert records[1]["model_id"] == "embedder-id"
    assert all(r["success"] is False for r in records[4:])
    assert all(r["elapsed_request_seconds"] >= 0 for r in records)
    assert all(r["started_at"].endswith("+00:00") and r["ended_at"].endswith("+00:00") for r in records)

    local = DinoSubprocessService(
        python=sys.executable,
        command=[sys.executable, "-u", "-c", child],
        model_id="local-detector",
    )
    assert local.detect("unused.png", "chair .") == []
    local.close()
    local_record = json.loads(usage.read_text(encoding="utf-8").splitlines()[-1])
    assert local_record["backend"] == "local" and local_record["success"] is True


def test_real_ingest_cli_runner_context_and_stage_subprocess_propagate_cpu_configuration(
    monkeypatch, tmp_path, upstream
):
    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.runner import PipelineRunner
    from litereality_agent.pipeline.result import StageStatus
    from litereality_agent.pipeline.stage import Stage
    from litereality_agent.pipeline.scene_init import ingest
    from litereality_agent.pipeline.support import run_module as actual_run_module

    settings = _actual_settings(upstream, tmp_path, monkeypatch)
    monkeypatch.setattr(
        sys.modules["litereality_agent.settings"],
        "load_settings",
        lambda **_kwargs: settings,
    )
    monkeypatch.setattr(upstream.cli, "load_settings", lambda **_kwargs: settings)
    context_module = importlib.import_module("litereality_agent.pipeline.context")
    monkeypatch.setattr(context_module, "load_settings", lambda **_kwargs: settings)
    capture = tmp_path / "capture"
    capture.mkdir()
    (capture / "room.usdz").write_bytes(b"stub capture marker")
    output = tmp_path / "output"
    env_seen = {}
    stage_args = {}

    def exercise_subprocess(context, module, args, **kwargs):
        stage_args["module"] = module
        stage_args["args"] = list(args)
        env_seen.update(context.environment)
        # Launch the actual pinned bbox-polish CLI in the stage subprocess environment.
        rc, log = actual_run_module(
            context,
            "litereality_agent.pipeline.scene_init.ingest.detect.bbox_polish",
            ["--help"],
        )
        assert rc == 0, log
        return 0, "bbox-polish help subprocess completed"

    monkeypatch.setattr(ingest, "run_module", exercise_subprocess)
    ingest_stage = Stage("ingest", ingest.run, is_complete=ingest.complete)
    monkeypatch.setattr(upstream.cli, "STAGES", (ingest_stage,))
    monkeypatch.setattr(
        upstream.cli,
        "PipelineRunner",
        lambda: PipelineRunner((ingest_stage,)),
    )
    monkeypatch.setattr(upstream.cli, "_print_results", lambda _results: 0)
    monkeypatch.setattr(
        upstream.cli,
        "_live_viewer",
        lambda _args, _context: nullcontext(lambda _note: None),
    )
    rc = upstream.cli.main(
        ["stage", "ingest", str(capture), "--output-root", str(output), "--use-dino", "--force"]
    )
    assert rc == 0
    assert stage_args["module"] == "litereality_agent.pipeline.scene_init.flow"
    assert "--use-dino" in stage_args["args"]
    assert "--force-bbox-polish" in stage_args["args"]
    assert env_seen["LR_DINO_BACKEND"] == "cpu"
    assert env_seen["LR_DINO_MODEL"] == "process-detector"
    assert env_seen["LR_DINO_EMBED_MODEL"] == "process-embedder"
    assert env_seen["LR_DINO_USAGE_LOG"] == str(tmp_path / "usage.jsonl")


def test_public_cli_runs_pinned_cpu_detection_embedding_and_propagates_worker_failure(
    monkeypatch, tmp_path, upstream
):
    """Exercise CLI -> Runner -> ingest -> flow -> registry -> real CPU worker service."""
    import pickle

    from PIL import Image

    from litereality_agent.models.grounding_dino import service as service_module
    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.result import StageResult, StageStatus
    from litereality_agent.pipeline.runner import PipelineRunner
    from litereality_agent.pipeline.stage import Stage
    from litereality_agent.pipeline.scene_init import flow as ingest_flow
    from litereality_agent.pipeline.scene_init import paths
    from litereality_agent.pipeline.scene_init.ingest.crop import crop_objects
    for color in ("BLUE", "RESET", "GREEN"):
        setattr(crop_objects.Colors, color, "")

    # Keep extraction, merge/layout agents, image generation, and opening calls outside this
    # test's scope. The pinned crop, bbox-refinement, chair-grouping, registry and worker paths run.
    monkeypatch.setenv("LR_DINO_BACKEND", "cpu")
    monkeypatch.setenv("LR_DINO_MODEL", "detector-new")
    monkeypatch.setenv("LR_DINO_EMBED_MODEL", "embedder-new")
    monkeypatch.setenv("LR_DINO_PYTHON", sys.executable)
    monkeypatch.setenv("LR_DINO_CPU_THREADS", "2")
    settings = _actual_settings(upstream, tmp_path, monkeypatch)
    settings.dino_model = "detector-new"
    settings.dino_embed_model = "embedder-new"
    capture = tmp_path / "capture"
    capture.mkdir()
    (capture / "room.usdz").write_bytes(b"stub")
    output = tmp_path / "output"
    settings.output_root = output
    settings.final_root = output
    context = RunContext("scan-combined", capture, output / "scan-combined", output, tmp_path, settings)
    monkeypatch.setattr(upstream.cli, "_context", lambda _args: context)
    settings_module = sys.modules["litereality_agent.settings"]
    monkeypatch.setattr(settings_module, "load_settings", lambda **_kwargs: settings)
    monkeypatch.setattr(upstream.cli, "load_settings", lambda **_kwargs: settings)
    monkeypatch.setattr(paths, "load_settings", lambda: settings)

    state_root = output / context.scan / "scene_init" / "obj_stage" / "object_init"
    scene_data = state_root / "input" / "scene_data" / context.scan
    scene_data.mkdir(parents=True)
    for name, value in (("walls", []), ("objects", [
        {"mesh_id": "Chair0", "bbox": [0.5, 0.5, 0.8], "position": [0, 0, 0]},
        {"mesh_id": "Table0", "bbox": [1.0, 1.0, 0.7], "position": [1, 0, 0]},
    ]), ("wall_holes", []), ("floor", {})):
        (scene_data / f"{name}.pkl").write_bytes(pickle.dumps(value))
    _install_spatial_test_evidence(context, monkeypatch, upstream, stages=("ingest",))

    monkeypatch.setattr(ingest_flow.merge_boxes, "policy_current", lambda _path: True)
    monkeypatch.setattr(ingest_flow.merge_boxes, "merge_for_scan", lambda _scan: {"merged": {}})
    monkeypatch.setattr(ingest_flow.layout, "run_layout", lambda _scan: {"moved": [], "resized": [], "dropped": []})
    monkeypatch.setattr(ingest_flow.layout, "require_valid_layout", lambda *_args: None)
    monkeypatch.setattr(ingest_flow, "extract_scene", SimpleNamespace(extract=lambda *_args: None))
    monkeypatch.setattr(ingest_flow.config, "scene_data_complete", lambda _scan: True)
    monkeypatch.setattr(ingest_flow.object_references, "generate_for_scan", lambda *_a, **_kw: {"objects": []})
    monkeypatch.setattr(ingest_flow.opening_references, "generate_for_scan", lambda *_a, **_kw: {"openings": []})
    monkeypatch.setattr(ingest_flow, "_reconstruction_phase", lambda *_args: None)

    def fake_flux_reference(_sheet, _prompt, output, **_kwargs):
        output = Path(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (32, 32), (40, 45, 50)).save(output, format="PNG")
        return {"status": "ok", "model": "black-forest-labs/flux-3-image-klein"}

    monkeypatch.setattr(ingest_flow.chair_clusters.image_model, "generate_reference", fake_flux_reference)

    full = tmp_path / "full-frame.jpg"
    Image.effect_noise((64, 64), 100).convert("RGB").save(full)

    def regenerate_crop_evidence(scan, _walls, objects, _holes, **_kwargs):
        parsed = paths.parsed_images_dir(scan)
        for obj in objects:
            name = obj.get("mesh_id") or obj.get("object_type")
            if name not in {"Chair0", "Table0"}:
                continue
            obj_dir = parsed / name
            camera = obj_dir / "camera"
            camera.mkdir(parents=True, exist_ok=True)
            for index, box in enumerate(([5, 5, 25, 25], [35, 35, 55, 55]) if name == "Table0" else ([5, 5, 25, 25],)):
                stem = f"frame_{index + 1:04d}_ranking_0"
                Image.effect_noise((20, 20), 80).convert("RGB").save(obj_dir / f"{stem}.jpg")
                (camera / f"{stem}.json").write_text(json.dumps({
                    "original_image_path": str(full), "resized_bbox": box,
                }), encoding="utf-8")

    monkeypatch.setattr(crop_objects, "process_object_images", regenerate_crop_evidence)
    monkeypatch.setattr(crop_objects, "process_all_folders", lambda *_args: None)
    monkeypatch.setattr(crop_objects, "prepare_camera_data_for_retrieval", lambda *_args: None)
    monkeypatch.setattr(ingest_flow.chair_clusters, "USE_JUDGE", False)

    request_log = tmp_path / "worker-requests.jsonl"
    child = '''import json, os, sys
for line in sys.stdin:
    req = json.loads(line)
    with open(os.environ["TEST_DINO_REQUEST_LOG"], "a", encoding="utf-8") as out:
        out.write(json.dumps(req) + "\\n")
    if os.environ.get("INJECT_DINO_FAILURE") and req.get("op") in {"detect", "embed"}:
        print(json.dumps({"ok": False, "error": "injected inference failure"}), flush=True)
        continue
    result = {"ok": True, "device": "cpu", "cuda": False}
    if req.get("op") == "detect":
        result["detections"] = [{"label": "chair", "box": [5, 5, 25, 25], "score": 0.95}]
        if os.environ.get("TEST_INCLUDE_SECOND"):
            result["detections"].append({"label": "table", "box": [35, 35, 55, 55], "score": 0.94})
    if req.get("op") == "embed":
        result["embeddings"] = [[1.0] + [0.0] * 383 for _ in req["image_paths"]]
    print(json.dumps(result), flush=True)
'''
    monkeypatch.setenv("TEST_DINO_REQUEST_LOG", str(request_log))
    real_service = service_module.DinoSubprocessService
    monkeypatch.setattr(
        service_module, "DinoSubprocessService",
        lambda **kwargs: real_service(**kwargs, command=[sys.executable, "-u", "-c", child]),
    )
    from litereality_agent.pipeline.scene_init.ingest.detect import detector

    # Seed the runner with a completed result from the prior detector. Its destructive bbox pass
    # already removed Table0's second crop. Changing detector identity must take the force-crop path.
    paths.set_scan(context.scan)
    monkeypatch.setenv("LITEREALITY_OUTPUT", str(output))
    monkeypatch.setenv("LITEREALITY_FINAL", str(output))
    parsed = paths.parsed_images_dir(context.scan)
    parsed.mkdir(parents=True, exist_ok=True)
    for name, boxes in (("Chair0", [[5, 5, 25, 25]]), ("Table0", [[5, 5, 25, 25], [35, 35, 55, 55]])):
        obj_dir = parsed / name
        camera = obj_dir / "camera"
        camera.mkdir(parents=True)
        for index, box in enumerate(boxes):
            stem = f"frame_{index + 1:04d}_ranking_0"
            Image.effect_noise((20, 20), 70).convert("RGB").save(obj_dir / f"{stem}.jpg")
            (camera / f"{stem}.json").write_text(json.dumps({
                "original_image_path": str(full), "resized_bbox": box,
            }), encoding="utf-8")
    (parsed / crop_objects.STAMP).write_text(json.dumps({"inputs": {"seed": True}}), encoding="utf-8")
    monkeypatch.setenv("LR_DINO_MODEL", "detector-old")
    monkeypatch.setenv("LR_DINO_EMBED_MODEL", "embedder-old")
    old_service = real_service(
        python=sys.executable, model_id="detector-old", embed_model_id="embedder-old", force_cpu=True,
        command=[sys.executable, "-u", "-c", child],
    )
    detector.set_service(old_service)
    bbox = importlib.import_module("litereality_agent.pipeline.scene_init.ingest.detect.bbox_polish")
    prior_polish = bbox.polish(context.scan, force=True)
    assert prior_polish["dropped_total"] >= 1
    assert len(list((parsed / "Table0").glob("frame_*_ranking_*.jpg"))) == 1
    old_service.close()
    detector.set_service(None)
    monkeypatch.setenv("TEST_INCLUDE_SECOND", "1")

    state = {
        "version": 1, "scan": context.scan,
        "stages": {"ingest": {
            "stage": "ingest", "status": "completed",
            "input_options": {"use_dino": True, "dino_backend": "cpu",
                              "dino_model": "detector-old", "dino_embed_model": "embedder-old"},
        }, "reconstruct": {"stage": "reconstruct", "status": "completed", "input_options": {}}},
    }
    context.state_path.parent.mkdir(parents=True, exist_ok=True)
    context.state_path.write_text(json.dumps(state), encoding="utf-8")

    from litereality_agent.pipeline.scene_init import ingest as ingest_stage

    stage = Stage("ingest", ingest_stage.run, is_complete=lambda _context: True)
    downstream = Stage("reconstruct", lambda *_args: StageResult("reconstruct", StageStatus.COMPLETED))
    pipeline = (stage, downstream)
    monkeypatch.setattr(upstream.cli, "STAGES", pipeline)
    monkeypatch.setattr(upstream.cli, "PipelineRunner", lambda: PipelineRunner(pipeline))
    flow_calls = []

    def execute_real_flow(_context, module, args, **_kwargs):
        flow_calls.append((module, list(args)))
        detector.set_service(None)
        previous_cwd = Path.cwd()
        try:
            result = ingest_flow.main([str(arg) for arg in args])
            _write_spatial_test_shell(context)
            return result, "pinned ingest flow executed"
        finally:
            os.chdir(previous_cwd)

    monkeypatch.setattr(ingest_stage, "run_module", execute_real_flow)
    rc = upstream.cli.main(["stage", "ingest", str(capture), "--output-root", str(output), "--use-dino"])
    assert rc == 0
    assert flow_calls and "--force-crop" in flow_calls[-1][1]
    assert "--force-bbox-polish" in flow_calls[-1][1]
    assert len(list((parsed / "Table0").glob("frame_*_ranking_*.jpg"))) == 2
    requests = [json.loads(line) for line in request_log.read_text(encoding="utf-8").splitlines()]
    assert {request.get("model_id") for request in requests if request.get("op") == "detect"} >= {"detector-old", "detector-new"}
    assert {request.get("model_id") for request in requests if request.get("op") == "embed"} >= {"embedder-new"}
    saved = json.loads(context.state_path.read_text(encoding="utf-8"))
    assert "reconstruct" not in saved["stages"]

    monkeypatch.setenv("INJECT_DINO_FAILURE", "1")
    detector.set_service(None)
    failed_rc = upstream.cli.main([
        "stage", "ingest", str(capture), "--output-root", str(output), "--use-dino", "--force"
    ])
    assert failed_rc != 0
    failed = json.loads(context.state_path.read_text(encoding="utf-8"))["stages"]["ingest"]
    assert failed["status"] == StageStatus.FAILED.value


def test_real_ingest_cache_reuses_valid_identity_but_invalidates_checkpoint_changes(
    monkeypatch, tmp_path, upstream
):
    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.result import StageStatus
    from litereality_agent.pipeline.runner import PipelineRunner
    from litereality_agent.pipeline.stage import Stage

    executions = []
    context = RunContext(
        "scan-cache", tmp_path, tmp_path / "scene", tmp_path, tmp_path,
        _Settings(dino_backend="cpu", dino_model="detector-a", dino_embed_model="embedder-a"),
    )
    _install_spatial_test_evidence(context, monkeypatch, upstream, stages=("ingest",))
    stage = Stage(
        "ingest",
        lambda _context, options: (
            executions.append(dict(options))
            or __import__("litereality_agent.pipeline.result", fromlist=["StageResult"]).StageResult(
                "ingest", StageStatus.COMPLETED
            )
        ),
        is_complete=lambda _context: True,
    )
    runner = PipelineRunner((stage,))
    context.state_path.parent.mkdir(parents=True, exist_ok=True)
    context.state_path.write_text(json.dumps({
        "version": 1,
        "scan": context.scan,
        "stages": {"ingest": {
            "stage": "ingest", "status": "completed",
            "input_options": {
                "use_dino": True, "dino_backend": "cpu",
                "dino_model": "detector-a", "dino_embed_model": "embedder-a",
            },
        }},
    }), encoding="utf-8")
    reused = runner.run_stage(context, "ingest", options={"use_dino": True})
    assert reused.status == StageStatus.REUSED
    assert executions == []

    changed_settings = _Settings(
        dino_backend="cpu", dino_model="detector-a", dino_embed_model="embedder-b"
    )
    changed = RunContext(
        context.scan, context.capture_dir, context.scene_dir, context.output_root,
        context.repo_root, changed_settings,
    )
    rerun = runner.run_stage(changed, "ingest", options={"use_dino": True})
    assert rerun.status == StageStatus.COMPLETED
    assert executions == [{"use_dino": True, "force": True}]


    changed_settings.dino_cpu_threads = 8
    thread_only = RunContext(
        context.scan, context.capture_dir, context.scene_dir, context.output_root,
        context.repo_root, changed_settings,
    )
    second = runner.run_stage(thread_only, "ingest", options={"use_dino": True})
    assert second.status == StageStatus.REUSED
    assert len(executions) == 1


def test_failed_prerequisite_without_spatial_evidence_fails_closed(upstream, tmp_path, monkeypatch):
    from litereality_agent.pipeline.context import RunContext
    from litereality_agent.pipeline.result import StageResult, StageStatus
    from litereality_agent.pipeline.runner import PipelineRunner
    from litereality_agent.pipeline.stage import Stage

    context = RunContext("resume", tmp_path, tmp_path / "scene", tmp_path)
    monkeypatch.delenv("LR_SPATIAL_FIDELITY_ROOT", raising=False)
    monkeypatch.delenv("LR_SPATIAL_SOURCE_DIR", raising=False)
    context.state_path.parent.mkdir(parents=True, exist_ok=True)
    context.state_path.write_text(json.dumps({
        "version": 1,
        "scan": context.scan,
        "stages": {"author": {
            "stage": "author", "status": StageStatus.FAILED.value,
            "error": "an earlier authoring attempt failed after saving its recipe",
        }},
    }), encoding="utf-8")
    author = Stage("author", lambda *_args: StageResult("author", StageStatus.COMPLETED),
                   is_complete=lambda _context: True)
    publish = Stage(
        "publish", lambda *_args: StageResult("publish", StageStatus.COMPLETED),
        prerequisites=("author",),
    )

    with pytest.raises(RuntimeError, match="LR_SPATIAL_FIDELITY_ROOT is required"):
        PipelineRunner((author, publish)).run(
            context, start="publish", through="publish", strict=True,
        )

    saved = json.loads(context.state_path.read_text(encoding="utf-8"))
    assert saved["stages"]["author"]["status"] == StageStatus.FAILED.value
    assert "publish" not in saved["stages"]


def test_visual_renderer_accepts_configured_executable_wrapper(upstream, tmp_path, monkeypatch):
    renderer = importlib.import_module(
        "litereality_agent.room_ops.rendering.room_render.render_vs_capture"
    )
    wrapper = tmp_path / "docker-blender.cmd"
    wrapper.write_text("@echo off\n", encoding="utf-8")
    monkeypatch.setenv("LITEREALITY_BLENDER", str(wrapper))

    assert Path(renderer._blender_bin()) == wrapper
    acceptance = Path(upstream.checkout) / "src/litereality_agent/pipeline/realism_authoring/acceptance.py"
    acceptance_lines = [
        line.strip() for line in acceptance.read_text(encoding="utf-8").splitlines()
    ]
    assert any(
        acceptance_lines[index:index + 4]
        == ['"--frames",', '"6",', '"--res-div",', '"8",']
        for index in range(len(acceptance_lines) - 3)
    )


def test_author_and_acceptance_render_resolution_is_configured(upstream):
    worker = Path(upstream.checkout) / "src/litereality_agent/agent/tools/render/source/_blender_frames.py"
    source = worker.read_text(encoding="utf-8")

    assert "ROOM TWIN RECOVERY: author preview resolution" in source
    assert 'os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "2")' in source
    assert 'os.environ["LR_AUTHOR_PREVIEW_FAST"] = "1"' in source
    assert "res_div=res_div" in source
    camera_renderer = Path(upstream.checkout) / "src/litereality_agent/room_ops/rendering/room_render/render_room_cameras.py"
    camera_source = camera_renderer.read_text(encoding="utf-8")
    render = camera_source.split("def render_room_from_cameras(", 1)[1]
    assert render.index("eng = setup_render(") < render.index("render_bridge.render(")
    assert render.index("render_bridge.render(") < render.index("rotate_png_cw(out_path)")
    assert "scene.render_from(fi, out_path, res_div=res_div)" in render
    assert "ROOM TWIN RECOVERY: skip EEVEE ray tracing in author previews" in camera_source
    assert 'os.environ.get("LR_ACCEPTANCE_RENDER_FAST") == "1"' in camera_source
    assert "sc.eevee.use_raytracing = not fast_visual_render" in camera_source
    assert 'sc.eevee.taa_render_samples = 4' in camera_source
    assert 'sc.eevee.use_shadows = not fast_visual_render' in camera_source
    acceptance = Path(upstream.checkout) / "src/litereality_agent/pipeline/realism_authoring/acceptance.py"
    acceptance_source = acceptance.read_text(encoding="utf-8")
    acceptance_lines = [line.strip() for line in acceptance_source.splitlines()]
    assert any(
        acceptance_lines[index:index + 2] == ['"--res-div",', '"8",']
        for index in range(len(acceptance_lines) - 1)
    )


def test_resume_summary_reads_visual_review_object_ids():
    script = Path(__file__).resolve().parents[1] / "run_pipeline.ps1"
    source = script.read_text(encoding="utf-8")

    assert "$_.object_id" in source
    assert '$scenePath = Join-Path $outputPath $scanName' in source
    assert "'litereality_agent.cli', 'run', $scenePath, '--from', 'author', '--through', $through" in " ".join(source.split())
    assert "$through = if ($StopBeforePublication) { 'author' } else { 'publish' }" in source
    assert "$authorProfile = 'open'" in source
    assert "$authorProfile = 'resume'" in source
    assert "Chair0" not in source


def test_ingest_checkpoint_uses_context_paths_before_any_stage_runs(upstream, tmp_path, monkeypatch):
    from litereality_agent.pipeline.scene_init import ingest
    from litereality_agent.pipeline.scene_init.ingest import merge_boxes
    from litereality_agent.pipeline.scene_init.layout import stage, validation

    root = tmp_path / "object_init"
    (root / "object_refs" / "scan").mkdir(parents=True)
    (root / "object_init_summary.json").write_text("{}", encoding="utf-8")
    scene = root / "input" / "scene_data" / "scan"
    monkeypatch.setattr(stage, "layout_checkpoint_current", lambda path: path == scene)
    monkeypatch.setattr(merge_boxes, "policy_current", lambda path: path == scene)
    monkeypatch.setattr(validation, "inspect_layout", lambda path: {"passed": path == scene})
    assert ingest.complete(SimpleNamespace(scan="scan", object_root=tmp_path))


def test_procedural_prompt_and_glb_probe_preserve_roomplan_height(upstream, tmp_path, monkeypatch):
    from litereality_agent.models.object_generation import generate

    meta = {"bbox": [1.63, 0.75, 0.99]}
    dims = generate._dims_str(meta)
    assert dims == "1.63 (X, width) x 0.99 (Y, depth) x 0.75 (Z, height)"
    job = generate.Job("scan", "Desk0", "desk", tmp_path / "ref.png", tmp_path / "Desk0.glb", dims,
                       gltf_dimensions=generate._gltf_dimensions(meta))
    for extents, passes in (([1.63, 0.99, 0.75], False), ([1.62, 0.76, 0.98], True)):
        monkeypatch.setattr(generate, "probe_glb", lambda _glb: {"pass": True, "extents": extents, "violations": []})
        report = generate._probe_job(job)
        assert report["pass"] is passes
        if not passes:
            assert report["violations"][0]["check"] == "height-depth-swap"


def test_completeness_rejection_json_survives_exit_code_one(upstream, tmp_path, monkeypatch):
    from litereality_agent.models.object_generation import generate

    root = tmp_path / "asset"
    previews = root / "previews"
    previews.mkdir(parents=True)
    reference = tmp_path / "reference.png"
    reference.write_bytes(b"ref")
    for name in ("preview_front.png", "preview_closed.png"):
        (previews / name).write_bytes(name.encode())
    job = generate.Job("scan", "asset", "table", reference, root / "asset.glb", "1.2 x 0.7 x 0.75 m")
    expected = {
        "pass": False,
        "missing": ["horizontal crossbar under the tabletop"],
        "notes": "The reference shows a crossbar connecting the legs.",
    }
    monkeypatch.setattr(
        generate,
        "subprocess",
        SimpleNamespace(run=lambda *args, **kwargs: SimpleNamespace(
            returncode=1, stdout=json.dumps(expected), stderr=""
        )),
    )

    assert generate.completeness_report(job) == expected


def test_procedural_validation_rejects_stale_glb_recipe_and_previews(upstream, tmp_path, monkeypatch):
    from litereality_agent.models.object_generation import generate

    root = tmp_path / "asset"
    previews = root / "previews"
    previews.mkdir(parents=True)
    glb = root / "asset.glb"
    recipe = root / "object.py"
    builder = root / "build_asset.py"
    metadata = root / "object.md"
    glb.write_bytes(b"glb")
    recipe.write_bytes(b"recipe")
    builder.write_bytes(b"builder")
    metadata.write_bytes(b"metadata")
    old_render = (previews / "preview_closed.png", previews / "preview_open.png")
    for render in old_render:
        render.write_bytes(b"old render")
    job = generate.Job("scan", "asset", "table", tmp_path / "ref.png", glb, "fixture")
    monkeypatch.setattr(generate, "_probe_job", lambda _job: {"pass": True, "violations": []})

    baseline = 1_700_000_000_000_000_000
    second = 1_000_000_000
    for path, timestamp in ((recipe, baseline - 30 * second), (builder, baseline - 40 * second),
                            (glb, baseline),
                            (old_render[0], baseline - 20 * second),
                            (old_render[1], baseline - 10 * second)):
        os.utime(path, ns=(timestamp, timestamp))
    reasons = generate.verify_reasons(job)
    assert any("render previews are current with the GLB" in reason for reason in reasons)
    assert not generate.verify(job)

    for render, timestamp in zip(old_render, (baseline + 10 * second, baseline + 20 * second)):
        os.utime(render, ns=(timestamp, timestamp))
    assert generate.verify_reasons(job) == []
    assert generate.verify(job)

    os.utime(recipe, ns=(baseline + 30 * second, baseline + 30 * second))
    assert any("GLB is older than object.py" in reason for reason in generate.verify_reasons(job))

    os.utime(recipe, ns=(baseline - 30 * second, baseline - 30 * second))
    os.utime(builder, ns=(baseline + 40 * second, baseline + 40 * second))
    builder_reasons = generate.verify_reasons(job)
    assert any("object.py is older than build_asset.py" in reason for reason in builder_reasons)
    assert not generate.verify(job)

    import asyncio
    feedbacks = []

    async def record_repair(_job, _args, feedback):
        feedbacks.append(feedback)

    monkeypatch.setattr(generate, "run_one", record_repair)
    asyncio.run(generate.process(
        job, asyncio.Semaphore(1), SimpleNamespace(skip_existing=True, retries=0)
    ))
    assert len(feedbacks) == 1
    assert "STALE BUILD OR RENDER ARTIFACTS" in feedbacks[0]
    assert "Rebuild the GLB from the current object.py recipe" in feedbacks[0]
    assert "regenerate object.py from it with make_selfcontained.py" in feedbacks[0]


def test_procedural_session_retry_waits_for_explicit_provider_reset(upstream, tmp_path, monkeypatch):
    import asyncio
    from litereality_agent.models.object_generation import generate
    from litereality_agent.models.object_generation import room_twin_checkpoint

    job = generate.Job("scan", "asset", "table", tmp_path / "ref.png", tmp_path / "asset.glb", "fixture")
    calls = []
    waits = []

    async def run_one(_job, _args, _feedback):
        calls.append("run")
        if len(calls) == 1:
            _job.error = (
                "OpenAIException - Rate limit: 10 chat requests per minute. "
                "Try again in a minute."
            )

    async def sleep(delay):
        waits.append(delay)

    monkeypatch.setattr(generate, "run_one", run_one)
    monkeypatch.setattr(generate, "verify", lambda _job: True)
    monkeypatch.setattr(generate, "physics_report", lambda _job: {"pass": True})
    monkeypatch.setattr(generate, "completeness_report", lambda _job: {"pass": True})
    monkeypatch.setattr(room_twin_checkpoint, "publish_checkpoint", lambda *_args: None)
    monkeypatch.setattr(generate.asyncio, "sleep", sleep)

    asyncio.run(generate.process(
        job, asyncio.Semaphore(1), SimpleNamespace(skip_existing=False, retries=1)
    ))

    assert calls == ["run", "run"]
    assert waits == [60.5]
    assert job.status == "ok"


def test_interrupted_procedural_job_is_prompted_to_finish_saved_work(upstream):
    source = (upstream.checkout / "src/litereality_agent/models/object_generation/generate.py").read_text(
        encoding="utf-8"
    )
    assert source.count("# room-twin: procedural interrupted-work recovery") == 1
    assert "saved = resume_note(job)" in source
    assert "Complete the existing work before further cosmetic iterations" in source
    assert 'if await asyncio.to_thread(verify, job):' in source
    assert 'physics = await asyncio.to_thread(physics_report, job)' in source
    assert 'comp = await asyncio.to_thread(completeness_report, job)' in source


def test_legacy_procedural_reuse_revalidates_all_gates(upstream, tmp_path, monkeypatch):
    import asyncio
    from litereality_agent.models.object_generation import generate
    from litereality_agent.models.object_generation.room_twin_checkpoint import checkpoint_current
    from litereality_agent.pipeline.scene_init.flow import _asset_is_built
    from litereality_agent.pipeline.scene_init import paths

    root = tmp_path / "asset"
    previews = root / "previews"
    previews.mkdir(parents=True)
    reference = tmp_path / "reference.png"
    for path in (root / "asset.glb", root / "object.py", root / "object.md",
                 previews / "front.png", previews / "closed.png", reference):
        path.write_bytes(b"fixture")
    job = generate.Job("scan", "asset", "table", reference, root / "asset.glb", "fixture")
    routing = tmp_path / "routing"
    routing.mkdir()
    (routing / "routing_manifest.json").write_text(json.dumps({"scans": {"scan": [
        {"name": "asset", "route": "procedural", "reference": str(reference)}
    ]}}), encoding="utf-8")
    monkeypatch.setattr(paths, "work_root", lambda: tmp_path)
    monkeypatch.setattr(paths, "current_scan", lambda: "scan")
    calls = []
    monkeypatch.setattr(generate, "verify_reasons", lambda _job: [])
    monkeypatch.setattr(generate, "physics_report", lambda _job: calls.append("physics") or {"pass": True})
    monkeypatch.setattr(generate, "completeness_report", lambda _job: calls.append("visual") or {"pass": True})
    assert not _asset_is_built(tmp_path, "asset")
    asyncio.run(generate.process(job, asyncio.Semaphore(1), SimpleNamespace(skip_existing=True)))
    assert calls == ["physics", "visual"]
    assert checkpoint_current(root)
    assert _asset_is_built(tmp_path, "asset")
    calls.clear()
    asyncio.run(generate.process(job, asyncio.Semaphore(1), SimpleNamespace(skip_existing=True)))
    assert calls == []


def test_saved_visual_failure_is_passed_to_existing_asset_repair(upstream, tmp_path, monkeypatch):
    import asyncio
    from litereality_agent.models.object_generation import generate

    root = tmp_path / "asset"
    previews = root / "previews"
    previews.mkdir(parents=True)
    reference = tmp_path / "reference.png"
    for path in (root / "asset.glb", root / "object.py", root / "object.md",
                 previews / "front.png", previews / "closed.png", reference):
        path.write_bytes(path.name.encode())
    job = generate.Job("scan", "asset", "table", reference, root / "asset.glb", "1.2 x 0.7 x 0.75 m")
    failures = iter([
        {"pass": False, "missing": ["horizontal crossbar under the tabletop"],
         "notes": "The reference shows a prominent crossbar connecting the legs."},
        {"pass": True, "missing": [], "notes": "complete"},
    ])
    seen_feedback = []

    async def record_repair(_job, _args, feedback):
        seen_feedback.append(feedback)

    monkeypatch.setattr(generate, "verify_reasons", lambda _job: [])
    monkeypatch.setattr(generate, "physics_report", lambda _job: {"pass": True})
    monkeypatch.setattr(generate, "completeness_report", lambda _job: next(failures))
    monkeypatch.setattr(generate, "verify", lambda _job: True)
    monkeypatch.setattr(generate, "run_one", record_repair)

    asyncio.run(generate.process(
        job, asyncio.Semaphore(1), SimpleNamespace(skip_existing=True, retries=1)
    ))

    assert len(seen_feedback) == 1
    assert "Inspect the existing GLB, object.py recipe, object.md and previews" in seen_feedback[0]
    assert "horizontal crossbar under the tabletop" in seen_feedback[0]
    assert "prominent crossbar connecting the legs" in seen_feedback[0]
    installed = (upstream.checkout / "src/litereality_agent/models/object_generation/generate.py").read_text(
        encoding="utf-8"
    )
    assert "ORIGINAL SCAN EVIDENCE (read-only)" in installed
    assert "job.completeness and job.completeness.get(\"pass\") is not True" in installed


def test_visual_renderer_pairs_frames_across_padding_widths(upstream, tmp_path):
    from PIL import Image

    renderer = importlib.import_module(
        "litereality_agent.room_ops.rendering.room_render.render_vs_capture"
    )
    scan, renders, pairs = tmp_path / "scan", tmp_path / "renders", tmp_path / "pairs"
    scan.mkdir()
    renders.mkdir()
    Image.new("RGB", (16, 12), "white").save(scan / "frame_0001.jpg")
    (scan / "frame_0001.json").write_text(json.dumps({"cameraPoseARFrame": []}), encoding="utf-8")
    Image.new("RGB", (16, 12), "gray").save(renders / "frame_00001.png")

    result = renderer._make_pairs(scan, renders, pairs)

    assert len(result) == 1
    assert result[0].name == "pair_00001.png"


def test_visual_review_pair_checkpoint_reuses_only_matching_inputs(upstream, tmp_path, monkeypatch):
    from PIL import Image

    context_module = importlib.import_module("litereality_agent.pipeline.context")
    acceptance = importlib.import_module(
        "litereality_agent.pipeline.realism_authoring.acceptance"
    )
    scan = tmp_path / "scan"
    scan.mkdir()
    for number in range(1, 4):
        Image.new("RGB", (12, 8), "white").save(scan / f"frame_{number:04d}.jpg")
        (scan / f"frame_{number:04d}.json").write_text("{}", encoding="utf-8")
    context = context_module.RunContext("scan", scan, tmp_path / "scene", tmp_path)
    source_pairs = tmp_path / "source-pairs"
    source_pairs.mkdir()
    pairs = []
    for number in range(1, 4):
        pair = source_pairs / f"pair_{number:05d}.png"
        Image.new("RGB", (24, 8), "gray").save(pair)
        pairs.append(pair)
    fingerprint_value = {"room": "same checked Room.py and GLB"}

    monkeypatch.setenv("LR_RENDER_BACKEND", "docker")
    for name in ("Room.glb", "room_layout.json", "manifest.json"):
        (source_pairs / name).touch()
    docker = acceptance.fingerprint(source_pairs, source_pairs)
    monkeypatch.setenv("LR_RENDER_BACKEND", "native")
    assert docker != acceptance.fingerprint(source_pairs, source_pairs)
    old = tmp_path / "assessment/compare/pairs"
    old.mkdir(parents=True)
    (old / "pair_99999.png").write_bytes(b"stale")
    acceptance._save_review_pair_checkpoint(context, fingerprint_value, pairs)
    reused = acceptance._reuse_review_pair_checkpoint(
        context, fingerprint_value, tmp_path / "assessment"
    )

    assert reused and len(reused) == 3 and all(path.is_file() for path in reused)
    Image.new("RGB", (12, 8), "black").save(scan / "frame_0001.jpg")
    invalidated = acceptance._reuse_review_pair_checkpoint(
        context, fingerprint_value, tmp_path / "assessment-2"
    )
    assert invalidated is None


def test_real_reference_fingerprint_invalidates_chair_references_for_embedding_change(
    monkeypatch, tmp_path, upstream
):
    fingerprint = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.references.fingerprint"
    )
    paths = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    settings_module = sys.modules["litereality_agent.settings"]
    parsed = tmp_path / "parsed"
    parsed.mkdir()
    (parsed / "Chair0.jpg").write_bytes(b"crop evidence")
    monkeypatch.setattr(paths, "parsed_images_dir", lambda _scan: parsed)
    monkeypatch.setattr(fingerprint, "_input_fingerprint", lambda *_args: {"same": True})
    monkeypatch.setattr(
        settings_module, "load_settings",
        lambda **_kwargs: _Settings(dino_backend="cpu", dino_model="detector-a", dino_embed_model="embedder-a"),
    )
    before = fingerprint.reference_inputs("scan-refs")
    monkeypatch.setattr(
        settings_module, "load_settings",
        lambda **_kwargs: _Settings(dino_backend="cpu", dino_model="detector-a", dino_embed_model="embedder-b"),
    )
    after = fingerprint.reference_inputs("scan-refs")
    assert before["geometry"] == after["geometry"]
    assert before["evidence"] == after["evidence"]
    assert before["dino_identity"]["embedding_model"] == "embedder-a"
    assert after["dino_identity"]["embedding_model"] == "embedder-b"
    assert before != after


def test_real_reference_fingerprint_ignores_volatile_crop_stamp_but_hashes_evidence(
    monkeypatch, tmp_path, upstream
):
    fingerprint = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.references.fingerprint"
    )
    paths = importlib.import_module("litereality_agent.pipeline.scene_init.paths")
    settings_module = sys.modules["litereality_agent.settings"]
    parsed = tmp_path / "parsed-stable-refs"
    parsed.mkdir()
    evidence = parsed / "Chair0.jpg"
    evidence.write_bytes(b"crop evidence")
    stamp = parsed / ".crop_inputs.json"
    stamp.write_text('{"inputs":{"capture":[["frame.jpg",1,100]]}}', encoding="utf-8")
    monkeypatch.setattr(paths, "parsed_images_dir", lambda _scan: parsed)
    monkeypatch.setattr(
        fingerprint, "_input_fingerprint",
        lambda *_args: {"scene_data": {"objects": "same"}, "capture": [["frame.jpg", 1, 100]]},
    )
    monkeypatch.setattr(
        settings_module, "load_settings",
        lambda **_kwargs: _Settings(dino_backend="cpu", dino_model="detector-a", dino_embed_model="embedder-a"),
    )
    before = fingerprint.reference_inputs("scan-refs")
    stamp.write_text('{"inputs":{"capture":[["frame.jpg",1,200]]}}', encoding="utf-8")
    after_metadata_refresh = fingerprint.reference_inputs("scan-refs")
    assert before == after_metadata_refresh

    evidence.write_bytes(b"changed crop evidence")
    after_crop_change = fingerprint.reference_inputs("scan-refs")
    assert after_crop_change != after_metadata_refresh


def test_real_bbox_marker_reuses_same_checkpoint_and_invalidates_changed_checkpoint(
    monkeypatch, tmp_path, upstream
):
    bbox = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.detect.bbox_polish"
    )
    detector = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.detect.detector"
    )
    crop_objects = importlib.import_module(
        "litereality_agent.pipeline.scene_init.ingest.crop.crop_objects"
    )
    scan = "scan-marker"
    parsed = tmp_path / "parsed"
    parsed.mkdir()
    (parsed / crop_objects.STAMP).write_text("same crops", encoding="utf-8")
    marker = tmp_path / "bbox-marker.json"
    identity = {
        "backend": "cpu", "detector_model": "detector-a", "embedding_model": "embedder-a"
    }
    identity_key = __import__("hashlib").sha256(
        json.dumps(identity, sort_keys=True).encode()
    ).hexdigest()
    crop_fingerprint = __import__("hashlib").sha256(b"same crops").hexdigest()
    marker.write_text(json.dumps({
        "crop_fingerprint": crop_fingerprint,
        "dino_identity": identity,
        "dino_identity_key": identity_key,
        "refined_total": 1,
    }), encoding="utf-8")
    monkeypatch.setattr(bbox, "marker_path", lambda _scan: marker)
    monkeypatch.setattr(bbox.config, "parsed_images_dir", lambda _scan: parsed)
    monkeypatch.setenv("LR_DINO_BACKEND", "cpu")
    monkeypatch.setenv("LR_DINO_MODEL", "detector-a")
    monkeypatch.setenv("LR_DINO_EMBED_MODEL", "embedder-a")
    detector.set_service(object())
    assert bbox.polish(scan)["reused"] is True

    monkeypatch.setenv("LR_DINO_EMBED_MODEL", "embedder-b")
    changed = bbox.polish(scan)
    assert changed.get("reused") is not True
    assert changed["dino_identity"]["embedding_model"] == "embedder-b"


def test_installer_refreshes_relative_config_after_experiment_moves(monkeypatch, tmp_path, upstream):
    import install_upstream as installer
    from types import SimpleNamespace

    moved_experiment = tmp_path / "moved-room-twin" / "experiments" / "litereality-agent-poc"
    moved_experiment.mkdir(parents=True)
    monkeypatch.setattr(installer, "HERE", moved_experiment)
    monkeypatch.setattr(
        installer.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(stdout=PIN + "\n"),
    )
    installer.install(upstream.checkout)
    settings = (upstream.checkout / "src/litereality_agent/settings.py").read_text(encoding="utf-8")
    adapter = (upstream.checkout / "src/litereality_agent/models/trellis/remote_service.py").read_text(encoding="utf-8")
    relative = os.path.relpath(moved_experiment, upstream.checkout).replace(os.sep, "/")
    assert f"root / {relative!r} / \".env\"" in settings
    assert f"/ {relative!r}" in adapter
    assert str(moved_experiment) not in settings
    assert str(moved_experiment) not in adapter


def test_scene_reconstruction_worker_limit_can_be_set_for_gateway_capacity(
    monkeypatch, upstream
):
    scene_flow = importlib.import_module("litereality_agent.pipeline.scene_init.flow")
    default_limit = scene_flow.MAX_PARALLEL_OBJECTS
    monkeypatch.setenv("LR_MAX_PARALLEL_OBJECTS", "1")
    try:
        scene_flow = importlib.reload(scene_flow)
        assert scene_flow.MAX_PARALLEL_OBJECTS == 1
        assert scene_flow.branch_concurrency(8) == 1
        assert scene_flow.branch_concurrency(8, explicit=2) == 2
    finally:
        monkeypatch.setenv("LR_MAX_PARALLEL_OBJECTS", str(default_limit))
        importlib.reload(scene_flow)


def test_pinned_upstream_rejects_excessive_repair_and_migrates_install(upstream):
    converge_path = upstream.checkout / "src/litereality_agent/pipeline/scene_init/layout/converge.py"
    converge_source = converge_path.read_text(encoding="utf-8")
    assert "_room_twin_clamp_fidelity" not in converge_source
    converge = importlib.import_module("litereality_agent.pipeline.scene_init.layout.converge")
    # Upgrade the actual installed-code shape produced by the previous 5 mm policy.
    strict_patch = converge_source.replace(
        "math.dist(obj['center'][:2], old['center'][:2]) > 0.6",
        "math.dist(obj['center'][:2], old['center'][:2]) > 0.005",
        1,
    ).replace("def fidelity_errors(shell, baseline):\n",
              "# room-twin: seed spatial fidelity limit v2\ndef fidelity_errors(shell, baseline):\n", 1)
    assert strict_patch != converge_source
    converge_path.write_text(strict_patch, encoding="utf-8")
    install(upstream.checkout)
    restored = converge_path.read_text(encoding="utf-8")
    assert "old['center'][:2]) > 0.6" in restored
    assert "old['center'][:2]) > 0.005" not in restored
    assert "seed spatial fidelity limit" not in restored
    converge = importlib.reload(converge)
    # Initial deterministic reconciliation uses the pinned upstream acceptance limits.
    baseline = {"objects": {"Storage0": {"category": "storage", "center": [0, 0, 0], "size": [1, 1, 1]}}}
    proposed = {"objects": {"Storage0": {"category": "storage", "center": [0.145, 0, 0], "size": [1, 1, 1]}}}
    assert converge.fidelity_errors(proposed, baseline) == []
    within_contract = {"objects": {"Storage0": {"category": "storage", "center": [0.004, 0, 0], "size": [1, 1, 1]}}}
    assert converge.fidelity_errors(within_contract, baseline) == []
    too_far = {"objects": {"Storage0": {"category": "storage", "center": [0.6008, 0, 0], "size": [1, 1, 1]}}}
    assert converge.fidelity_errors(too_far, baseline) == ["Storage0"]
    too_high = {"objects": {"Storage0": {"category": "storage", "center": [0, 0, 0.081], "size": [1, 1, 1]}}}
    assert converge.fidelity_errors(too_high, baseline) == ["Storage0"]
    assert converge.fidelity_errors({"objects": {}}, baseline) == ["Storage0"]
    merged_baseline = {"objects": {"Group0": {
        "category": "storage", "center": [0, 0, 0], "size": [1, 1, 1],
        "merged_members": {"Member0": {"category": "storage", "center": [0, 0, 0], "size": [1, 1, 1]}},
    }}}
    merged_candidate = {"objects": {"Member0": {"category": "storage", "center": [0, 0, 0], "size": [1, 1, 1]}}}
    assert converge.fidelity_errors(merged_candidate, merged_baseline) == []
    table_baseline = {"objects": {"Table0": {"category": "table", "center": [0, 0, 0], "size": [1, 1, 1]}}}
    table_within = {"objects": {"Table0": {"category": "table", "center": [0, 0, 0], "size": [1.149, 1, 1]}}}
    table_over = {"objects": {"Table0": {"category": "table", "center": [0, 0, 0], "size": [1.151, 1, 1]}}}
    assert converge.fidelity_errors(table_within, table_baseline) == []
    assert converge.fidelity_errors(table_over, table_baseline) == ["Table0"]
    other_within = {"objects": {"Storage0": {"category": "storage", "center": [0, 0, 0], "size": [1.349, 1, 1]}}}
    other_over = {"objects": {"Storage0": {"category": "storage", "center": [0, 0, 0], "size": [1.351, 1, 1]}}}
    assert converge.fidelity_errors(other_within, baseline) == []
    assert converge.fidelity_errors(other_over, baseline) == ["Storage0"]
    rotated = {"objects": {"Storage0": {**baseline["objects"]["Storage0"], "yaw": 90}}}
    assert converge.fidelity_errors(rotated, baseline) == []  # upstream has no rotation tolerance

    legacy_clamp = '''def _room_twin_clamp_fidelity(shell, baseline, max_horizontal=0.59):
    return shell


'''
    patched = converge_source.replace("def solve(shell, baseline, *, use_agent, max_rounds=6):\n",
                                     legacy_clamp + "def solve(shell, baseline, *, use_agent, max_rounds=6):\n", 1)
    patched = patched.replace("    current, moves, log = repair(shell)\n",
                              "    current, moves, log = repair(shell)\n"
                              "    current = _room_twin_clamp_fidelity(current, baseline)\n", 1)
    converge_path.write_text(patched, encoding="utf-8")
    install(upstream.checkout)
    migrated = converge_path.read_text(encoding="utf-8")
    assert "_room_twin_clamp_fidelity" not in migrated
    install(upstream.checkout)
    assert converge_path.read_text(encoding="utf-8") == migrated


def test_repeated_upstream_install_retains_layout_completion_guards(upstream):
    package = upstream.checkout / "src" / "litereality_agent"
    guarded = {
        "pipeline/scene_init/ingest/__init__.py": "layout_checkpoint_current",
        "pipeline/scene_init/reconstruct/__init__.py": "layout_checkpoint_current",
        "pipeline/scene_init/seed.py": "layout_checkpoint_current",
        "pipeline/realism_authoring/author/__init__.py": "layout_checkpoint_current",
        "pipeline/room_qc/publish/__init__.py": "layout_checkpoint_current",
    }
    before = {relative: (package / relative).read_bytes() for relative in guarded}
    assert all(marker in (package / relative).read_text(encoding="utf-8")
               for relative, marker in guarded.items())
    install(upstream.checkout)
    after = {relative: (package / relative).read_bytes() for relative in guarded}
    assert all(marker in (package / relative).read_text(encoding="utf-8")
               for relative, marker in guarded.items())
    assert before == after


def test_compiled_geometry_exporter_installation_is_idempotent(tmp_path):
    import install_upstream as installer

    package = tmp_path / "src" / "litereality_agent"
    compile_dir = package / "room_ops" / "compile"
    compile_dir.mkdir(parents=True)
    builder = compile_dir / "build_room.py"
    builder.write_text('''class RoomScene:
    def build(self):
        imported, mapping = self._load_shell()
        walls = [o for o in imported if o.type == "MESH" and re.match(r"Wall\\d+$", o.name)]
        floors = [o for o in imported if o.type == "MESH" and category_of(o.name) == "floor"]
        object_box_names = [
            o.name
            for o in imported
            if o.type == "MESH" and o not in walls and o not in floors and o.name not in mapping
        ]
        for o in walls + floors:
            move_to_collection(o, shell)
        n_thick = thicken_walls(walls, room_center, floor_tris=_floor_triangles(floors))
        n_cut = sum(cut_opening(op, wall) for op, wall in mapping.items())
        placed = self._place_all_assets()
        # bake shell transforms LAST so local coords == world metres (downstream)
        self._apply_shell_transforms()
    def _load_shell(self):
        pass
    def _build_shell_from_compact(self, S):
        if S.get("floor"):  # the floor polygon, kept faithful
            f = S["floor"]
        rm = S.get("root_matrix")
    def _place_in_box(self, glb_path, box_name):
        # the placeholder box is consumed; free its name for the asset handle
        bpy.data.objects.remove(box, do_unlink=True)
        coll = get_or_make_collection(COLL_OPEN if is_open else COLL_FURN)
        handle = self._wrap_handle(
            box_name, cat, roots, imported, coll, source=os.path.basename(glb_path)
        )
        return handle is not None
    def _wrap_handle(self, name, cat, roots, all_objs, coll, source=None):
        """Create a named empty parent for an asset and move it into a collection."""
        handle = bpy.data.objects.new(name, None)
        handle.empty_display_size = 0.1
        handle["room_id"] = name
        handle["category"] = cat
        if source:
            handle["source_glb"] = source
        coll.objects.link(handle)
    def _apply_blank_shell(self):
            if o.type == "MESH" and (re.match(r"Wall\\d+$", o.name) or o.name == "Floor0"):
                o.data.materials.append(mat)
''', encoding="utf-8")
    build = compile_dir / "build_from_room.py"
    build.write_text('''    if not out_glb.is_file():
        print(console.row("error", "Room.glb", f"missing   {detail}", "yellow"))
        return 1
''', encoding="utf-8")
    installer._install_compiled_geometry_exporter(package)
    first = build.read_text(encoding="utf-8")
    first_builder = builder.read_text(encoding="utf-8")
    assert "_room_twin_keep_apertures" in first_builder
    assert "_room_twin_parent_apertures(mapping)" in first_builder
    assert 'aperture.parent = handle' in first_builder
    assert 'aperture["room_id"]' not in first_builder
    assert "thicken_walls(visual_walls if self._room_twin_compact_shell else walls" in first_builder
    assert "def _room_twin_make_visual_walls" in first_builder
    assert "ceiling_mesh.from_pydata" in first_builder
    assert "self._apply_shell_transforms()" not in first_builder
    exporter = compile_dir / "room_twin_spatial_export.py"
    assert exporter.is_file()
    installer._install_compiled_geometry_exporter(package)
    assert build.read_text(encoding="utf-8") == first
    assert builder.read_text(encoding="utf-8") == first_builder
    assert first.count("# room-twin: compiled spatial evidence export v1") == 1
    assert "evaluated_depsgraph_get" in exporter.read_text(encoding="utf-8")


def test_deterministic_layout_candidate_within_upstream_limits_is_accepted_and_reported(
    monkeypatch, upstream
):
    import copy

    converge = importlib.import_module("litereality_agent.pipeline.scene_init.layout.converge")
    repair_module = importlib.import_module("litereality_agent.pipeline.scene_init.layout.repair")
    baseline = {"objects": {"Storage0": {"category": "storage", "center": [0, 0, 0], "size": [1, 1, 1]}}}
    shell = copy.deepcopy(baseline)
    proposed = copy.deepcopy(baseline)
    proposed["objects"]["Storage0"]["center"] = [0.145, 0, 0]
    monkeypatch.setattr(repair_module, "repair", lambda _shell: (copy.deepcopy(proposed), [], []))
    monkeypatch.setattr(converge, "check", lambda _shell: [])

    accepted, _moves, decisions, progress = converge.solve(shell, baseline, use_agent=False)
    assert accepted["objects"] == proposed["objects"]
    assert not any(item.get("action") == "fidelity_rejected" for item in decisions)
    assert progress["fidelity_errors"] == []
    assert progress["raw_deterministic_candidate"]["objects"]["Storage0"]["center"] == [0.145, 0, 0]

    stage = importlib.import_module("litereality_agent.pipeline.scene_init.layout.stage")
    repaired = copy.deepcopy(baseline)
    repaired["objects"]["Storage0"]["center"] = [0.59, 0, 0]
    repaired["objects"]["Storage0"]["size"] = [1, 0.679, 1]
    delta = stage._geometry_delta(baseline, repaired)["Storage0"]
    assert delta["horizontal_displacement_m"] == 0.59
    assert delta["dimension_delta_m"] == [0, -0.321, 0]


def test_materials_render_selector_failure_uses_visible_fallback(tmp_path):
    package = tmp_path / "src" / "litereality_agent"
    materials = package / "pipeline" / "realism_authoring" / "author" / "materials.py"
    materials.parent.mkdir(parents=True)
    materials.write_text(
        'PROMPT = """Material pass instructions.\\n\\n'
        'Finish with a table: key | textured with what | or left flat + the physical reason.\\n"""\\n',
        encoding="utf-8",
    )

    _install_material_render_recovery(package)
    patched = materials.read_text(encoding="utf-8")
    _install_material_render_recovery(package)

    assert materials.read_text(encoding="utf-8") == patched
    assert patched.count("ROOM TWIN RECOVERY: selector-safe material review v1") == 1
    assert "do not repeat that `render(target)` call" in patched
    assert "existing room or wall view and the object's reference image" in patched
    assert "do not claim a render was inspected when it was not" in patched


def test_experiment_config_across_drives(monkeypatch, tmp_path):
    from pathlib import PureWindowsPath
    import install_upstream

    monkeypatch.setattr(install_upstream, "HERE", tmp_path / "source")
    assert install_upstream._experiment_path(tmp_path / "pin") == "../source"
    source = PureWindowsPath("C:/room twin/experiment")
    checkout = PureWindowsPath("E:/private/upstream")
    monkeypatch.setattr(install_upstream, "HERE", source)
    assert checkout / install_upstream._experiment_path(checkout) == source
