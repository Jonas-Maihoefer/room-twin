"""Apply this PoC's TRELLIS adapter to the pinned LiteReality-Agent checkout.

Usage: python install_upstream.py PATH_TO_LITEREALITY_AGENT_CHECKOUT
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

PIN = "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1"
HERE = Path(__file__).resolve().parent


def _experiment_path(checkout: Path) -> str:
    """Keep colocated installs relocatable. Windows has no relative path between drives."""
    if HERE.drive.casefold() != checkout.drive.casefold():
        return HERE.as_posix()
    return os.path.relpath(HERE, checkout).replace(os.sep, "/")


def _replace_once(source: str, filename: str, old: str, new: str) -> str:
    count = source.count(old)
    if count != 1:
        raise RuntimeError(f"Expected one pinned source block in {filename}, found {count}.")
    return source.replace(old, new)


def install(checkout: Path) -> None:
    _install_adapter(checkout)
    from production_hooks import install_hooks
    install_hooks(checkout.resolve() / "src" / "litereality_agent")


def _install_adapter(checkout: Path) -> None:
    checkout = checkout.resolve()
    # Desktop environments may inject incomplete GIT_CONFIG_* overrides. They can make Git
    # reject an otherwise valid pinned checkout when invoked from Python.
    git_env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")}
    head = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        env=git_env,
    ).stdout.strip()
    if head != PIN:
        raise RuntimeError(f"LiteReality-Agent checkout must be pinned at {PIN}; found {head}.")

    package = checkout / "src" / "litereality_agent"
    registry = package / "models" / "registry.py"
    reconstruction = package / "pipeline" / "scene_init" / "reconstruct" / "flow.py"
    reconstruction_service = package / "pipeline" / "scene_init" / "reconstruct" / "service.py"
    reconstruction_stage = package / "pipeline" / "scene_init" / "reconstruct" / "__init__.py"
    scene_init_flow = package / "pipeline" / "scene_init" / "flow.py"
    runner = package / "pipeline" / "runner.py"
    cli = package / "cli.py"
    chair_repair = package / "pipeline" / "scene_init" / "reconstruct" / "mesh_qc" / "chair_repair.py"
    ingest_stage = package / "pipeline" / "scene_init" / "ingest" / "__init__.py"
    chair_clusters = package / "pipeline" / "scene_init" / "ingest" / "references" / "chair_clusters.py"
    opening_references = package / "pipeline" / "scene_init" / "ingest" / "references" / "opening_references.py"
    bbox_polish = package / "pipeline" / "scene_init" / "ingest" / "detect" / "bbox_polish.py"
    cpu_sources = (
        package / "models" / "device.py",
        package / "models" / "grounding_dino" / "service.py",
        package / "models" / "grounding_dino" / "worker.py",
    )
    for path in (
        registry,
        reconstruction,
        reconstruction_service,
        reconstruction_stage,
        scene_init_flow,
        runner,
        cli,
        chair_repair,
        ingest_stage,
        chair_clusters,
        opening_references,
        bbox_polish,
        *cpu_sources,
    ):
        if not path.is_file():
            raise RuntimeError(f"Pinned upstream file is missing: {path}")

    integration_installed = (
        "trellis_mode" in runner.read_text(encoding="utf-8")
        and "trellis_backend" in runner.read_text(encoding="utf-8")
        and "trellis_deployment" in runner.read_text(encoding="utf-8")
        and "TrellisRouterService" in registry.read_text(encoding="utf-8")
        and "Chair repair is temporarily unsupported in this PoC." in chair_repair.read_text(encoding="utf-8")
        and "gen3d_from_settings" in chair_repair.read_text(encoding="utf-8")
        and "chair_repair=True" not in chair_repair.read_text(encoding="utf-8")
        and "args.chair_qc or full" not in scene_init_flow.read_text(encoding="utf-8")
        and "chair repair is temporarily unsupported in this PoC" in scene_init_flow.read_text(encoding="utf-8")
        and "context.environment" in reconstruction_stage.read_text(encoding="utf-8")
        and "local TRELLIS fallback is disabled" in reconstruction.read_text(encoding="utf-8")
    )
    legacy_trellis_installed = (
        "trellis_mode" in runner.read_text(encoding="utf-8")
        and "Only the university RemoteTrellisService" in reconstruction_service.read_text(encoding="utf-8")
        and "local TRELLIS fallback is disabled" in reconstruction.read_text(encoding="utf-8")
    )
    router_trellis_installed = (
        "TrellisRouterService" in registry.read_text(encoding="utf-8")
        and "TRELLIS service must be created by the Room Twin backend router." in reconstruction_service.read_text(encoding="utf-8")
        and "local TRELLIS fallback is disabled" in reconstruction.read_text(encoding="utf-8")
    )
    cli_text = cli.read_text(encoding="utf-8")
    cli_defaults_patched = (
        'getattr(args, "chair_qc", False)' in cli_text
        and '"--chair-qc", dest="chair_qc", action="store_true", default=False,' in cli_text
        and "requesting automatic chair repair fails clearly" in cli_text
    )
    if router_trellis_installed and not integration_installed:
        if not cli_defaults_patched:
            cli.write_text(_patch_cli_defaults(cli_text, cli.name), encoding="utf-8")
        _upgrade_trellis_router(package, checkout)
        _install_cpu_backend(package)
        _install_model_integrations(package, checkout)
        _install_layout_fixes(package)
        _install_layout_checkpoint_policy(package)
        _install_pipeline_resume_recovery(package)
        _install_compiled_geometry_exporter(package)
        print(f"Refreshed installed TRELLIS backend router in {checkout}")
        return
    if legacy_trellis_installed and not integration_installed:
        if not cli_defaults_patched:
            cli.write_text(_patch_cli_defaults(cli_text, cli.name), encoding="utf-8")
        _upgrade_trellis_router(package, checkout)
        _install_cpu_backend(package)
        _install_model_integrations(package, checkout)
        _install_layout_fixes(package)
        _install_layout_checkpoint_policy(package)
        _install_pipeline_resume_recovery(package)
        _install_compiled_geometry_exporter(package)
        print(f"Migrated existing university TRELLIS checkout in {checkout}")
        return
    if integration_installed and not cli_defaults_patched:
        # Older installs already have all adapter changes, but their public CLI still enables
        # chair repair by default. Correct that file in place instead of reapplying every patch.
        cli_text = _patch_cli_defaults(cli_text, cli.name)
        cli.write_text(cli_text, encoding="utf-8")
        _upgrade_trellis_router(package, checkout)
        _install_cpu_backend(package)
        _install_model_integrations(package, checkout)
        _install_layout_fixes(package)
        _install_layout_checkpoint_policy(package)
        _install_pipeline_resume_recovery(package)
        _install_compiled_geometry_exporter(package)
        print(f"Updated LiteReality-Agent CLI defaults in {checkout}")
        return
    if integration_installed and cli_defaults_patched:
        _upgrade_trellis_router(package, checkout)
        _install_cpu_backend(package)
        _install_model_integrations(package, checkout)
        _install_layout_fixes(package)
        _install_layout_checkpoint_policy(package)
        _install_pipeline_resume_recovery(package)
        _install_compiled_geometry_exporter(package)
        print(f"University TRELLIS integration is already installed in {checkout}")
        return

    adapter = package / "models" / "trellis" / "remote_service.py"
    adapter.parent.mkdir(parents=True, exist_ok=True)
    source = (HERE / "trellis_service.py").read_text(encoding="utf-8")
    old_dir = "EXPERIMENT_DIR = Path(__file__).resolve().parent"
    if old_dir not in source:
        raise RuntimeError("Adapter dotenv path anchor changed; refusing a partial install.")
    source = source.replace(
        old_dir,
        f"EXPERIMENT_DIR = Path(__file__).resolve().parents[4] / {_experiment_path(checkout)!r}",
        1,
    )
    modal_source = (HERE / "trellis_modal_service.py").read_text(encoding="utf-8")
    modal_source = modal_source.replace(
        old_dir,
        f"EXPERIMENT_DIR = Path(__file__).resolve().parents[4] / {_experiment_path(checkout)!r}",
        1,
    )
    modal_adapter = package / "models" / "trellis" / "modal_service.py"
    modal_adapter.write_text(modal_source, encoding="utf-8")
    (package / "models" / "trellis" / "router.py").write_text(
        '"""Room Twin TRELLIS provider router."""\n'
        'from litereality_agent.models.trellis.modal_service import TrellisRouterService\n', encoding="utf-8")
    registry_text = registry.read_text(encoding="utf-8")
    start = registry_text.index("def gen3d_from_settings(")
    end = registry_text.index("\ndef detection_from_settings(", start)
    replacement = '''def gen3d_from_settings(settings: LiteRealitySettings | None = None):
    """Select the configured TRELLIS backend through the Room Twin adapter."""
    from litereality_agent.models.trellis.router import TrellisRouterService

    return TrellisRouterService()
'''
    registry_text = registry_text[:start] + replacement + registry_text[end + 1 :]

    reconstruction_text = reconstruction.read_text(encoding="utf-8")
    reconstruction_text = _replace_once(
        reconstruction_text,
        reconstruction.name,
        "if not reconstructor.using_service() and python is None:",
        "if not reconstructor.using_service():",
    )
    reconstruction_text = _replace_once(
        reconstruction_text,
        reconstruction.name,
        "staged, recon_dir, seed=seed\n",
        "staged, recon_dir, seed=seed, decimation=decimation\n",
    )
    reconstruction_text = reconstruction_text.replace(
        '''            print(f"[reconstruct] {exc}", flush=True)
            return plan''',
        '''            print(f"[reconstruct] {exc}", flush=True)
            raise''',
    )
    reconstruction_text = _replace_once(
        reconstruction_text,
        reconstruction.name,
        "            if not dst.exists() or dst.stat().st_mtime < ref.stat().st_mtime:\n                shutil.copy(ref, dst)\n",
        "            shutil.copy2(ref, dst)\n",
    )

    reconstruction_text = _replace_once(
        reconstruction_text,
        reconstruction.name,
        '    plan["backend"] = "local-launcher"',
        '    raise RuntimeError("The university TRELLIS API is required; local TRELLIS fallback is disabled.")\n'
        '    plan["backend"] = "local-launcher"',
    )

    reconstruction_service_text = reconstruction_service.read_text(encoding="utf-8")
    reconstruction_service_text = _replace_once(
        reconstruction_service_text,
        reconstruction_service.name,
        "    texture_size: int = 1024,\n",
        "    texture_size: int = 1024,\n    decimation: int = 50000,\n",
    )
    reconstruction_service_text = _replace_once(
        reconstruction_service_text,
        reconstruction_service.name,
        "items, out_dir=str(out_dir), seed=seed, simplify=simplify, texture_size=texture_size\n",
        "items, out_dir=str(out_dir), seed=seed, simplify=simplify, texture_size=texture_size,\n        decimation=decimation\n",
    )

    reconstruction_service_text = _replace_once(
        reconstruction_service_text,
        reconstruction_service.name,
        "    _SERVICE = service",
        '''    from litereality_agent.models.trellis.router import TrellisRouterService

    if not isinstance(service, TrellisRouterService):
        raise TypeError("TRELLIS service must be created by the Room Twin backend router.")
    _SERVICE = service''',
    )

    reconstruction_stage_text = reconstruction_stage.read_text(encoding="utf-8")
    complete_start = reconstruction_stage_text.index("def complete(context: RunContext) -> bool:")
    complete_end = reconstruction_stage_text.index("\n\ndef run(", complete_start)
    complete_code = "\n".join([
        "def complete(context: RunContext) -> bool:",
        '    """Reuse only when every routed reconstruction asset is complete."""',
        "    import os",
        "    from litereality_agent.models.trellis.router import TrellisRouterService",
        "    from unittest.mock import patch",
        "    from litereality_agent.pipeline.scene_init import paths as config",
        "    from litereality_agent.pipeline.scene_init.flow import _expected_by_branch, _missing_assets",
        "    from litereality_agent.pipeline.scene_init.reconstruct.flow import collect_references",
        "",
        '    root = context.object_root / "reconstructed_objs"',
        "    with patch.dict(os.environ, context.environment, clear=True):",
        "        config.set_scan(context.scan)",
        "        try:",
        "            expected = _expected_by_branch(context.scan)",
        "            refs = dict(collect_references(context.scan))",
        "        except (OSError, ValueError, KeyError, TypeError):",
        "            return False",
        "        trellis_expected = expected[\"trellis\"] or (sorted(refs) if not any(expected.values()) else [])",
        "        if set(trellis_expected) - refs.keys():",
        "            return False",
        "        if _missing_assets(context.scan, expected[\"procedural\"] + expected[\"openings\"]):",
        "            return False",
        "        if not trellis_expected:",
        "            if any(expected.values()):",
        "                return True",
        "            return False  # no route or reference can establish the orphan GLB's identity",
        "    service = TrellisRouterService()",
        "    for asset_id in trellis_expected:",
        "        try:",
        "            reference = refs[asset_id]",
        "            from litereality_agent.models.trellis.remote_service import _image_bytes, _sha256",
        "            data, _, _ = _image_bytes(reference)",
        '            output = root / f"{asset_id}.glb"',
        '            metadata = service._read_metadata(root / f"{asset_id}.trellis.json")',
        '            # Use the requested effective seed; stale metadata cannot validate itself.',
        '            seed = int(context.environment.get("TRELLIS_SEED", "42"))',
        "            if not service.cache_matches(metadata, output, _sha256(data), seed):",
        "                return False",
        "        except (OSError, ValueError, RuntimeError, KeyError):",
        "            return False",
        "    return True",
    ])
    reconstruction_stage_text = reconstruction_stage_text[:complete_start] + complete_code + reconstruction_stage_text[complete_end:]

    runner_text = runner.read_text(encoding="utf-8")
    runner_text = _replace_once(
        runner_text,
        runner.name,
        '            cache_options = {key: value for key, value in stage_options.items() if key != "force"}',
        '\n'.join([
            '            cache_options = {key: value for key, value in stage_options.items() if key != "force"}',
            '            if stage.name == "ingest":',
            '                settings = context.settings',
            '                cache_options["dino_backend"] = settings.dino_backend',
            '                cache_options["dino_model"] = settings.dino_model',
            '                cache_options["dino_embed_model"] = settings.dino_embed_model',
            '            if stage.name == "reconstruct":',
            '                from litereality_agent.models.trellis.remote_service import configured_mode',
            '                from litereality_agent.models.trellis.modal_service import configured_backend, configured_deployment_identity',
            '',
            '                cache_options["trellis_mode"] = configured_mode()[0]',
            '                cache_options["trellis_backend"] = configured_backend()',
            '                cache_options["trellis_deployment"] = configured_deployment_identity() if configured_backend() in {"modal", "auto"} else None',
        ]),
    )
    ingest_stage_text = ingest_stage.read_text(encoding="utf-8")
    ingest_stage_text = _replace_once(
        ingest_stage_text,
        ingest_stage.name,
        '    if options.get("force"):\n        args.extend(("--force-extract", "--force-crop", "--force-image-generation"))',
        '    if options.get("force"):\n'
        '        args.extend(("--force-extract", "--force-crop", "--force-image-generation", "--force-bbox-polish"))',
    )

    scene_init_flow_text = scene_init_flow.read_text(encoding="utf-8")
    scene_init_flow_text = _replace_once(
        scene_init_flow_text,
        scene_init_flow.name,
        "    args = parser.parse_args(argv)\n",
        "    args = parser.parse_args(argv)\n"
        "    if args.chair_qc:\n"
        '        parser.error("chair repair is temporarily unsupported in this PoC")\n',
    )

    # Explicit CPU DINO is quality-critical: model and RPC failures must reach the ingest
    # boundary. Other backends retain upstream fallback behavior.
    chair_text = chair_clusters.read_text(encoding="utf-8")
    chair_text = _replace_once(
        chair_text,
        chair_clusters.name,
        '    if not detector.embed_available():\n        return None\n'
        '    flat: list[Path] = []\n    spans: list[tuple[int, int]] = []\n'
        '    for paths in image_lists:\n        chosen = list(paths[:EMBED_VIEWS])\n'
        '        spans.append((len(flat), len(flat) + len(chosen)))\n        flat.extend(chosen)\n'
        '    if not flat:\n        return None',
        '    flat: list[Path] = []\n    spans: list[tuple[int, int]] = []\n'
        '    for paths in image_lists:\n        chosen = list(paths[:EMBED_VIEWS])\n'
        '        spans.append((len(flat), len(flat) + len(chosen)))\n        flat.extend(chosen)\n'
        '    if not flat:\n        return None\n'
        '    if not detector.embed_available():\n'
        '        if os.environ.get("LR_DINO_BACKEND", "").strip().lower() == "cpu":\n'
        '            raise RuntimeError("Explicit CPU DINOv2 embedding service is unavailable")\n'
        '        return None',
    )
    chair_text = _replace_once(
        chair_text,
        chair_clusters.name,
        '    except Exception as exc:  # noqa: BLE001 — fall back to CV features rather than crash init\n'
        '        print(f"  [chair-cluster] DINOv2 embed failed ({exc}); falling back to CV features", flush=True)\n'
        '        return None',
        '    except Exception as exc:  # noqa: BLE001\n'
        '        if os.environ.get("LR_DINO_BACKEND", "").strip().lower() == "cpu":\n'
        '            raise RuntimeError("Explicit CPU DINOv2 embedding failed") from exc\n'
        '        print(f"  [chair-cluster] DINOv2 embed failed ({exc}); falling back to CV features", flush=True)\n'
        '        return None',
    )
    opening_text = opening_references.read_text(encoding="utf-8")
    opening_text = _replace_once(
        opening_text,
        opening_references.name,
        '    except Exception:\n        return False\n    best_iou, best_box = 0.0, None',
        '    except Exception as exc:\n'
        '        import os\n'
        '        if os.environ.get("LR_DINO_BACKEND", "").strip().lower() == "cpu":\n'
        '            raise RuntimeError("Explicit CPU GroundingDINO opening refinement failed") from exc\n'
        '        return False\n'
        '    best_iou, best_box = 0.0, None',
    )
    bbox_text = bbox_polish.read_text(encoding="utf-8")
    bbox_text = _replace_once(
        bbox_text,
        bbox_polish.name,
        '    if not detector.available():\n        print(\n',
        '    if not detector.available():\n'
        '        if os.environ.get("LR_DINO_BACKEND", "").strip().lower() == "cpu":\n'
        '            raise RuntimeError("Explicit CPU GroundingDINO service is unavailable")\n'
        '        print(\n',
    )
    bbox_text = _replace_once(
        bbox_text,
        bbox_polish.name,
        '    key = hashlib.sha256(stamp.read_bytes()).hexdigest() if stamp.is_file() else None',
        '    key = hashlib.sha256(stamp.read_bytes()).hexdigest() if stamp.is_file() else None\n'
        '    import os\n'
        '    from litereality_agent.settings import load_settings\n'
        '    settings = load_settings()\n'
        '    identity = {"backend": settings.dino_backend, "detector_model": settings.dino_model,\n'
        '        "embedding_model": settings.dino_embed_model}\n'
        '    identity_key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()',
    )
    bbox_text = _replace_once(
        bbox_text,
        bbox_polish.name,
        '            if key is None or previous.get(\'crop_fingerprint\') != key:',
        '            if (key is None or previous.get(\'crop_fingerprint\') != key\n'
        '                    or previous.get("dino_identity") != identity\n'
        '                    or previous.get("dino_identity_key") != identity_key):',
    )
    bbox_text = _replace_once(
        bbox_text,
        bbox_polish.name,
        '        "crop_fingerprint": key,',
        '        "crop_fingerprint": key,\n'
        '        "dino_identity": identity,\n'
        '        "dino_identity_key": identity_key,',
    )
    repair_stage_start = scene_init_flow_text.index(
        '        if args.chair_qc or full:  # must follow TRELLIS — it repairs what TRELLIS made\n'
    )
    repair_stage_end = scene_init_flow_text.index("\n    def agent_branch(", repair_stage_start)
    scene_init_flow_text = (
        scene_init_flow_text[:repair_stage_start]
        + "        # Automatic chair repair is temporarily disabled in this PoC.\n"
        + scene_init_flow_text[repair_stage_end:]
    )

    cli_text = _patch_cli_defaults(cli_text, cli.name)

    repair_text = chair_repair.read_text(encoding="utf-8")
    begin = repair_text.index("    from litereality_agent.settings import load_settings\n", repair_text.index("def _trellis_one("))
    finish = repair_text.index("\n\ndef repair_scan(", begin)
    repaired_call = '''    from litereality_agent.models.registry import gen3d_from_settings

    service = gen3d_from_settings()
    generated = service.reconstruct(
        [ref_png],
        out_dir=str(out_glb.parent),
        asset_id=out_glb.stem,
        seed=seed,
        simplify=0.95,
        decimation=decimation,
    )
    return 0 if generated and Path(generated).is_file() else 1'''
    repair_text = repair_text[:begin] + repaired_call + repair_text[finish:]
    repair_text = _replace_once(
        repair_text,
        chair_repair.name,
        '    """QC every chair of ``scan``; repair the failing ones via image-regen + TRELLIS."""\n',
        '    """Chair repair is retained upstream but disabled in this PoC."""\n'
        '    raise RuntimeError("Chair repair is temporarily unsupported in this PoC.")\n',
    )

    runner.write_text(runner_text, encoding="utf-8")
    ingest_stage.write_text(ingest_stage_text, encoding="utf-8")
    chair_clusters.write_text(chair_text, encoding="utf-8")
    opening_references.write_text(opening_text, encoding="utf-8")
    bbox_polish.write_text(bbox_text, encoding="utf-8")

    # Validate every pinned replacement before changing the checkout.
    adapter.write_text(source, encoding="utf-8")
    modal_adapter.write_text(modal_source, encoding="utf-8")
    registry.write_text(registry_text, encoding="utf-8")
    reconstruction.write_text(reconstruction_text, encoding="utf-8")
    reconstruction_service.write_text(reconstruction_service_text, encoding="utf-8")
    reconstruction_stage.write_text(reconstruction_stage_text, encoding="utf-8")
    scene_init_flow.write_text(scene_init_flow_text, encoding="utf-8")
    runner.write_text(runner_text, encoding="utf-8")
    cli.write_text(cli_text, encoding="utf-8")
    chair_repair.write_text(repair_text, encoding="utf-8")
    # Bring a fresh install to the same effective router and stage-cache policy as
    # the upgrade path. Otherwise the next install changes runner.py and cache checks.
    _upgrade_trellis_router(package, checkout)
    _install_cpu_backend(package)
    _install_model_integrations(package, checkout)
    _install_layout_fixes(package)
    _install_layout_checkpoint_policy(package)
    _install_pipeline_resume_recovery(package)
    _install_compiled_geometry_exporter(package)
    print(f"Installed university TRELLIS adapter into {checkout}")
    print("The original upstream checkout now has local PoC integration edits.")


def _replace_idempotently(source: str, filename: str, old: str, new: str) -> str:
    """Apply one pinned-source edit once, and accept its exact installed form."""
    old_count, new_count = source.count(old), source.count(new)
    if new_count == 1:
        return source
    if old_count == 1 and new_count == 0:
        return source.replace(old, new, 1)
    raise RuntimeError(f"Expected one known source block in {filename}; refusing an ambiguous patch.")


def _patch_compiled_scene_builder(source: str, filename: str = "build_room.py") -> str:
    """Keep compact RoomPlan geometry measurable through compiled-scene assembly."""
    aperture_room_id = '            aperture["room_id"] = opening_name\n'
    if source.count(aperture_room_id) == 1:
        # bind_supports treats every room_id object as a support handle. The aperture marker is
        # semantic evidence owned by the Door/Window handle, not an independently bound support.
        source = source.replace(aperture_room_id, "", 1)
    elif source.count(aperture_room_id) > 1:
        raise RuntimeError(f"Found duplicate aperture-marker metadata in {filename}; refusing an ambiguous patch.")
    source = _replace_idempotently(
        source, filename,
        '        imported, mapping = self._load_shell()\n',
        '        imported, mapping = self._load_shell()\n'
        '        self._room_twin_compact_shell = isinstance(globals().get("SHELL"), dict) and bool((globals().get("SHELL") or {}).get("walls"))\n'
        '        self._room_twin_opening_to_wall = dict(mapping)\n',
    )
    source = _replace_idempotently(
        source, filename,
        '        floors = [o for o in imported if o.type == "MESH" and category_of(o.name) == "floor"]\n',
        '        floors = [o for o in imported if o.type == "MESH" and category_of(o.name) == "floor"]\n'
        '        ceilings = [o for o in imported if o.type == "MESH" and re.match(r"Ceiling\\d+$", o.name)]\n'
        '        visual_walls = self._room_twin_make_visual_walls(walls) if self._room_twin_compact_shell else []\n',
    )
    source = _replace_idempotently(
        source, filename,
        '            if o.type == "MESH" and o not in walls and o not in floors and o.name not in mapping\n',
        '            if o.type == "MESH" and o not in walls and o not in floors and o not in ceilings and o.name not in mapping\n',
    )
    source = _replace_idempotently(
        source, filename,
        '        for o in walls + floors:\n',
        '        for o in walls + floors + ceilings + visual_walls:\n',
    )
    source = _replace_idempotently(
        source, filename,
        '        n_thick = thicken_walls(walls, room_center, floor_tris=_floor_triangles(floors))\n',
        '        n_thick = thicken_walls(visual_walls if self._room_twin_compact_shell else walls, room_center, floor_tris=_floor_triangles(floors))\n',
    )
    source = _replace_idempotently(
        source, filename,
        '        n_cut = sum(cut_opening(op, wall) for op, wall in mapping.items())\n',
        '        n_cut = 0\n'
        '        for opening_name, wall_name in mapping.items():\n'
        '            semantic_cut = cut_opening(opening_name, wall_name)\n'
        '            visual_name = wall_name + "_Visual"\n'
        '            visual_cut = cut_opening(opening_name, visual_name) if bpy.data.objects.get(visual_name) is not None else True\n'
        '            n_cut += int(bool(semantic_cut) and bool(visual_cut))\n'
        '        self._room_twin_keep_apertures(mapping)\n',
    )
    source = _replace_idempotently(
        source, filename,
        '        placed = self._place_all_assets()\n',
        '        placed = self._place_all_assets()\n'
        '        self._room_twin_parent_apertures(mapping)\n',
    )
    source = _replace_idempotently(
        source, filename,
        '        # bake shell transforms LAST so local coords == world metres (downstream)\n'
        '        self._apply_shell_transforms()\n',
        '        # room-twin: retain semantic object frames for evaluated geometry evidence\n',
    )
    source = _replace_idempotently(
        source, filename,
        '    def _load_shell(self):\n',
        '''    def _room_twin_make_visual_walls(self, walls):
        """Build visible thick shells while retaining exact compact wall geometry for validation."""
        visual_walls = []
        for wall in walls:
            name = wall.name + "_Visual"
            existing = bpy.data.objects.get(name)
            if existing is not None:
                bpy.data.objects.remove(existing, do_unlink=True)
            visual = bpy.data.objects.new(name, wall.data.copy())
            bpy.context.scene.collection.objects.link(visual)
            visual.matrix_world = wall.matrix_world.copy()
            visual["category"] = "wall_visual"
            visual["semantic_role"] = "wall_visual"
            visual["source_wall"] = wall.name
            visual_walls.append(visual)
            wall.hide_render = True
        return visual_walls

    def _room_twin_keep_apertures(self, mapping):
        """Retain exact compact aperture geometry after its placeholder is replaced by a model."""
        for opening_name, wall_name in mapping.items():
            placeholder = bpy.data.objects.get(opening_name)
            if placeholder is None or placeholder.type != "MESH":
                continue
            name = opening_name + "_Aperture"
            existing = bpy.data.objects.get(name)
            if existing is not None:
                bpy.data.objects.remove(existing, do_unlink=True)
            aperture = bpy.data.objects.new(name, placeholder.data.copy())
            bpy.context.scene.collection.objects.link(aperture)
            aperture.matrix_world = placeholder.matrix_world.copy()
            aperture["category"] = "opening_aperture"
            aperture["semantic_role"] = "opening_aperture"
            aperture["attached_to"] = wall_name
            aperture.hide_render = True

    def _room_twin_parent_apertures(self, mapping):
        """Attach semantic aperture markers to replacement handles without moving them."""
        for opening_name, wall_name in mapping.items():
            aperture = bpy.data.objects.get(opening_name + "_Aperture")
            handle = bpy.data.objects.get(opening_name)
            if aperture is None or handle is None:
                continue
            world = aperture.matrix_world.copy()
            aperture.parent = handle
            aperture.matrix_world = world
            aperture["attached_to"] = wall_name
        bpy.context.view_layer.update()

    def _load_shell(self):
''',
    )
    source = _replace_idempotently(
        source, filename,
        '        if S.get("floor"):  # the floor polygon, kept faithful\n',
        '        if S.get("floor"):  # the floor polygon, kept faithful\n',
    )
    # Add a measured ceiling polygon from the same authoritative floor boundary.
    source = _replace_idempotently(
        source, filename,
        '        rm = S.get("root_matrix")\n',
        '''        if S.get("floor"):
            floor = S["floor"]
            ceiling_verts = [(v[0], v[1], cz) for v in floor["verts"]]
            ceiling_mesh = bpy.data.meshes.new("Ceiling0")
            ceiling_mesh.from_pydata(ceiling_verts, [], [tuple(face) for face in floor["faces"]])
            ceiling_mesh.update()
            ceiling = bpy.data.objects.new("Ceiling0", ceiling_mesh)
            ceiling["category"] = "ceiling"
            bpy.context.scene.collection.objects.link(ceiling)
            imported.append(ceiling)

        rm = S.get("root_matrix")
''',
    )
    source = _replace_idempotently(
        source, filename,
        '        # the placeholder box is consumed; free its name for the asset handle\n'
        '        bpy.data.objects.remove(box, do_unlink=True)\n'
        '        coll = get_or_make_collection(COLL_OPEN if is_open else COLL_FURN)\n'
        '        handle = self._wrap_handle(\n'
        '            box_name, cat, roots, imported, coll, source=os.path.basename(glb_path)\n'
        '        )\n'
        '        return handle is not None\n',
        '''        # Keep the semantic frame on the named root; evaluated child geometry remains in world space.
        target_matrix = box.matrix_world.copy()
        attached_to = self._room_twin_opening_to_wall.get(box_name) if is_open else None
        # the placeholder box is consumed; free its name for the asset handle
        bpy.data.objects.remove(box, do_unlink=True)
        coll = get_or_make_collection(COLL_OPEN if is_open else COLL_FURN)
        handle = self._wrap_handle(
            box_name, cat, roots, imported, coll, source=os.path.basename(glb_path),
            matrix_world=target_matrix, attached_to=attached_to,
        )
        aperture = bpy.data.objects.get(box_name + "_Aperture") if is_open else None
        if handle is not None and aperture is not None:
            aperture_world = aperture.matrix_world.copy()
            aperture.parent = handle
            aperture.matrix_world = aperture_world
        return handle is not None
''',
    )
    source = _replace_idempotently(
        source, filename,
        '    def _wrap_handle(self, name, cat, roots, all_objs, coll, source=None):\n'
        '        """Create a named empty parent for an asset and move it into a collection."""\n'
        '        handle = bpy.data.objects.new(name, None)\n'
        '        handle.empty_display_size = 0.1\n'
        '        handle["room_id"] = name\n'
        '        handle["category"] = cat\n'
        '        if source:\n'
        '            handle["source_glb"] = source\n'
        '        coll.objects.link(handle)\n',
        '    def _wrap_handle(self, name, cat, roots, all_objs, coll, source=None, matrix_world=None, attached_to=None):\n'
        '        """Create a named empty parent for an asset and move it into a collection."""\n'
        '        handle = bpy.data.objects.new(name, None)\n'
        '        handle.empty_display_size = 0.1\n'
        '        handle["room_id"] = name\n'
        '        handle["category"] = cat\n'
        '        if source:\n'
        '            handle["source_glb"] = source\n'
        '        if attached_to:\n'
        '            handle["attached_to"] = attached_to\n'
        '        coll.objects.link(handle)\n'
        '        if matrix_world is not None:\n'
        '            handle.matrix_world = matrix_world\n',
    )
    source = _replace_idempotently(
        source, filename,
        '            if o.type == "MESH" and (re.match(r"Wall\\d+$", o.name) or o.name == "Floor0"):\n',
        '            if o.type == "MESH" and (re.match(r"Wall\\d+(?:_Visual)?$", o.name) or re.match(r"Ceiling\\d+$", o.name) or o.name == "Floor0"):\n',
    )
    return source


def _install_compiled_geometry_exporter(package: Path) -> None:
    """Install the Blender evaluated-mesh exporter and call it after every room compile."""
    builder = package / "room_ops" / "compile" / "build_room.py"
    builder_source = _patch_compiled_scene_builder(builder.read_text(encoding="utf-8"), builder.name)
    builder.write_text(builder_source, encoding="utf-8")
    build = package / "room_ops" / "compile" / "build_from_room.py"
    exporter = package / "room_ops" / "compile" / "room_twin_spatial_export.py"
    source = build.read_text(encoding="utf-8")
    marker = "# room-twin: compiled spatial evidence export v1"
    if marker not in source:
        old = '''    if not out_glb.is_file():
        print(console.row("error", "Room.glb", f"missing   {detail}", "yellow"))
        return 1
'''
        new = old + '''
    # room-twin: compiled spatial evidence export v1
    # Measure the saved Blender scene in a fresh process. The sidecar includes the exact
    # Room.blend and room_layout.json digests and is required by the strict acceptance gate.
    blend_path = preview / "Room.blend"
    evidence_path = preview / "spatial_evidence.json"
    exporter_path = Path(__file__).with_name("room_twin_spatial_export.py")
    spatial = subprocess.run([
        blender, "-b", str(blend_path), "--python-exit-code", "1", "--python", str(exporter_path),
        "--", str(blend_path), str(preview / "room_layout.json"), str(preview / "manifest.json"), str(evidence_path),
    ], capture_output=True, text=True)
    if spatial.returncode or not evidence_path.is_file():
        evidence_path.unlink(missing_ok=True)
        print(console.row("error", "spatial evidence", spatial.stderr[-1000:] or "Blender exporter failed", "yellow"))
        return 1
'''
        source = _replace_idempotently(source, build.name, old, new)
        build.write_text(source, encoding="utf-8")
    source_exporter = HERE / "spatial_fidelity" / "blender_export.py"
    if not source_exporter.is_file():
        # Tests and relocations may override HERE before the moved package contains every file.
        source_exporter = Path(__file__).resolve().parent / "spatial_fidelity" / "blender_export.py"
    if not source_exporter.is_file():
        raise RuntimeError(f"Compiled geometry exporter source is missing: {source_exporter}")
    exporter.write_text(source_exporter.read_text(encoding="utf-8"), encoding="utf-8")


def _remove_layout_fidelity_clamp(source: str, filename: str) -> str:
    """Migrate the PR #47 clamp out of an already patched pinned checkout."""
    marker = "def _room_twin_clamp_fidelity(shell, baseline, max_horizontal=0.59):\n"
    if marker not in source:
        return source
    pattern = re.compile(
        r"^def _room_twin_clamp_fidelity\(shell, baseline, max_horizontal=0\.59\):\n"
        r"(?:^[ \t].*\n|^\n)*?"
        r"(?=^def solve\(shell, baseline, \*, use_agent, max_rounds=6\):\n)",
        re.MULTILINE,
    )
    source, count = pattern.subn("", source, count=1)
    if count != 1:
        raise RuntimeError(f"Found an ambiguous layout clamp block in {filename}; refusing migration.")
    invocation = "    current, moves, log = repair(shell)\n    current = _room_twin_clamp_fidelity(current, baseline)\n"
    if source.count(invocation) != 1:
        raise RuntimeError(f"Expected one layout clamp invocation in {filename}; refusing migration.")
    source = source.replace(invocation, "    current, moves, log = repair(shell)\n", 1)
    return source


def _install_layout_fixes(package: Path) -> None:
    """Fix the observed slab-height and legacy layout-review integration failures."""
    scene_flow = package / "pipeline" / "scene_init" / "flow.py"
    scene_flow_text = scene_flow.read_text(encoding="utf-8")
    scene_flow_text = _replace_idempotently(
        scene_flow_text,
        scene_flow.name,
        "MAX_PARALLEL_OBJECTS = 8",
        'MAX_PARALLEL_OBJECTS = max(1, int(os.environ.get("LR_MAX_PARALLEL_OBJECTS", "8")))',
    )
    scene_flow.write_text(scene_flow_text, encoding="utf-8")

    layout = package / "pipeline" / "scene_init" / "layout"
    adapter = layout / "adapter.py"
    stage = layout / "stage.py"
    validation = layout / "validation.py"
    agent = layout / "agent.py"
    converge = layout / "converge.py"

    _install_shell_geometry_fix(package)

    text = adapter.read_text(encoding="utf-8")
    text = _replace_idempotently(
        text, adapter.name,
        "floor_z = min((v[2] for v in verts), default=min(floor_y, default=0.0))",
        "floor_z = max((v[2] for v in verts), default=max(floor_y, default=0.0))",
    )
    adapter.write_text(text, encoding="utf-8")

    # Bump only the layout baseline identity so stale floor geometry is rebuilt from the same
    # extraction artifacts. Both the writer and validator use the same versioned key.
    version = b"\nroom-twin-layout-floor-top-v1"
    text = stage.read_text(encoding="utf-8")
    text = _replace_idempotently(
        text, stage.name,
        "hashlib.sha256(source.read_bytes()).hexdigest() if source.exists() else None",
        "hashlib.sha256(source.read_bytes() + " + repr(version) + ").hexdigest() if source.exists() else None",
    )
    stage.write_text(text, encoding="utf-8")
    text = stage.read_text(encoding="utf-8")
    old_baseline_guard = '''        source_key = hashlib.sha256(source.read_bytes() + b'\\nroom-twin-layout-floor-top-v1').hexdigest() if source.exists() else None
        if baseline_path.exists():
            saved = json.loads(baseline_path.read_text())
            if saved.get("source_key") != source_key:
                raise ValueError("Extraction baseline changed; re-extract before layout repair")
            baseline = saved["shell"]
'''
    new_baseline_guard = '''        raw_source_key = hashlib.sha256(source.read_bytes()).hexdigest() if source.exists() else None
        source_key = hashlib.sha256(source.read_bytes() + b'\\nroom-twin-layout-floor-top-v1').hexdigest() if source.exists() else None
        if baseline_path.exists():
            saved = json.loads(baseline_path.read_text())
            if saved.get("source_key") == raw_source_key:
                # The extraction bytes are unchanged; migrate only the derived floor surface.
                # Keep the saved original object geometry as the fidelity baseline.
                baseline = dict(saved["shell"])
                baseline.update({name: shell[name] for name in ("floor", "floor_z", "ceiling_z")})
                baseline_path.write_text(json.dumps({"source_key": source_key, "shell": baseline}, indent=2))
            elif saved.get("source_key") == source_key:
                baseline = saved["shell"]
            else:
                raise ValueError("Extraction baseline changed; re-extract before layout repair")
'''
    if "with backup.open" in text:
        if new_baseline_guard[new_baseline_guard.index("        if baseline_path.exists():"):] not in text:
            raise RuntimeError("Unexpected baseline guard after pre-layout backup")
    else:
        text = _replace_idempotently(text, stage.name, old_baseline_guard, new_baseline_guard)
    stage.write_text(text, encoding="utf-8")

    text = stage.read_text(encoding="utf-8")
    if "def _geometry_snapshot(shell):" not in text:
        text = _replace_idempotently(
        text, stage.name,
        "def run_layout(scan: str, *, scene_data_dir: str | Path | None = None,\n",
        '''def _geometry_snapshot(shell):
    return {key: {name: list(obj[name]) if name in {"center", "size"} else obj.get(name)
                  for name in ("center", "size", "yaw", "category") if name in obj}
            for key, obj in shell.get("objects", {}).items()}


def _geometry_delta(original, current):
    import math
    before, after = _geometry_snapshot(original), _geometry_snapshot(current)
    result = {}
    for key in sorted(set(before) | set(after)):
        old, new = before.get(key), after.get(key)
        if old is None or new is None:
            result[key] = {"status": "added" if old is None else "dropped",
                           "original": old, "final": new}
            continue
        center = new.get("center", [])
        source_center = old.get("center", [])
        size = new.get("size", [])
        source_size = old.get("size", [])
        result[key] = {
            "horizontal_displacement_m": round(math.dist(center[:2], source_center[:2]), 6),
            "vertical_displacement_m": round(center[2] - source_center[2], 6),
            "dimension_delta_m": [round(a - b, 6) for a, b in zip(size, source_size)],
            "original": old, "final": new,
        }
    return result


def _cumulative_geometry_changes(original, current):
    deltas = _geometry_delta(original, current)
    moved = [key for key, value in deltas.items()
             if value.get("status") in {"added", "dropped"}
             or value.get("horizontal_displacement_m", 0) > 1e-6
             or abs(value.get("vertical_displacement_m", 0)) > 1e-6]
    resized = [key for key, value in deltas.items()
               if value.get("status") in {"added", "dropped"}
               or any(abs(v) > 1e-6 for v in value.get("dimension_delta_m", []))]
    return {"moved": moved, "resized": resized, "details": deltas}


def run_layout(scan: str, *, scene_data_dir: str | Path | None = None,
''',
        )
    if "def _cumulative_geometry_changes(original, current):" not in text:
        cumulative = '''\n\ndef _cumulative_geometry_changes(original, current):
    deltas = _geometry_delta(original, current)
    moved = [key for key, value in deltas.items()
             if value.get("status") in {"added", "dropped"}
             or value.get("horizontal_displacement_m", 0) > 1e-6
             or abs(value.get("vertical_displacement_m", 0)) > 1e-6]
    resized = [key for key, value in deltas.items()
               if value.get("status") in {"added", "dropped"}
               or any(abs(v) > 1e-6 for v in value.get("dimension_delta_m", []))]
    return {"moved": moved, "resized": resized, "details": deltas}
'''
        anchor = "    return result\n\n\ndef run_layout(scan: str, *, scene_data_dir: str | Path | None = None,\n"
        if text.count(anchor) != 1:
            raise RuntimeError(f"Expected layout diagnostics anchor once in {stage.name}; refusing migration.")
        text = text.replace(anchor, "    return result" + cumulative + "\n\ndef run_layout(scan: str, *, scene_data_dir: str | Path | None = None,\n", 1)
    text = text.replace('"cumulative_from_original": _geometry_delta(baseline, shell)',
                        '"cumulative_from_original": _cumulative_geometry_changes(baseline, shell)')
    text = text.replace('"cumulative_from_original": _geometry_delta(baseline, repaired)',
                        '"cumulative_from_original": _cumulative_geometry_changes(baseline, repaired)')
    text = _replace_idempotently(
        text, stage.name,
        '            summary = {"before": 0, "after": 0, "moved": [], "resized": [], "dropped": []}\n',
        '''            snapshot = _geometry_snapshot(shell)
            summary = {"before": 0, "after": 0, "moved": [], "resized": [], "dropped": [],
                       "repair_decision": "not_needed",
                       "geometry": {"original_extracted": _geometry_snapshot(baseline),
                                    "invocation_input": snapshot, "raw_proposed": snapshot,
                                    "accepted_repaired": snapshot, "final": snapshot,
                                    "cumulative_from_original": _cumulative_geometry_changes(baseline, shell)}}
''',
    )
    text = _replace_idempotently(
        text, stage.name,
        '                  "remaining": [str(v) for v in after], **progress, "decisions": actions}\n',
        '''                  "remaining": [str(v) for v in after], **progress, "decisions": actions}
        proposed = progress.get("raw_deterministic_candidate", repaired)
        report["repair_decision"] = ("rejected" if any(
            item.get("action") == "fidelity_rejected" for item in actions) else "accepted")
        report["geometry"] = {"original_extracted": _geometry_snapshot(baseline),
                              "invocation_input": _geometry_snapshot(shell),
                              "raw_proposed": _geometry_snapshot(proposed),
                              "accepted_repaired": _geometry_snapshot(repaired),
                              "final": _geometry_snapshot(repaired),
                              "cumulative_from_original": _cumulative_geometry_changes(baseline, repaired)}
''',
    )
    text = _replace_idempotently(
        text, stage.name,
        '''            drawn = _visualize(scan, shell, shell, scene_data_dir, violations_before=found,
                               violations_after=found, actions=[], mode="nothing to repair")
''',
        '''            baseline_violations = check(baseline)
            drawn = _visualize(scan, baseline, shell, scene_data_dir,
                               violations_before=baseline_violations,
                               violations_after=found, actions=[],
                               mode="cumulative from original extraction")
''',
    )
    stage.write_text(text, encoding="utf-8")

    text = validation.read_text(encoding="utf-8")
    text = _replace_idempotently(
        text, validation.name,
        "hashlib.sha256(source.read_bytes()).hexdigest() if source.is_file() else None",
        "hashlib.sha256(source.read_bytes() + " + repr(version) + ").hexdigest() if source.is_file() else None",
    )
    validation.write_text(text, encoding="utf-8")

    # Use the approved Deep Agents + LiteLLM path for the one per-object review. The JSON
    # proposal still passes through upstream parsing, bounded-action checks and geometry gates.
    text = agent.read_text(encoding="utf-8")
    old = '''    try:
        done = subprocess.run(
            ["claude", "-p", prompt, "--output-format", "text", "--model", model,
             "--allowed-tools", "Read"],
            capture_output=True, text=True, timeout=TIMEOUT)
    except (subprocess.TimeoutExpired, OSError):
        return {"action": "none", "why": "agent timed out"}
    text = (done.stdout or "").strip()
'''
    new = '''    try:
        from lr_deepagents.layout_review import review_layout
        text = review_layout(prompt, context["reference_images"], read_root=batch_dir)
    except Exception as exc:
        return {"action": "none", "why": f"layout reviewer failed ({type(exc).__name__})"}
'''
    text = _replace_idempotently(text, agent.name, old, new)
    text = _replace_idempotently(
        text, agent.name,
        "    if not isinstance(out, dict) or done.returncode:\n",
        "    if not isinstance(out, dict):\n",
    )
    agent.write_text(text, encoding="utf-8")

    # One bounded review per object per layout pass avoids repeating unchanged provider calls.
    text = converge.read_text(encoding="utf-8")
    text = _remove_layout_fidelity_clamp(text, converge.name)
    text = _replace_idempotently(
        text, converge.name,
        "    current, moves, log = repair(shell)\n",
        "    current, moves, log = repair(shell)\n    raw_deterministic_candidate = copy.deepcopy(current)\n",
    )
    text = _replace_idempotently(
        text, converge.name,
        "    return current, moves, log, {'agent_calls': calls, 'stop_reason': stop,\n"
        "                                'fidelity_errors': fidelity_errors(current, baseline)}\n",
        "    return current, moves, log, {'agent_calls': calls, 'stop_reason': stop,\n"
        "                                'fidelity_errors': fidelity_errors(current, baseline),\n"
        "                                'raw_deterministic_candidate': raw_deterministic_candidate}\n",
    )
    text = _replace_idempotently(
        text, converge.name,
        "    calls = 0\n    stalled_rounds = 0\n",
        "    calls = 0\n    reviewed_objects = set()\n    stalled_rounds = 0\n",
    )
    text = text.replace("            if oid in reviewed_objects:\n                continue\n            reviewed_objects.add(oid)\n", "")
    if "review_key =" not in text:
        text = _replace_once(text, converge.name, "            calls += 1\n",
            "            review_key = (oid, repr(current['objects']), repr(feedback.get(oid, [])[-1:]))\n"
            "            if review_key in reviewed_objects:\n                continue\n"
            "            reviewed_objects.add(review_key)\n            calls += 1\n")
    adapter = converge.with_name("adapter.py")
    if adapter.exists():
        source = adapter.read_text(encoding="utf-8")
        if "seen_layout_ids" not in source:
            source = _replace_once(source, adapter.name,
                "    for entry in load_objects(scene_data_dir):",
                """    seen_layout_ids = set()
    for index, entry in enumerate(load_objects(scene_data_dir)):
        members = [m.get("object_type") for m in entry.get("merged_members") or []]
        for identity in [entry.get("object_type") or entry.get("mesh_id"), *members]:
            if not isinstance(identity, str) or not identity.strip() or identity.casefold() in seen_layout_ids:
                raise ValueError(f"Missing or duplicate layout ID {identity!r} at extraction row {index}")
            seen_layout_ids.add(identity.casefold())""")
            adapter.write_text(source, encoding="utf-8")
    converge.write_text(text, encoding="utf-8")


def _install_shell_geometry_fix(package: Path) -> None:
    """Use mesh-local bounds as well as transforms when extracting semantic boxes."""
    extract = package / "room_ops" / "export" / "extract_shell.py"
    source = extract.read_text(encoding="utf-8")
    old = '''def box_frame(o, prefer_long=True):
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
'''
    new = '''def box_frame(o, prefer_long=True, center_on_plane=False):
    # RoomPlan USDZ meshes may carry their measured dimensions in vertices, with an
    # unscaled transform. Others use a unit box and encode size in transform scale.
    # Combine both so either representation, including parent transforms, is preserved.
    coords = [v.co for v in o.data.vertices]
    if coords:
        lo = [min(float(v[i]) for v in coords) for i in range(3)]
        hi = [max(float(v[i]) for v in coords) for i in range(3)]
        local_size = [hi[i] - lo[i] for i in range(3)]
        local_center = Vector(tuple((lo[i] + hi[i]) / 2 for i in range(3)))
    else:
        local_size = [1.0, 1.0, 1.0]
        local_center = Vector((0.0, 0.0, 0.0))
    cols = [o.matrix_world.to_3x3().col[i] for i in range(3)]
    L = [cols[i].length * local_size[i] for i in range(3)]
    vert = max(range(3), key=lambda i: abs(cols[i].normalized().z))
    horis = [i for i in range(3) if i != vert]
    if prefer_long:
        wi, di = horis if L[horis[0]] >= L[horis[1]] else horis[::-1]
    else:
        wi, di = horis[0], horis[1]
    if center_on_plane:
        # Wall mesh bounds can be asymmetric around their RoomPlan transform origin,
        # including around openings. Preserve the measured transform for plan endpoints.
        local_center[wi] = 0.0
        local_center[di] = 0.0
    up = cols[vert].normalized()
    if up.z < 0:
        up = -up
    wdir = Vector((cols[wi].x, cols[wi].y, 0.0))
    if wdir.length < 1e-6:
        wdir = Vector((1.0, 0.0, 0.0))
    wdir.normalize()
    center = o.matrix_world @ local_center
    return center, up, wdir, up.cross(wdir), L[wi], L[di], L[vert]
'''
    source = _replace_idempotently(source, extract.name, old, new)
    old_call = '    c, up, wdir, ddir, W, D, H = box_frame(o)\n'
    new_call = ('    center_on_plane = bool(re.match(r"Wall\\d+$", name))\n'
                '    c, up, wdir, ddir, W, D, H = box_frame(o, center_on_plane=center_on_plane)\n')
    source = _replace_idempotently(source, extract.name, old_call, new_call)
    extract.write_text(source, encoding="utf-8")

    export = package / "room_ops" / "export" / "export_room.py"
    source = export.read_text(encoding="utf-8")
    old = "    shell = extract_shell_json(usdz)\n"
    new = ("    shell = extract_shell_json(usdz)\n"
           "    (roomdir / \"semantic_shell.json\").write_text(\n"
           "        json.dumps(shell, indent=2), encoding=\"utf-8\")\n")
    source = _replace_idempotently(source, export.name, old, new)
    export.write_text(source, encoding="utf-8")


def _install_layout_checkpoint_policy(package: Path) -> None:
    """Restore pinned upstream repair limits and fingerprint accepted layout checkpoints."""
    converge = package / "pipeline" / "scene_init" / "layout" / "converge.py"
    converge_text = converge.read_text(encoding="utf-8")
    strict_marker = "# room-twin: seed spatial fidelity limit v2"
    legacy_marker = "# room-twin: seed spatial fidelity limit v1"
    strict_check = "math.dist(obj['center'][:2], old['center'][:2]) > 0.005"
    upstream_check = "math.dist(obj['center'][:2], old['center'][:2]) > 0.6"
    markers = [marker for marker in (strict_marker, legacy_marker) if marker in converge_text]
    if markers:
        if len(markers) != 1 or converge_text.count(strict_check) != 1:
            raise RuntimeError("Installed layout fidelity patch is ambiguous; refusing to guess its state.")
        converge_text = converge_text.replace(strict_check, upstream_check, 1)
        converge_text = converge_text.replace(markers[0] + "\n", "", 1)
    elif strict_check in converge_text:
        raise RuntimeError("Found an unmarked 5 mm layout restriction; refusing an ambiguous migration.")
    if converge_text.count(upstream_check) != 1:
        raise RuntimeError("Pinned upstream 0.60 m horizontal layout check is missing or ambiguous.")
    converge.write_text(converge_text, encoding="utf-8")

    stage = package / "pipeline" / "scene_init" / "layout" / "stage.py"
    text = stage.read_text(encoding="utf-8")
    if "with backup.open" not in text and "backup = pkl.with_suffix" in text:
        text = _replace_once(text, stage.name, """        backup = pkl.with_suffix(".pre_layout.pkl")
        if not backup.exists():
            backup.write_bytes(pkl.read_bytes())
""", "")
        text = _replace_once(text, stage.name, '        if baseline_path.exists():',
            """        backup = pkl.with_suffix(".pre_layout.pkl")
        if source.is_file():
            # A box merge may have changed objects.pkl after extraction. Preserve
            # that exact first layout input, never a later repaired position.
            if baseline_path.exists():
                prior = json.loads(baseline_path.read_text(encoding="utf-8"))
                expected = prior.get("pre_layout_sha256", raw_source_key)
            else:
                expected = _checkpoint_hash(pkl)
            if backup.exists() and _checkpoint_hash(backup) != expected:
                raise ValueError("Unrelated pre-layout backup; preserve and re-extract in a fresh directory")
            if not backup.exists():
                original = source if expected == raw_source_key else pkl
                if _checkpoint_hash(original) != expected:
                    raise ValueError("Original pre-layout input missing; re-extract in a fresh directory")
                with backup.open("xb") as stream:
                    stream.write(original.read_bytes())
        if baseline_path.exists():""")
        text = text.replace('{"source_key": source_key, "shell": shell}',
                            '{"source_key": source_key, "shell": shell, "pre_layout_sha256": _checkpoint_hash(backup)}')
    checkpoint_markers = (
        "# room-twin: corrected layout checkpoint provenance v1",
        "# room-twin: corrected layout checkpoint provenance v2",
        "# room-twin: corrected layout checkpoint provenance v3",
    )
    found = [marker for marker in checkpoint_markers if marker in text]
    if len(found) > 1:
        raise RuntimeError("Installed layout checkpoint helpers are ambiguous; refusing migration.")
    if found:
        text = text[:text.index(found[0])].rstrip() + "\n"
    helper = '''

# room-twin: corrected layout checkpoint provenance v3
LAYOUT_CHECKPOINT_POLICY = "room-twin-layout-v3"
LAYOUT_CORRECTION_POLICY = {
    "horizontal_m": 0.60,
    "vertical_m": 0.08,
    "dimension_relative": {"tables_desks_chairs_sofas_beds": 0.15, "other_categories": 0.35},
    "rotation_limit": None,
}

def _checkpoint_hash(path):
    import hashlib
    from pathlib import Path
    path = Path(path)
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None

def _architecture(root, baseline):
    import hashlib, os
    extracted = (root / "objects.extracted.pkl").read_bytes()
    if baseline["source_key"] != hashlib.sha256(extracted + b"\\nroom-twin-layout-floor-top-v1").hexdigest():
        raise ValueError("Extraction changed; re-extract before layout")
    return {
        "policy": "blender-z-up-metres/floor-top-v1/wall-0.16/plate-0.30",
        "snap": os.environ.get("AEO_NO_FLOOR_SNAP") != "1",
        "sha256": [_checkpoint_hash_required(root / name) for name in ("walls.pkl", "wall_holes.pkl", "floor.pkl")],
    }

def _checkpoint_hash_required(path):
    value = _checkpoint_hash(path)
    if not value:
        raise ValueError(f"Missing layout input {path.name}")
    return value

def _architecture_current(root, baseline, record):
    current = _architecture(root, baseline)
    if "architecture" in record:
        return record["architecture"] == current
    # Frozen Office Room v3 exception. Never migrate by trusting arbitrary live files.
    return (current["snap"] and _checkpoint_hash(root / "layout_report.json") ==
            "bda2c60de00682a5ddeac31b7799192a824669185d28266e3fad3ae21f808598"
            and current["sha256"] == [
                "3aef5e885e19795d8893450fdbf610c2c5ce478ff4b7003f57799699c2190546",
                "04eeaa17acb5970304f4d7c28a011ac968f619404794fe9c8f5da28b0d47254d",
                "8b7388f0dba165a4a292eb8f89361f1d61d9c91eeae2554583664ab7602d023e"])

def _record_layout_checkpoint(scene_data_dir, report):
    from pathlib import Path
    root = Path(scene_data_dir)
    baseline_path = root / "layout_baseline.json"
    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        report["layout_checkpoint"] = {
            "policy": LAYOUT_CHECKPOINT_POLICY,
            "correction_policy": LAYOUT_CORRECTION_POLICY,
            "architecture": _architecture(root, baseline),
            "baseline_source_key": baseline["source_key"],
            "baseline_sha256": _checkpoint_hash(baseline_path),
            "extraction_sha256": _checkpoint_hash(root / "objects.extracted.pkl"),
            "pre_layout_sha256": _checkpoint_hash(root / "objects.pre_layout.pkl"),
            "accepted_objects_sha256": _checkpoint_hash(root / "objects.pkl"),
            "accepted_shell_sha256": _checkpoint_hash(root / "layout_shell.json"),
        }
    except (OSError, ValueError, KeyError, TypeError):
        report.pop("layout_checkpoint", None)

def layout_checkpoint_current(scene_data_dir):
    from pathlib import Path
    root = Path(scene_data_dir)
    try:
        record = json.loads((root / "layout_report.json").read_text(encoding="utf-8"))["layout_checkpoint"]
        baseline = json.loads((root / "layout_baseline.json").read_text(encoding="utf-8"))
        hashes = (record.get("baseline_sha256"), record.get("extraction_sha256"),
                  record.get("pre_layout_sha256"), record.get("accepted_objects_sha256"),
                  record.get("accepted_shell_sha256"))
        return (record.get("policy") == LAYOUT_CHECKPOINT_POLICY
                and record.get("correction_policy") == LAYOUT_CORRECTION_POLICY
                and all(isinstance(value, str) and len(value) == 64 for value in hashes)
                and _architecture_current(root, baseline, record)
                and record.get("baseline_source_key") == baseline.get("source_key")
                and record.get("baseline_sha256") == _checkpoint_hash(root / "layout_baseline.json")
                and record.get("extraction_sha256") == _checkpoint_hash(root / "objects.extracted.pkl")
                and record.get("pre_layout_sha256") == _checkpoint_hash(root / "objects.pre_layout.pkl")
                and record.get("accepted_objects_sha256") == _checkpoint_hash(root / "objects.pkl")
                and record.get("accepted_shell_sha256") == _checkpoint_hash(root / "layout_shell.json"))
    except (OSError, ValueError, KeyError, TypeError):
        return False
'''
    text += helper
    # Stamp only successful layout outcomes; reports from failed/rejected repairs stay untrusted.
    text = _replace_idempotently(text, stage.name,
        '            _publish_shell(shell, scene_data_dir, [])\n'
        '            baseline_violations = check(baseline)\n',
        '            _publish_shell(shell, scene_data_dir, [])\n'
        '            _record_layout_checkpoint(scene_data_dir, summary)\n'
        '            baseline_violations = check(baseline)\n')
    text = _replace_idempotently(text, stage.name,
        '        _publish_shell(repaired, scene_data_dir, changed["dropped"])\n        drawn = _visualize',
        '        _publish_shell(repaired, scene_data_dir, changed["dropped"])\n'
        '        if not after and not progress.get("fidelity_errors"):\n'
        '            _record_layout_checkpoint(scene_data_dir, report)\n'
        '        drawn = _visualize')
    stage.write_text(text, encoding="utf-8")

    ingest = package / "pipeline" / "scene_init" / "ingest" / "__init__.py"
    text = ingest.read_text(encoding="utf-8")
    start = text.index("def complete(context: RunContext) -> bool:")
    end = text.index("\n\ndef run(", start)
    replacement = '''def complete(context: RunContext) -> bool:
    root = context.object_root / "object_init"
    if not ((root / "object_init_summary.json").is_file()
            and (root / "object_refs" / context.scan).is_dir()):
        return False
    from litereality_agent.pipeline.scene_init.layout.stage import layout_checkpoint_current
    from litereality_agent.pipeline.scene_init.layout.validation import inspect_layout
    from litereality_agent.pipeline.scene_init.ingest import merge_boxes
    scene = root / "input" / "scene_data" / context.scan
    return (layout_checkpoint_current(scene)
            and merge_boxes.policy_current(scene)
            and inspect_layout(scene)["passed"])
'''
    text = text[:start] + replacement + text[end:]
    ingest.write_text(text, encoding="utf-8")

    # A caller may start directly at seed/author/publish. Guard each prerequisite's own
    # completion check too, since PipelineRunner may auto-reuse a complete prerequisite.
    for relative in (
        "pipeline/scene_init/reconstruct/__init__.py",
        "pipeline/scene_init/seed.py",
        "pipeline/realism_authoring/author/__init__.py",
        "pipeline/room_qc/publish/__init__.py",
    ):
        path = package / relative
        text = path.read_text(encoding="utf-8")
        start = text.index("def complete(context: RunContext) -> bool:")
        end = text.index("\n\ndef run(", start)
        public_complete = text[start:end]
        if "if not layout_checkpoint_current" in public_complete:
            migrated = public_complete.replace(
                '    import os\n    from unittest.mock import patch\n'
                '    from litereality_agent.pipeline.scene_init import paths\n'
                '    from litereality_agent.pipeline.scene_init.layout.stage import layout_checkpoint_current\n'
                '    with patch.dict(os.environ, context.environment, clear=True):\n'
                '        if not layout_checkpoint_current(paths.scene_data_dir(context.scan)):\n'
                '            return False\n',
                '    from litereality_agent.pipeline.scene_init.layout.stage import layout_checkpoint_current\n'
                '    scene = context.object_root / "object_init" / "input" / "scene_data" / context.scan\n'
                '    if not layout_checkpoint_current(scene):\n'
                '        return False\n',
            )
            if migrated != public_complete:
                path.write_text(text[:start] + migrated + text[end:], encoding="utf-8")
            continue

        # A previous installer version could leave the helper behind while a later
        # reconstruction-cache patch rewrote the public complete() function. Remove
        # that stale helper, then wrap the current implementation again.
        helper_start = text.find("def _room_twin_original_complete(context: RunContext) -> bool:")
        if helper_start >= 0:
            helper_end = text.index("\ndef complete(context: RunContext) -> bool:", helper_start)
            text = text[:helper_start] + text[helper_end + 1:]
            start = text.index("def complete(context: RunContext) -> bool:")
            end = text.index("\n\ndef run(", start)
        original = text[start:end].replace(
            "def complete(context: RunContext) -> bool:",
            "def _room_twin_original_complete(context: RunContext) -> bool:", 1)
        wrapper = '''

def complete(context: RunContext) -> bool:
    from litereality_agent.pipeline.scene_init.layout.stage import layout_checkpoint_current
    scene = context.object_root / "object_init" / "input" / "scene_data" / context.scan
    if not layout_checkpoint_current(scene):
        return False
    return _room_twin_original_complete(context)
'''
        text = text[:start] + original + wrapper + text[end:]
        path.write_text(text, encoding="utf-8")


def _patch_reconstruction_completion(source: str) -> str:
    """Apply effective-request cache validation to an already installed checkout."""
    start = source.index("def complete(context: RunContext) -> bool:")
    end = source.index("\n\ndef run(", start)
    replacement = '''def complete(context: RunContext) -> bool:
    """Reuse only when every routed reconstruction asset is complete."""
    import os
    from litereality_agent.models.trellis.router import TrellisRouterService
    from unittest.mock import patch
    from litereality_agent.pipeline.scene_init import paths as config
    from litereality_agent.pipeline.scene_init.flow import _expected_by_branch, _missing_assets
    from litereality_agent.pipeline.scene_init.reconstruct.flow import collect_references

    root = context.object_root / "reconstructed_objs"
    with patch.dict(os.environ, context.environment, clear=True):
        config.set_scan(context.scan)
        try:
            expected = _expected_by_branch(context.scan)
            import json
            from litereality_agent.room_ops.compile.preview_identity import asset_name
            routed = config.work_root() / "routing" / "routing_manifest.json"
            if routed.is_file():
                rows = json.loads(routed.read_text(encoding="utf-8"))["scans"][context.scan]
                ids = [asset_name(row["name"]).casefold() for row in rows]
                if (len(ids) != len(set(ids)) or any(row["route"] not in ("trellis", "procedural") for row in rows)
                        or set(ids).intersection(name.casefold() for name in expected["openings"])):
                    return False
            references = list(collect_references(context.scan))
            refs = dict(references)
            if len(references) != len({asset_name(key).casefold() for key in refs}):
                return False
        except (OSError, ValueError, KeyError, TypeError):
            return False
        trellis_expected = expected["trellis"] or (sorted(refs) if not any(expected.values()) else [])
        if set(trellis_expected) - refs.keys():
            return False
        if any((root / f"{name}.glb").exists() for name in expected["procedural"] + expected["openings"]):
            return False
        if _missing_assets(context.scan, expected["procedural"] + expected["openings"]):
            return False
        if not trellis_expected:
            if any(expected.values()):
                return True
            return False  # no route or reference can establish the orphan GLB's identity
        service = TrellisRouterService()
    for asset_id in trellis_expected:
        try:
            reference = refs[asset_id]
            from litereality_agent.models.trellis.remote_service import _image_bytes, _sha256
            data, _, _ = _image_bytes(reference)
            output = root / f"{asset_id}.glb"
            metadata = service._read_metadata(root / f"{asset_id}.trellis.json")
            # The request seed is authoritative; metadata cannot validate itself.
            seed = int(context.environment.get("TRELLIS_SEED", "42"))
            if not service.cache_matches(metadata, output, _sha256(data), seed):
                return False
        except (OSError, ValueError, RuntimeError, KeyError):
            return False
    return True'''
    helper_start = source.find("def _room_twin_original_complete(context: RunContext) -> bool:")
    if helper_start >= 0:
        helper_end = source.index("\ndef complete(context: RunContext) -> bool:", helper_start)
        public_end = source.index("\n\ndef run(", helper_end + 1)
        public_complete = source[helper_end + 1:public_end]
        if "if not layout_checkpoint_current" in public_complete:
            guarded = replacement.replace(
                "def complete(context: RunContext) -> bool:",
                "def _room_twin_original_complete(context: RunContext) -> bool:", 1)
            return source[:helper_start] + guarded + "\n" + source[helper_end:]
    return source[:start] + replacement + source[end:]


def _upgrade_trellis_router(package: Path, checkout: Path) -> None:
    """Install the current provider router on a clean or previously university-patched pin."""
    adapters = package / "models" / "trellis"
    adapters.mkdir(parents=True, exist_ok=True)
    # Relocation checks may invoke the installer from a moved/partial experiment directory.
    # Refresh the already-installed relative paths without overwriting adapters when sources
    # are not present at the new location.
    if not (HERE / "trellis_service.py").is_file() or not (HERE / "trellis_modal_service.py").is_file():
        _update_portable_config(package)
        return
    relative = _experiment_path(checkout)
    anchor = "EXPERIMENT_DIR = Path(__file__).resolve().parent"
    for source_name, target_name in (("trellis_service.py", "remote_service.py"),
                                     ("trellis_modal_service.py", "modal_service.py")):
        source = (HERE / source_name).read_text(encoding="utf-8")
        if anchor not in source:
            raise RuntimeError(f"Adapter path anchor changed in {source_name}.")
        source = source.replace(anchor,
            f"EXPERIMENT_DIR = Path(__file__).resolve().parents[4] / {relative!r}", 1)
        (adapters / target_name).write_text(source, encoding="utf-8")
    (adapters / "router.py").write_text(
        '"""Room Twin TRELLIS provider router."""\n'
        'from litereality_agent.models.trellis.modal_service import TrellisRouterService\n', encoding="utf-8")

    registry = package / "models" / "registry.py"
    text = registry.read_text(encoding="utf-8")
    begin = text.index("def gen3d_from_settings(")
    end = text.index("\ndef detection_from_settings(", begin)
    text = text[:begin] + '''def gen3d_from_settings(settings: LiteRealitySettings | None = None):
    """Select the configured TRELLIS backend through the Room Twin adapter."""
    from litereality_agent.models.trellis.router import TrellisRouterService

    return TrellisRouterService()
''' + text[end + 1:]
    registry.write_text(text, encoding="utf-8")

    service = package / "pipeline" / "scene_init" / "reconstruct" / "service.py"
    text = service.read_text(encoding="utf-8")
    old = '''    from litereality_agent.models.trellis.remote_service import RemoteTrellisService

    if not isinstance(service, RemoteTrellisService):
        raise TypeError("Only the university RemoteTrellisService is supported.")
    _SERVICE = service'''
    new = '''    from litereality_agent.models.trellis.router import TrellisRouterService

    if not isinstance(service, TrellisRouterService):
        raise TypeError("TRELLIS service must be created by the Room Twin backend router.")
    _SERVICE = service'''
    if old in text: text = text.replace(old, new, 1)
    service.write_text(text, encoding="utf-8")

    stage = package / "pipeline" / "scene_init" / "reconstruct" / "__init__.py"
    text = stage.read_text(encoding="utf-8")
    text = text.replace("from litereality_agent.models.trellis.remote_service import RemoteTrellisService, _image_bytes, _sha256",
                        "from litereality_agent.models.trellis.router import TrellisRouterService\n    from litereality_agent.models.trellis.remote_service import _image_bytes, _sha256")
    text = text.replace("service = RemoteTrellisService()", "service = TrellisRouterService()")
    text = text.replace("service._cache_matches(metadata, output, _sha256(data), seed)",
                        "service.cache_matches(metadata, output, _sha256(data), seed)")
    text = _patch_reconstruction_completion(text)
    stage.write_text(text, encoding="utf-8")

    runner = package / "pipeline" / "runner.py"
    text = runner.read_text(encoding="utf-8")
    if 'cache_options["trellis_backend"]' not in text:
        key = 'cache_options["trellis_mode"] = configured_mode()[0]'
        text = _replace_once(text, runner.name, key,
            key + '\n                from litereality_agent.models.trellis.modal_service import configured_backend, configured_deployment_identity\n'
            '                cache_options["trellis_backend"] = configured_backend()\n'
            '                cache_options["trellis_deployment"] = configured_deployment_identity() if configured_backend() in {"modal", "auto"} else None')
    elif 'cache_options["trellis_deployment"]' not in text:
        key = 'cache_options["trellis_backend"] = configured_backend()'
        text = _replace_once(text, runner.name, key,
            key + '\n                from litereality_agent.models.trellis.modal_service import configured_deployment_identity\n'
            '                cache_options["trellis_deployment"] = configured_deployment_identity() if configured_backend() in {"modal", "auto"} else None')
    if "room-twin: stable run context" not in text:
        text = _replace_once(text, runner.name, "import time\n",
                             "import time\nimport uuid  # room-twin: stable run context\n")
        text = _replace_once(text, runner.name,
            "        state = self._read_state(context)\n",
            "        state = self._read_state(context)\n"
            "        run_id = state.setdefault(\"run_id\", uuid.uuid4().hex)  # room-twin: stable run context\n")
        text = _replace_once(text, runner.name,
            "                    with patch.dict(os.environ, context.environment, clear=True):",
            "                    with patch.dict(os.environ, {**context.environment, \"LR_RUN_ID\": run_id, \"LR_STAGE_ID\": stage.name}, clear=True):")
    state_run = '        run_id = state.setdefault("run_id", uuid.uuid4().hex)  # room-twin: stable run context'
    if state_run in text and "room-twin: persist run identity" not in text:
        text = text.replace(state_run, state_run + '\n        self._write_state(context, state)  # room-twin: persist run identity', 1)
    if "room-twin: locked coding model" not in text:
        persist_identity = "        self._write_state(context, state)  # room-twin: persist run identity"
        text = _replace_once(text, runner.name, persist_identity,
            persist_identity + "\n        from litereality_agent.models.gateway_vlm import select_for_pipeline_run"
            "  # room-twin: locked coding model\n"
            "        selected_agent_model = select_for_pipeline_run(state, context.state_path)")
        text = _replace_once(text, runner.name, '"LR_RUN_ID": run_id, "LR_STAGE_ID": stage.name',
            '"LR_RUN_ID": run_id, "LR_SELECTED_AGENT_MODEL": selected_agent_model, "LR_STAGE_ID": stage.name')
    text = text.replace("from resilience import select_for_pipeline_run  # room-twin: locked coding model",
                        "from litereality_agent.models.gateway_vlm import select_for_pipeline_run"
                        "  # room-twin: locked coding model")
    runner.write_text(text, encoding="utf-8")


def _install_model_integrations(package: Path, checkout: Path) -> None:
    """Apply gateway, Qwen vision, FLUX and Deep Agents routing to this pinned checkout."""
    gateway = HERE / "model_gateway"
    if str(gateway) not in sys.path:
        sys.path.insert(0, str(gateway))
    import install_image_provider
    import install_vlm_patches

    install_vlm_patches.install(checkout, gateway)
    install_image_provider.install(checkout)
    providers_init = package / "agent" / "providers" / "__init__.py"
    providers_text = providers_init.read_text(encoding="utf-8")
    registration_marker = "# room-twin: activate the explicitly configured Deep Agents provider"
    if registration_marker not in providers_text:
        providers_init.write_text(
            providers_text.rstrip() + "\n\n" + registration_marker + "\n"
            "from lr_deepagents.model_factory import make_model as _room_twin_model_factory\n"
            "from lr_deepagents.register import install as _room_twin_install\n"
            "_room_twin_install(_room_twin_model_factory)\n",
            encoding="utf-8",
        )
    elif "_room_twin_install(_room_twin_model_factory)" not in providers_text:
        raise RuntimeError("Deep Agents provider marker exists without its registration call")
    _install_cli_provider_choices(package)
    _install_material_render_recovery(package)
    _install_procedural_workspace(package)
    _install_procedural_preview_framing(package)
    _install_procedural_validation_fail_closed(package)
    _install_procedural_box_axes(package)
    _install_procedural_resume_progress(package)
    _install_procedural_artifact_freshness(package)
    _install_procedural_rate_limit_backoff(package)
    _install_procedural_checkpoint(package)
    _install_sim_validation_checkpoints(package)
    _install_authoring_prompt_efficiency(package)
    _install_refinement_session_recovery(package)
    _install_resume_author_profile(package)
    _install_author_preview_render_quality(package)
    _install_acceptance_repair_efficiency(package)
    _install_mesh_wall_evidence(package)
    _install_evidence_copy_fallback(package)
    _install_texture_metadata_cache(package)


    settings = package / "settings.py"
    models_env = checkout / "models.env"
    if not models_env.is_file():
        raise RuntimeError(f"Pinned upstream settings file is missing: {models_env}")
    text = models_env.read_text(encoding="utf-8")
    env_marker = "# room-twin: explicit gateway and provider defaults"
    if env_marker not in text:
        replacements = (
            ('LR_AGENT_PROVIDER:-claude', 'LR_AGENT_PROVIDER:-deepagents'),
            ('LR_AUTHOR_PROVIDER:-codex', 'LR_AUTHOR_PROVIDER:-deepagents'),
            ('LR_MATERIALS_PROVIDER:-codex', 'LR_MATERIALS_PROVIDER:-deepagents'),
            ('LR_QUALITY_PROVIDER:-codex', 'LR_QUALITY_PROVIDER:-deepagents'),
            ('LR_REFINE_PROVIDER:-codex', 'LR_REFINE_PROVIDER:-deepagents'),
            ('LR_PROCEDURAL_PROVIDER:-}', 'LR_PROCEDURAL_PROVIDER:-deepagents}'),
            ('LR_OPENAI_IMAGE_MODEL:-gpt-image-2',
             'LR_OPENAI_IMAGE_MODEL:-black-forest-labs/flux-3-image-klein'),
            ('LR_IMAGE_PROVIDER:-openai', 'LR_IMAGE_PROVIDER:-openrouter'),
        )
        for old, new in replacements:
            if new not in text:
                text = _replace_once(text, models_env.name, old, new)
        text = text.replace('# VLM critic.', 'export LR_CLASSIFY_PROVIDER="${LR_CLASSIFY_PROVIDER:-gateway}"  # ' + env_marker + '\n# VLM critic.', 1)
        models_env.write_text(text, encoding="utf-8")

    text = settings.read_text(encoding="utf-8")
    marker = "# room-twin: explicit gateway and provider defaults"
    if marker not in text:
        edits = (
            ('agent_provider: str = Field(default="claude",', 'agent_provider: str = Field(default="deepagents",'),
            ('author_provider: str | None = Field(default="codex",', 'author_provider: str | None = Field(default="deepagents",'),
            ('materials_provider: str | None = Field(default="codex",', 'materials_provider: str | None = Field(default="deepagents",'),
            ('quality_provider: str | None = Field(default="codex",', 'quality_provider: str | None = Field(default="deepagents",'),
            ('refine_provider: str | None = Field(default="codex",', 'refine_provider: str | None = Field(default="deepagents",'),
            ('default=None, validation_alias="LR_PROCEDURAL_PROVIDER"', 'default="deepagents", validation_alias="LR_PROCEDURAL_PROVIDER"'),
            ('image_model: str = Field(default="gpt-image-2", validation_alias="LR_OPENAI_IMAGE_MODEL")',
             'image_model: str = Field(default="black-forest-labs/flux-3-image-klein", '
             'validation_alias=AliasChoices("LR_IMAGE_MODEL", "LR_OPENAI_IMAGE_MODEL"))'),
            ('image_provider: str | None = Field(default=None, validation_alias="LR_IMAGE_PROVIDER")',
             'image_provider: str | None = Field(default="openrouter", validation_alias="LR_IMAGE_PROVIDER")'),
            ('AGENT_PROVIDERS: ClassVar[tuple[str, ...]] = ("claude", "codex")',
             'AGENT_PROVIDERS: ClassVar[tuple[str, ...]] = ("claude", "codex", "deepagents")'),
        )
        for old, new in edits:
            if new not in text:
                text = _replace_once(text, settings.name, old, new)
        text = _replace_once(text, settings.name, '    procedural_provider: str | None = Field(',
                             '    # ' + marker + '\n    classify_provider: str = Field(default="gateway", validation_alias="LR_CLASSIFY_PROVIDER")\n'
                             '    procedural_provider: str | None = Field(')
        text = _replace_once(text, settings.name, '            "LR_PROCEDURAL_PROVIDER": self.procedural_provider,',
                             '            "LR_PROCEDURAL_PROVIDER": self.procedural_provider,\n'
                             '            "LR_CLASSIFY_PROVIDER": self.classify_provider,')
        text = _replace_once(text, settings.name, '            "LR_OPENAI_IMAGE_MODEL": self.image_model,',
                             '            "LR_OPENAI_IMAGE_MODEL": self.image_model,\n'
                             '            "LR_IMAGE_MODEL": self.image_model,')
        settings.write_text(text, encoding="utf-8")
    _install_runtime_image_model_default(package)
    _install_classification_resume(package)


def _install_authoring_prompt_efficiency(package: Path) -> None:
    """Keep the room author focused on existing evidence and bounded recipe reads."""
    author = package / "agent" / "author.py"
    text = author.read_text(encoding="utf-8")
    marker = "ROOM TWIN RECOVERY v5: fast saved-evidence repair"
    new = (
        "Resume from the saved acceptance report, latest visual review and `_observations_run009.md`. "
        "Read `Room.md` once, inspect `Room.py` only in bounded ranges for the reported defects, and use only "
        "the existing paired captures relevant to those defects. Do not enumerate directories, inspect attempt "
        "logs, read the full `Room.py`, inspect repository code, or access paths outside this room directory. "
        "For an issue owned by one generated asset, inspect only that asset's matching `object.py`; do not "
        "read unrelated object recipes, documentation, or textures. Make one conservative repair to `Room.py` "
        "or that single matching `object.py` before any render. Use at most one `analyze_images` call and "
        "one render call, targeting the most important unresolved visual issue; no contact sheets, broad scans, "
        "or unrelated surfaces. Author previews use resolution divisor 8. If the required evidence is already "
        "present, do not request it again. Keep the saved recipe compiling and preserve all existing objects. "
        "The independent strict acceptance render remains responsible for final quality. "
        "ROOM TWIN RECOVERY v5: fast saved-evidence repair"
    )
    previous_marker = "ROOM TWIN RECOVERY: bounded reads and existing evidence"
    v3_marker = "ROOM TWIN RECOVERY v3: resume existing authoring"
    v4_marker = "ROOM TWIN RECOVERY v4: bounded evidence and visual calls"
    v2_marker = "ROOM TWIN RECOVERY v2: single-frame render"
    if marker in text:
        old = (
            "Resume from the saved acceptance report, latest visual review and `_observations_run009.md`. "
            "Read `Room.md` once, inspect `Room.py` only in bounded ranges for the reported defects, and use only "
            "the existing paired captures relevant to those defects. Do not enumerate directories, inspect attempt "
            "logs, read the full `Room.py`, inspect repository code, or access paths outside this room directory. "
            "Make one conservative `Room.py` repair before any render. Use at most one `analyze_images` call and "
            "one render call, targeting the most important unresolved visual issue; no contact sheets, broad scans, "
            "or unrelated surfaces. Author previews use resolution divisor 8. If the required evidence is already "
            "present, do not request it again. Keep the saved recipe compiling and preserve all existing objects. "
            "The independent strict acceptance render remains responsible for final quality. "
            "ROOM TWIN RECOVERY v5: fast saved-evidence repair"
        )
        replacements = text.count(old)
        if replacements == 3:
            text = text.replace(old, new)
        elif text.count(new) == 3:
            replacements = 3
        else:
            raise RuntimeError(f"Expected three v5 author prompt blocks in {author.name}, found {replacements}.")
    elif v4_marker in text:
        legacy = (
            "Read `Room.md` in full. Use Grep to locate the relevant helpers and `SHELL` entries in `Room.py`, "
            "then read only bounded line ranges; never read the large recipe end to end or repeat inspected ranges. "
            "Read the latest saved author acceptance and visual review once, then use its issue IDs plus "
            "`_observations_run009.md` and the existing paired captures as the starting evidence. "
            "Use no more than four `analyze_images` calls and three render calls in this author attempt; "
            "inspect only frames needed to resolve a listed defect and stop surveying once those defects are covered. "
            "Do not generate contact sheets, rescan all 106 frames, or inspect unrelated surfaces. "
            "Write only inside the room directory; do not probe read-only scratch paths. "
            "Save an evidence-based `Room.py` edit before rendering. For a room overview, pass one selected frame "
            "explicitly; author previews run at reduced resolution. If Blender reports EGL, do not retry the same "
            "target with unchanged `Room.py`; use the saved preview and continue. Compile and validate the saved edit. "
            "If resuming, preserve saved recipe changes and downloaded materials. "
            + v4_marker
        )
        replacements = text.count(legacy)
        if replacements != 3:
            raise RuntimeError(f"Expected three v4 author prompt blocks in {author.name}, found {replacements}.")
        text = text.replace(legacy, new)
    elif v3_marker in text:
        legacy = (
            "Read `Room.md` in full. Use Grep to locate the relevant helpers and `SHELL` entries in `Room.py`, "
            "then read only bounded line ranges; never read the large recipe end to end or repeat inspected ranges. "
            "Use the existing surface references and preview; do not generate replacement contact sheets. "
            "Save an evidence-based `Room.py` edit before rendering. For a room overview, pass one selected frame "
            "explicitly; do not render four baseline frames. If Blender reports EGL, do not retry the same target "
            "with unchanged `Room.py`; use the saved preview and continue. Compile and validate the saved edit. "
            "If resuming a partial authoring run, inspect the existing `_author` methods and preserve their working "
            "changes and downloaded materials. Do not repeat a broad scan survey when the existing manifest and "
            "focused references already answer a question; use visual calls only for unresolved wall or object details. "
            + v3_marker
        )
        replacements = text.count(legacy)
        if replacements != 3:
            raise RuntimeError(f"Expected three v3 author prompt blocks in {author.name}, found {replacements}.")
        text = text.replace(legacy, new)
    elif v2_marker in text:
        legacy = (
            "Read `Room.md` in full. Use Grep to locate the relevant helpers and `SHELL` entries in `Room.py`, "
            "then read only bounded line ranges; never read the large recipe end to end or repeat inspected ranges. "
            "Use the existing surface references and preview; do not generate replacement contact sheets. "
            "Save an evidence-based `Room.py` edit before rendering. For a room overview, pass one selected frame "
            "explicitly; do not render four baseline frames. If Blender reports EGL, do not retry the same target "
            "with unchanged `Room.py`; use the saved preview and continue. Compile and validate the saved edit. "
            + v2_marker
        )
        replacements = text.count(legacy)
        if replacements != 3:
            raise RuntimeError(f"Expected three v2 author prompt blocks in {author.name}, found {replacements}.")
        text = text.replace(legacy, new)
    elif previous_marker in text:
        legacy = (
            "Read `Room.md` in full. Use Grep to locate the relevant helpers and `SHELL` entries in `Room.py`, "
            "then read only bounded line ranges; never read the large recipe end to end or repeat inspected ranges. "
            "Use the existing surface references and preview; do not generate replacement contact sheets. "
            "Make an evidence-based `Room.py` edit early, then compile, render and validate it. "
            + previous_marker
        )
        replacements = text.count(legacy)
        if replacements != 3:
            raise RuntimeError(f"Expected three previous author prompt blocks in {author.name}, found {replacements}.")
        text = text.replace(legacy, new)
    else:
        pattern = r"FIRST Read `Room.md` and `Room.py` IN FULL to learn the helper API(?: \(.*?\))?\."
        text, replacements = re.subn(pattern, new, text, flags=re.DOTALL)
    if replacements != 3:
        raise RuntimeError(f"Expected three author prompt blocks in {author.name}, found {replacements}.")
    open_marker = "ROOM TWIN RECOVERY: open authoring from validated seed"
    legacy_open_marker = "ROOM TWIN RECOVERY: fast continuation of saved room"
    open_guidance = (
        "ROOM TWIN RECOVERY: open authoring from validated seed. Ingest, object reconstruction and seed are "
        "complete. The `open` profile is a new authoring pass. Do not assume prior acceptance feedback exists "
        "or treat its absence as a blocker. Read `Room.md` once, inspect the supplied surface "
        "references and selected source captures for important appearance differences, and use bounded `Room.py` "
        "reads. Make evidence-supported appearance and material refinements within the room. Preserve accepted "
        "geometry, object identities, completed reconstructed assets, and strict checks. Do not start a new scan "
        "survey or regenerate assets unless a demonstrated validation finding or source evidence requires it. "
        "Save a compiling edit before previewing; do not lower or bypass validation."
    )
    if open_marker not in text and legacy_open_marker in text:
        start = text.index(legacy_open_marker)
        end = text.find("\n\nTHE ROOM. `Room.py` in your working directory", start)
        if end < 0:
            raise RuntimeError(f"Could not locate the end of the legacy open-profile guidance in {author.name}.")
        text = text[:start] + open_guidance + text[end:]
    elif open_marker not in text:
        anchor = (
            "engine could pick it up and simulate it without being told anything else.\n\n"
            "THE ROOM. `Room.py` in your working directory"
        )
        replacement = (
            "engine could pick it up and simulate it without being told anything else.\n\n"
            + open_guidance
            + "\n\nTHE ROOM. `Room.py` in your working directory"
        )
        text = _replace_once(text, author.name, anchor, replacement)
    # Upgrade an already installed fast-continuation prompt with an exact acceptance path.
    text = text.replace(
        "Read exactly `../room_preview/author_acceptance.json`; follow its `validation` and `review` "
        "paths and read only their findings/summary, plus `_observations_run009.md`. Do not search "
        "for other acceptance files or attempt reports. Make the smallest evidence-supported repairs "
        "to those specific findings.",
        "The `open` profile may not have a saved acceptance summary. Do not require or search for one. "
        "Use the supplied surface references, current room and source captures to make evidence-supported "
        "appearance refinements while preserving accepted geometry, identities and completed assets.",
    )
    author.write_text(text, encoding="utf-8")


def _install_refinement_session_recovery(package: Path) -> None:
    """Expose refinement resume controls and report tool/session failures precisely."""
    refine = package / "pipeline" / "realism_authoring" / "author" / "refine_objects.py"
    text = refine.read_text(encoding="utf-8")
    timeout_old = "        step_budget=40, timeout_seconds=600,\n"
    timeout_new = (
        '        step_budget=40, timeout_seconds=int(os.environ.get('
        '"LR_REFINE_SESSION_TIMEOUT_SECONDS", "1200")),\n'
    )
    if timeout_new not in text:
        text = _replace_once(text, refine.name, timeout_old, timeout_new)

    tool_old = '''    @sdk_tool("render_object", "Build the current object.py and return a montage: the REAL capture "
                              "photo(s) next to 4 turntable views of your build. Read it to compare.", {})
    async def render_object(args):
        res = await asyncio.to_thread(_render_object_sync, obj_dir, targets, blender, tag, counter)
        return {"content": [{"type": "text", "text": json.dumps(res)}], "is_error": "error" in res}
'''
    tool_new = '''    @sdk_tool("render_object", "Build the current object.py and return a montage: the REAL capture "
                              "photo(s) next to 4 turntable views of your build. Read it to compare.", {})
    async def render_object(args):
        try:
            res = await asyncio.to_thread(_render_object_sync, obj_dir, targets, blender, tag, counter)
        except Exception as exc:  # noqa: BLE001 — keep failures visible to the agent and run log
            res = {"error": f"{type(exc).__name__}: {exc}"}
        if "error" in res:
            print(f"  [{tag}] render_object failed: {res['error']}", flush=True)
        return {"content": [{"type": "text", "text": json.dumps(res)}], "is_error": "error" in res}
'''
    if tool_new not in text:
        text = _replace_once(text, refine.name, tool_old, tool_new)

    terminal_old = '''        terminal_ok = False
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
'''
    terminal_new = '''        terminal_ok = False
        terminal_detail = ""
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
                            terminal_detail = getattr(m, "stopped", "") or (
                                "provider error" if m.is_error else "incomplete terminal result"
                            )
                            detail = summary.strip()
                            if detail and not detail.lstrip().startswith("<think>") and not m.stopped:
                                terminal_detail += f": {detail[:200]}"
            if not terminal_ok:
                raise RuntimeError(
                    "refinement session incomplete: " + (terminal_detail or "missing terminal result")
                )
'''
    if terminal_new not in text:
        text = _replace_once(text, refine.name, terminal_old, terminal_new)
    refine.write_text(text, encoding="utf-8")

    cli = package / "cli.py"
    cli_text = cli.read_text(encoding="utf-8")
    cli_old = '    return opts\n\n\ndef _reconstruct_options(args) -> dict:'
    cli_new = (
        '    refine_objects = os.environ.get("LR_REFINE_OBJECTS", "").strip()\n'
        '    if refine_objects:\n'
        '        opts["objects"] = refine_objects\n'
        '    return opts\n\n\ndef _reconstruct_options(args) -> dict:'
    )
    if cli_new not in cli_text:
        cli_text = _replace_once(cli_text, cli.name, cli_old, cli_new)
    cli.write_text(cli_text, encoding="utf-8")


def _install_author_preview_render_quality(package: Path) -> None:
    """Use a faster low-resolution preview and acceptance render without changing validation."""
    worker = package / "agent" / "tools" / "render" / "source" / "_blender_frames.py"
    text = worker.read_text(encoding="utf-8")
    marker = "ROOM TWIN RECOVERY: author preview resolution"
    if marker not in text:
        old = '''    R.render_room_from_cameras(
        scene, out_dir, frames=frames, engine="EEVEE", light=True, rotate=True, describe=True
    )
'''
        new = '''    # ROOM TWIN RECOVERY: author preview resolution
    # Keep interactive author previews cheap; the independent acceptance renderer
    # uses its own explicit resolution and is not affected by this setting.
    res_div = max(1, min(8, int(os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "2"))))
    os.environ["LR_AUTHOR_PREVIEW_FAST"] = "1"
    R.render_room_from_cameras(
        scene, out_dir, frames=frames, res_div=res_div, engine="EEVEE", light=True,
        rotate=True, describe=True
    )
'''
        text = _replace_once(text, worker.name, old, new)
        worker.write_text(text, encoding="utf-8")
    else:
        text = text.replace('os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "8")',
                            'os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "2")')
        text = text.replace(
            'os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "4")',
            'os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "2")',
        )
        text = text.replace(
            'max(1, min(8, int(os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "12"))))',
            'max(1, min(8, int(os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "2"))))',
        )
        text = text.replace(
            'max(1, min(16, int(os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "12"))))',
            'max(1, min(8, int(os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "2"))))',
        )
        if 'os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "2")' not in text or "res_div=res_div" not in text:
            raise RuntimeError("Author preview resolution marker found with incompatible implementation")
        if 'os.environ["LR_AUTHOR_PREVIEW_FAST"] = "1"' not in text:
            text = text.replace(
                'res_div = max(1, min(8, int(os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "2"))))\n',
                'res_div = max(1, min(8, int(os.environ.get("LR_AUTHOR_RENDER_RES_DIV", "2"))))\n'
                '    os.environ["LR_AUTHOR_PREVIEW_FAST"] = "1"\n',
                1,
            )
        worker.write_text(text, encoding="utf-8")

    cameras = package / "room_ops" / "rendering" / "room_render" / "render_room_cameras.py"
    camera_text = cameras.read_text(encoding="utf-8")
    fast_marker = "ROOM TWIN RECOVERY: skip EEVEE ray tracing in author previews"
    if fast_marker not in camera_text:
        old = '        sc.eevee.use_raytracing = True\n        sc.eevee.use_shadows = True\n'
        new = ('        # ' + fast_marker + '\n'
               '        # Fast comparison renders intentionally use lower image quality; strict geometry, support, and acceptance thresholds remain unchanged.\n'
               '        fast_visual_render = (os.environ.get("LR_AUTHOR_PREVIEW_FAST") == "1"\n'
               '                              or os.environ.get("LR_ACCEPTANCE_RENDER_FAST") == "1")\n'
               '        sc.eevee.use_raytracing = not fast_visual_render\n'
               '        if fast_visual_render:\n'
               '            sc.eevee.taa_render_samples = 4\n'
               '        sc.eevee.use_shadows = not fast_visual_render\n')
        camera_text = _replace_once(camera_text, cameras.name, old, new)
        cameras.write_text(camera_text, encoding="utf-8")
    elif 'LR_ACCEPTANCE_RENDER_FAST' not in camera_text:
        old = ('        sc.eevee.use_raytracing = os.environ.get("LR_AUTHOR_PREVIEW_FAST") != "1"\n'
               '        if os.environ.get("LR_AUTHOR_PREVIEW_FAST") == "1":\n'
               '            sc.eevee.taa_render_samples = 4\n'
               '        sc.eevee.use_shadows = not fast_visual_render\n')
        new = ('        fast_visual_render = (os.environ.get("LR_AUTHOR_PREVIEW_FAST") == "1"\n'
               '                              or os.environ.get("LR_ACCEPTANCE_RENDER_FAST") == "1")\n'
               '        sc.eevee.use_raytracing = not fast_visual_render\n'
               '        if fast_visual_render:\n'
               '            sc.eevee.taa_render_samples = 16\n')
        camera_text = _replace_once(camera_text, cameras.name, old, new)
    camera_text = camera_text.replace(
        "sc.eevee.taa_render_samples = 16",
        "sc.eevee.taa_render_samples = 4",
    )
    camera_text = camera_text.replace(
        "sc.eevee.use_shadows = True",
        "sc.eevee.use_shadows = not fast_visual_render",
    )
    if "LR_NATIVE_BATCH" not in camera_text:
        anchor = "    for n, fi in enumerate(chosen, 1):"
        batch = """    native = os.environ.get("LR_NATIVE_BATCH") == "1"
    if native:
        sys.path.insert(0, "/lr")
        import render_bridge
        batch_start = time.perf_counter()
        render_bridge.render(chosen, *eff, out_dir)
        batch_mean = (time.perf_counter() - batch_start) / len(chosen)
        print("Native frame times below amortize packing and transfer across the batch")
"""
        camera_text = _replace_once(camera_text, cameras.name, anchor, batch + anchor)
        elapsed = "        dt = time.perf_counter() - t0"
        camera_text = _replace_once(camera_text, cameras.name, elapsed,
                                    "        dt = batch_mean if native else time.perf_counter() - t0")
        call = "            scene.render_from(fi, out_path, res_div=res_div)"
        camera_text = _replace_once(camera_text, cameras.name, call, """            if native:
                sc = bpy.context.scene
                sc.camera = bpy.data.objects[f"cam_{fi:05d}"]
                sc.render.resolution_x, sc.render.resolution_y = res
                sc.render.resolution_percentage = 100
            else:
    """ + call)
    cameras.write_text(camera_text, encoding="utf-8")

    render_tool = package / "agent" / "tools" / "render" / "tool.py"
    tool_text = render_tool.read_text(encoding="utf-8")
    headon_marker = "ROOM TWIN RECOVERY: omit expensive author wall orthos"
    if headon_marker not in tool_text:
        if "import os\n" not in tool_text:
            tool_text = _replace_once(tool_text, render_tool.name, "import asyncio\n",
                                      "import asyncio\nimport os\n")
        old = '    if target.startswith("Wall") or target in ("Floor0", "Ceiling0"):\n'
        new = ('    # ' + headon_marker + ': author iterations already include capture-matched views;\n'
               '    # strict acceptance runs its own independent surface/visual checks.\n'
               '    if ((target.startswith("Wall") or target in ("Floor0", "Ceiling0"))\n'
               '            and not os.environ.get("LR_AUTHOR_RENDER_RES_DIV")):\n')
        tool_text = _replace_once(tool_text, render_tool.name, old, new)
        render_tool.write_text(tool_text, encoding="utf-8")
    elif 'and not os.environ.get("LR_AUTHOR_RENDER_RES_DIV")' not in tool_text:
        raise RuntimeError("Author wall orthographic skip marker found with incompatible implementation")


def _install_resume_author_profile(package: Path) -> None:
    """Add a compact author profile for resuming a saved scene without a fresh survey."""
    author = package / "agent" / "author.py"
    text = author.read_text(encoding="utf-8")
    marker = "ROOM TWIN RECOVERY: compact saved-scene profile"
    if marker not in text:
        profiles = 'PROFILES = {"base": PROMPT, "detail": DETAIL_PROMPT, "simulation": SIMULATION_PROMPT, "open": OPEN_PROMPT}'
        resume_prompt = '''RESUME_PROMPT = """\\
You are continuing the existing Issue #30 custom-kitchen room after a failed visual acceptance.
Ingest, object reconstruction, seed and build are complete. Work only in the current room directory.
Read `author_resume_summary.md` and `Room.md` once, then use Grep and bounded reads for one
high-impact unresolved finding. For a finding owned by one generated asset, inspect only its matching
`object.py`; do not inspect unrelated recipes, documentation, textures, or other generated assets.
Do not list or glob directories, inspect attempt logs, or reread already inspected ranges. If a tool
returns `BLOCKED:` or `NOT_FOUND:`, do not retry that path; continue with the files already open.
If the summary says the saved review is unavailable or directs you to preserve the recipe, make no edit;
do not act on older observations or inferred findings.
Preserve all source identities. Make one compiling edit to `Room.py` or that matching `object.py`
before any visual tool call, supported by saved evidence. Use at most one targeted image analysis and
one author preview at divisor 8. Reuse
all existing crops, references and generated assets. The pipeline independently runs strict geometry,
support, visual acceptance and publish checks; never weaken or bypass them. If a finding cannot be
resolved from saved evidence, leave it intact and report why so validation can continue.

ROOM TWIN RECOVERY: compact saved-scene profile
"""\

'''
        if profiles not in text:
            raise RuntimeError(f"Could not locate profile map in {author.name}.")
        text = text.replace(profiles, resume_prompt + profiles, 1)
        profiles_new = profiles[:-1] + ', "resume": RESUME_PROMPT}'
        text = text.replace(profiles, profiles_new, 1)
        author.write_text(text, encoding="utf-8")
    elif '"resume": RESUME_PROMPT' not in text:
        raise RuntimeError(f"Resume author profile marker found without a profile map in {author.name}.")
    # Migrate the first compact version in place when the pinned checkout is already installed.
    old_guidance = (
        "You are continuing an existing room reconstruction. The room has already completed ingest,\n"
        "object reconstruction and seed. Work only in the current room directory. Read `author_resume_summary.md`\n"
        "and `Room.md` once, then inspect only the bounded `Room.py` sections needed for the listed findings.\n"
        "Do not rebuild the room, survey the scan, enumerate directories, read attempt logs, inspect repository\n"
        "code, or reread the recipe. Preserve existing source assets, object identities, materials and valid\n"
        "geometry. Make the smallest evidence-supported edits to the highest-impact listed visual defects;\n"
        "save a compiling `Room.py` before rendering. Use at most two targeted image analyses and one author\n"
        "preview. Reuse existing crops, references and rendered artifacts; do not generate new image assets.\n"
        "The preview resolution divisor is 8. The pipeline will independently run strict geometry, support,\n"
        "visual acceptance and publish checks. Never weaken or bypass those checks. If an issue lacks evidence,\n"
        "leave it intact and report why so validation can continue."
    )
    new_guidance = (
        "You are continuing the existing Issue #30 custom-kitchen room after a failed visual acceptance.\n"
        "Ingest, object reconstruction, seed and build are complete. Work only in the current room directory.\n"
        "Read `author_resume_summary.md` and `Room.md` once. Choose one high-impact listed finding. For a\n"
        "room-shell finding, use one Grep and one bounded Read in `Room.py`. For a generated-asset finding,\n"
        "inspect only that asset's matching `object.py`, then make one small compiling edit to that file. Do not\n"
        "inspect unrelated object recipes, documentation, textures, or assets. Do not list or glob directories,\n"
        "inspect attempt logs, reread either summary, or repeat a Read/Grep call.\n"
        "If the summary says the saved review is unavailable or directs you to preserve the recipe, make no edit;\n"
        "do not act on older observations or inferred findings.\n"
        "If a path is `BLOCKED:` or `NOT_FOUND:`, do not retry it. Preserve assets and\n"
        "identities. Use at most one targeted image analysis and one author preview at divisor 8. Reuse existing\n"
        "crops, references and generated assets. The pipeline independently runs strict geometry, support, visual\n"
        "acceptance and publish checks; never weaken or bypass them. If no listed issue is supported by\n"
        "the saved evidence, make no edit and return that concise reason."
    )
    previous_guidance = (
        "You are continuing the existing Issue #30 custom-kitchen room after a failed visual acceptance.\n"
        "Ingest, object reconstruction, seed and build are complete. Work only in the current room directory.\n"
        "Read `author_resume_summary.md` and `Room.md` once, then use Grep to locate and read at most two\n"
        "bounded ranges in `Room.py` for the first two unresolved findings in the summary. Do not list or\n"
        "glob directories, inspect attempt logs, read `object.py`, `object.md`, textures, or other generated\n"
        "assets, or reread already inspected ranges. If a tool returns `BLOCKED:` or `NOT_FOUND:`, do not\n"
        "retry that path; continue with the room files already open. Preserve assets and identities. Make\n"
        "one compiling `Room.py` edit before any visual tool call, addressing only issues supported by the\n"
        "saved summary. Use at most one targeted image analysis and one author preview at divisor 8. Reuse\n"
        "all existing crops, references and generated assets. The pipeline independently runs strict geometry,\n"
        "support, visual acceptance and publish checks; never weaken or bypass them. If a finding cannot be\n"
        "resolved from saved evidence, leave it intact and report why validation cannot continue."
    )
    text = text.replace(old_guidance, new_guidance)
    text = text.replace(previous_guidance, new_guidance)
    resume_start = 'RESUME_PROMPT = """\\\n'
    resume_end = '\nROOM TWIN RECOVERY: compact saved-scene profile\n"""'
    start = text.find(resume_start)
    end = text.find(resume_end, start + len(resume_start)) if start >= 0 else -1
    if start < 0 or end < 0:
        raise RuntimeError(f"Could not locate the saved-room resume prompt in {author.name}.")
    replacement = resume_start + new_guidance + resume_end
    text = text[:start] + replacement + text[end + len(resume_end):]
    author.write_text(text, encoding="utf-8")

    cli = package / "cli.py"
    cli_text = cli.read_text(encoding="utf-8")
    old = '--author-profile", choices=["base", "detail", "simulation", "open"],'
    new = '--author-profile", choices=["base", "detail", "simulation", "open", "resume"],'
    if new not in cli_text:
        cli_text = _replace_once(cli_text, cli.name, old, new)
        cli.write_text(cli_text, encoding="utf-8")


def _install_acceptance_repair_efficiency(package: Path) -> None:
    """Make the bounded visual-repair pass act on its saved verdict before it runs out of time."""
    acceptance = package / "pipeline" / "realism_authoring" / "acceptance.py"
    text = acceptance.read_text(encoding="utf-8")
    marker = "ROOM TWIN RECOVERY: focused acceptance repair"
    if marker in text:
        broken = 'failures.""" + "\nROOM TWIN RECOVERY: focused acceptance repair",'
        fixed = 'failures.\nROOM TWIN RECOVERY: focused acceptance repair""",'
        if broken in text:
            acceptance.write_text(text.replace(broken, fixed), encoding="utf-8")
        return
    old = '''prompt=f"""Repair this room's remaining support and visual defects.
Read {report} and its referenced validation/review evidence. Read Room.md and capture evidence
under {scan}. Edit only this room directory. Fix support FIRST: floor contacts, appropriate
table/shelf surfaces, wall attachments, every member of merged groups and chair stacks.
Use actual geometry, not bounding-box top heights. For articulated furniture declare
support_part on each supported group so it follows the correct moving link.
Preserve manifest identities, represents_prims, source neural meshes and articulated joints.
Do not delete difficult objects, add invisible supports, change checks or edit reports.
Inspect renders against photographs. Save valid Room.py frequently. Do not launch another
model. The supervisor will rebuild and independently check your result. Budget: {steps} tool
calls / {seconds} seconds. Return a concise summary of fixes and unresolved problems.""",'''
    new = '''prompt=f"""Repair only the concrete failures in the saved assessment at {report}.
Read that assessment and its referenced validation and visual-review reports once. Read the
relevant Room.md guidance and only the bounded Room.py/object.py sections that implement the
listed failed object IDs. The saved support check is authoritative: if it passed, do not redo
support work. Preserve manifest identities, represents_prims, source neural meshes and joints;
do not hide/delete objects, invent contents, change validators, or edit reports. Verify each
reported visual issue against its paired capture before changing geometry or materials. Make
the smallest evidence-backed recipe edits and save Room.py immediately after each coherent fix.
Do not repeat broad directory listings, reread inspected ranges, rescan surfaces, or generate
contact sheets. After edits, run at most one focused collision check and one selected-frame
render; use analyze_images only if that render resolves a specific remaining question. Do not
render or analyze the same unchanged recipe twice. The supervisor will rebuild and independently
check the result. Budget: {steps} tool calls / {seconds} seconds. Summarize fixes and unresolved
failures.
ROOM TWIN RECOVERY: focused acceptance repair""",'''
    text = _replace_once(text, acceptance.name, old, new)
    acceptance.write_text(text, encoding="utf-8")


def _install_runtime_image_model_default(package: Path) -> None:
    """Use the selected settings value for CLI defaults instead of the legacy OpenAI model."""
    paths = package / "pipeline" / "scene_init" / "paths.py"
    text = paths.read_text(encoding="utf-8")
    text = _replace_idempotently(
        text, paths.name,
        'DEFAULT_IMAGE_MODEL = "gpt-image-2"',
        "DEFAULT_IMAGE_MODEL = load_settings().image_model",
    )
    paths.write_text(text, encoding="utf-8")


def _install_classification_resume(package: Path) -> None:
    """Persist each successful Qwen route and avoid burst retries at provider hourly limits."""
    classifier = package / "pipeline" / "scene_init" / "reconstruct" / "classify" / "classify_complexity.py"
    text = classifier.read_text(encoding="utf-8")
    text = _replace_idempotently(text, classifier.name, "import argparse\n", "import argparse\nimport hashlib\n")
    text = _replace_idempotently(
        text, classifier.name,
        'MAX_CLASSIFY_WORKERS = int(os.environ.get("LR_CLASSIFY_WORKERS", "8"))',
        'MAX_CLASSIFY_WORKERS = int(os.environ.get("LR_CLASSIFY_WORKERS", "1"))',
    )
    old = '''        prompt = PROMPT_TEMPLATE.format(category=category, dims=dims)
        try:
            decision = classification.classify_image(ref, prompt, ROUTE_SCHEMA, model=model)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Qwen complexity classification failed for {name}: {exc}") from exc
            # # issue #29: routed through the LiteLLM gateway
        decision = apply_policy(kind, category, decision)
        return {
            "scan": scan,
            "kind": kind,
            "name": name,
            "category": category,
            "dims": dims,
            "reference": str(ref),
            **decision,
        }
'''
    new = '''        prompt = PROMPT_TEMPLATE.format(category=category, dims=dims)
        ref_digest = hashlib.sha256(ref.read_bytes()).hexdigest()
        fingerprint = hashlib.sha256(json.dumps({
            "model": model, "kind": kind, "name": name, "category": category,
            "dims": dims, "prompt": prompt, "reference_sha256": ref_digest,
            "schema": ROUTE_SCHEMA,
        }, sort_keys=True).encode("utf-8")).hexdigest()
        cache_name = hashlib.sha256((kind + "\\0" + name).encode("utf-8")).hexdigest() + ".json"
        cache_path = routing_root / scan / "classify_cache" / cache_name
        if cache_path.is_file():
            try:
                cached = json.loads(cache_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                cached = {}
            if cached.get("fingerprint") == fingerprint and isinstance(cached.get("record"), dict):
                return cached["record"]
        try:
            decision = classification.classify_image(ref, prompt, ROUTE_SCHEMA, model=model)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Qwen complexity classification failed for {name}: {exc}") from exc
        decision = apply_policy(kind, category, decision)
        record = {
            "scan": scan,
            "kind": kind,
            "name": name,
            "category": category,
            "dims": dims,
            "reference": str(ref),
            **decision,
        }
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = cache_path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"fingerprint": fingerprint, "record": record}, indent=2),
                             encoding="utf-8")
        temporary.replace(cache_path)
        return record
'''
    text = _replace_idempotently(text, classifier.name, old, new)
    text = _replace_idempotently(
        text, classifier.name,
        "    # One independent vision call per object, each ~9s. Run them together: the stage was serial\n"
        "    # and cost 46s on a 5-object room for no reason. `map` keeps routing order stable, and the\n"
        "    # per-object lines print after the pool drains so threads don't interleave mid-line.\n",
        "    # # issue #29: routed through the LiteLLM gateway; keep the combined-install marker stable.\n"
        "    # Successful decisions persist per reference fingerprint so a later failure can resume.\n"
        "    # The default single worker avoids request bursts at the TUDA hourly limit; operators can\n"
        "    # override LR_CLASSIFY_WORKERS when the configured provider capacity permits it.\n",
    )
    classifier.write_text(text, encoding="utf-8")


def _install_pipeline_resume_recovery(package: Path) -> None:
    """Reuse valid prerequisite artifacts even when an earlier attempt recorded failure."""
    runner = package / "pipeline" / "runner.py"
    text = runner.read_text(encoding="utf-8")
    spatial_marker = "ROOM TWIN SPATIAL FIDELITY: stage completion is evidence-bound"
    if spatial_marker not in text:
        helper = '''\n\ndef _room_twin_spatial_gate(context: RunContext, stage: str, *, checkpoint: bool = False) -> bool:
    # ROOM TWIN SPATIAL FIDELITY: stage completion is evidence-bound
    """Use the repository's canonical validator at pipeline boundaries."""
    import sys
    root = os.environ.get("LR_SPATIAL_FIDELITY_ROOT")
    if not root:
        raise RuntimeError("LR_SPATIAL_FIDELITY_ROOT is required; spatial acceptance cannot be bypassed")
    root_path = str(__import__("pathlib").Path(root).resolve())
    if root_path not in sys.path:
        sys.path.insert(0, root_path)
    from spatial_fidelity.pipeline import checkpoint_current, gate_stage
    if checkpoint:
        return checkpoint_current(context, stage)
    gate_stage(context, stage)
    return True

def _room_twin_recipe_path(context: RunContext, stage: str):
    from pathlib import Path
    if stage == "seed":
        return Path(context.seed_room) / "Room.py"
    if stage in {"author", "publish"}:
        return Path(context.authored_room) / "Room.py"
    return None

def _room_twin_restore_rejected_recipe(context: RunContext, stage: str, path, previous: bytes | None) -> None:
    """Keep a rejected candidate for diagnosis and restore the last accepted recipe."""
    import hashlib
    import os
    from pathlib import Path
    path = Path(path)
    if not path.is_file():
        return
    candidate = path.read_bytes()
    if previous is not None and candidate == previous:
        return
    rejected = context.state_path.parent / "spatial_fidelity" / "rejected"
    rejected.mkdir(parents=True, exist_ok=True)
    archived = rejected / f"{stage}-{hashlib.sha256(candidate).hexdigest()}.py"
    if not archived.exists():
        archived.write_bytes(candidate)
    if previous is None:
        path.unlink()
    else:
        temporary = path.with_suffix(path.suffix + ".restore-tmp")
        temporary.write_bytes(previous)
        os.replace(temporary, path)
'''
        if "import os" not in text.split("class PipelineError", 1)[0]:
            text = text.replace("from __future__ import annotations\n", "from __future__ import annotations\n\nimport os\n", 1)
        text += helper
        reuse_old = '''            if (stage.name not in force and old and same_options and complete_on_disk
                    and StageResult.from_dict(old).ok):'''
        reuse_new = '''            if stage.name in {"ingest", "reconstruct", "seed", "author", "publish"}:
                complete_on_disk = complete_on_disk and _room_twin_spatial_gate(context, stage.name, checkpoint=True)
            if (stage.name not in force and old and same_options and complete_on_disk
                    and StageResult.from_dict(old).ok):'''
        if reuse_old not in text:
            raise RuntimeError("Pinned runner reuse boundary changed; refusing spatial gate patch")
        text = text.replace(reuse_old, reuse_new, 1)
        text = text.replace(
            '            and (self.by_name[name].is_complete is None or self.by_name[name].is_complete(context))\n',
            '            and (self.by_name[name].is_complete is None or self.by_name[name].is_complete(context))\n'
            '            and (name not in {"ingest", "reconstruct", "seed", "author", "publish"}\n'
            '                 or _room_twin_spatial_gate(context, name, checkpoint=True))\n', 1)
        dependency_gate = (
            '                    and (prerequisite not in {"ingest", "reconstruct", "seed", "author", "publish"}\n'
            '                         or _room_twin_spatial_gate(context, prerequisite, checkpoint=True))\n'
        )
        if '_room_twin_spatial_gate(context, prerequisite, checkpoint=True)' not in text:
            dep_anchor = '                    and dependency.is_complete(context)\n'
            if text.count(dep_anchor) != 1:
                raise RuntimeError("Pinned runner prerequisite completion boundary changed; refusing spatial gate patch")
            text = text.replace(dep_anchor, dep_anchor + dependency_gate, 1)
        if ('_room_twin_spatial_gate(context, name, checkpoint=True)' not in text
                or '_room_twin_spatial_gate(context, prerequisite, checkpoint=True)' not in text):
            raise RuntimeError("Pinned runner prerequisite reuse boundary changed; refusing spatial gate patch")
        result_old = '''                result.duration_seconds = time.monotonic() - started

            results.append(result)'''
        result_new = '''                result.duration_seconds = time.monotonic() - started
                if result.ok and stage.name in {"ingest", "reconstruct", "seed", "author", "publish"}:
                    try:
                        _room_twin_spatial_gate(context, stage.name)
                    except Exception as exc:
                        result = StageResult(stage.name, StageStatus.FAILED, error=str(exc))
                        result.duration_seconds = time.monotonic() - started
                        result.details["spatial_fidelity"] = "rejected"

            results.append(result)'''
        if result_old not in text:
            raise RuntimeError("Pinned runner stage boundary changed; refusing spatial gate patch")
        text = text.replace(result_old, result_new, 1)
        text = text.replace(
            '                started = time.monotonic()\n                try:\n',
            '                started = time.monotonic()\n'
            '                spatial_recipe = (_room_twin_recipe_path(context, stage.name)\n'
            '                                  if stage.name in {"seed", "author", "publish"} else None)\n'
            '                spatial_previous = spatial_recipe.read_bytes() if spatial_recipe is not None and spatial_recipe.is_file() else None\n'
            '                try:\n', 1)
        if "spatial_previous = spatial_recipe.read_bytes()" not in text:
            raise RuntimeError("Pinned runner stage start changed; refusing recipe-preservation patch")
        text = text.replace(
            '                        result.details["spatial_fidelity"] = "rejected"\n\n            results.append(result)',
            '                        result.details["spatial_fidelity"] = "rejected"\n'
            '                if not result.ok and spatial_recipe is not None:\n'
            '                    _room_twin_restore_rejected_recipe(context, stage.name, spatial_recipe, spatial_previous)\n\n'
            '            results.append(result)', 1)
        if "_room_twin_restore_rejected_recipe(context, stage.name, spatial_recipe, spatial_previous)" not in text:
            raise RuntimeError("Pinned runner stage result changed; refusing recipe-preservation patch")
        # A forced stage must never be treated as valid because an older report exists.
        runner.write_text(text, encoding="utf-8")
    marker = "ROOM TWIN RECOVERY: reuse complete failed prerequisite"
    if marker not in text:
        old = (
            '                    prerequisite not in completed\n'
            '                    and prior.get(prerequisite, {}).get("status") != StageStatus.FAILED.value\n'
            '                    and dependency.is_complete is not None\n'
            '                    and dependency.is_complete(context)\n'
        )
        new = (
            '                    prerequisite not in completed\n'
            '                    and dependency.is_complete is not None\n'
            '                    and dependency.is_complete(context)\n'
            '                    # ' + marker + '\n'
        )
        runner.write_text(_replace_once(text, runner.name, old, new), encoding="utf-8")

    renderer = package / "room_ops" / "rendering" / "room_render" / "render_vs_capture.py"
    source = renderer.read_text(encoding="utf-8")
    render_marker = "ROOM TWIN RECOVERY: configured Blender executable"
    if render_marker not in source:
        old_resolver = (
            'def _blender_bin() -> str:\n'
            '    d = os.environ.get("LITEREALITY_BLENDER", "")\n'
            '    b = Path(d) / "blender" if d else Path("blender")\n'
            '    return str(b)\n'
        )
        new_resolver = (
            'def _blender_bin() -> str:\n'
            '    d = os.environ.get("LITEREALITY_BLENDER", "")\n'
            '    configured = Path(d) if d else Path("blender")\n'
            '    # ' + render_marker + '\n'
            '    if d and configured.is_file():\n'
            '        return str(configured)\n'
            '    return str(configured / "blender" if d else configured)\n'
        )
        renderer.write_text(_replace_once(source, renderer.name, old_resolver, new_resolver), encoding="utf-8")

    acceptance = package / "pipeline" / "realism_authoring" / "acceptance.py"
    source = acceptance.read_text(encoding="utf-8")
    review_marker = "ROOM TWIN RECOVERY: bounded visual acceptance render"
    if review_marker not in source:
        source = _replace_once(
            source,
            acceptance.name,
            '                "--frames",\n                "6",\n',
            '                "--frames",\n                "6",\n'
            '                "--res-div",\n                "4",\n'
            '                # ' + review_marker + '\n',
        )
    source, _ = re.subn(r'("--res-div",\s*)"(?:4|6|8|12)"', r'\1"8"', source, count=1)
    if review_marker not in source or not re.search(r'"--res-div",\s*"8"', source):
        raise RuntimeError("Strict visual acceptance resolution marker has an incompatible implementation")
    acceptance.write_text(source, encoding="utf-8")

    pair_source = renderer.read_text(encoding="utf-8")
    pair_marker = "ROOM TWIN RECOVERY: pair by numeric frame identity"
    if pair_marker not in pair_source:
        pair_source = _replace_once(
            pair_source,
            renderer.name,
            'def _upright_roll(scan_dir: Path, idx: str) -> int:\n',
            'def _upright_roll(scan_dir: Path, idx: str, pose_path: Path | None = None) -> int:\n',
        )
        pair_source = _replace_once(
            pair_source,
            renderer.name,
            '        d = json.loads((scan_dir / f"{idx}.json").read_text())\n',
            '        d = json.loads((pose_path or (scan_dir / f"{idx}.json")).read_text())\n',
        )
        pair_source = _replace_once(
            pair_source,
            renderer.name,
            '    pairs = []\n'
            '    for rp in sorted(render_dir.glob("frame_*.png")):\n'
            '        idx = rp.stem  # frame_NNNNN\n'
            '        real = scan_dir / f"{idx}.jpg"\n'
            '        if not real.is_file():\n'
            '            continue\n',
            '    pairs = []\n'
            '    # Source scans may use different zero-padding widths for the same frame identity.\n'
            '    captures, poses = {}, {}\n'
            '    for candidate in scan_dir.glob("frame_*.jpg"):\n'
            '        try:\n'
            '            captures.setdefault(int(candidate.stem.rsplit("_", 1)[1]), candidate)\n'
            '        except ValueError:\n'
            '            continue\n'
            '    for candidate in scan_dir.glob("frame_*.json"):\n'
            '        try:\n'
            '            poses.setdefault(int(candidate.stem.rsplit("_", 1)[1]), candidate)\n'
            '        except ValueError:\n'
            '            continue\n'
            '    for rp in sorted(render_dir.glob("frame_*.png")):\n'
            '        idx = rp.stem  # frame_NNNNN\n'
            '        try:\n'
            '            frame_number = int(idx.rsplit("_", 1)[1])\n'
            '        except ValueError:\n'
            '            continue\n'
            '        real = captures.get(frame_number)\n'
            '        if real is None:\n'
            '            continue\n'
            '        pose_path = poses.get(frame_number)\n'
            '        # ' + pair_marker + '\n',
        )
        pair_source = _replace_once(
            pair_source,
            renderer.name,
            '        roll = _upright_roll(scan_dir, idx)\n',
            '        roll = _upright_roll(scan_dir, idx, pose_path)\n',
        )
        renderer.write_text(pair_source, encoding="utf-8")

    pair_source = renderer.read_text(encoding="utf-8")
    encode_marker = "ROOM TWIN RECOVERY: video encoding is optional"
    if encode_marker not in pair_source:
        pair_source = _replace_once(
            pair_source,
            renderer.name,
            '    _encode(pairs, mp4, a.fps)\n',
            '    try:\n'
            '        _encode(pairs, mp4, a.fps)\n'
            '    except FileNotFoundError:\n'
            '        # ' + encode_marker + '\n'
            '        print("[rvc] ffmpeg is unavailable; kept the validated PNG pairs and contact sheet")\n',
        )
        renderer.write_text(pair_source, encoding="utf-8")

    acceptance = package / "pipeline" / "realism_authoring" / "acceptance.py"
    source = acceptance.read_text(encoding="utf-8")
    cache_marker = "ROOM TWIN RECOVERY: persistent visual pair checkpoint"
    if cache_marker not in source:
        helpers = '''

def _review_capture_identity(scan_dir: Path, frame_numbers: list[int]) -> dict | None:
    by_suffix = {"jpg": {}, "json": {}}
    for suffix in by_suffix:
        for path in scan_dir.glob(f"frame_*.{suffix}"):
            try:
                number = int(path.stem.rsplit("_", 1)[1])
            except ValueError:
                continue
            by_suffix[suffix].setdefault(number, path)
    identity = {}
    for number in frame_numbers:
        jpg, pose = by_suffix["jpg"].get(number), by_suffix["json"].get(number)
        if not jpg or not pose:
            return None
        identity[str(number)] = {"jpg": digest(jpg), "pose": digest(pose)}
    return identity


def _save_review_pair_checkpoint(context, fingerprint_value: dict, pairs: list[Path]) -> None:
    import os
    import tempfile

    frame_numbers = sorted(int(p.stem.rsplit("_", 1)[1]) for p in pairs)
    capture_identity = _review_capture_identity(context.capture_dir, frame_numbers)
    if capture_identity is None or len(pairs) < 3:
        return
    cache = context.authoring_root / "review_cache"
    pair_dir = cache / "pairs"
    pair_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for pair in pairs:
        target = pair_dir / pair.name
        temporary = target.with_suffix(target.suffix + ".tmp")
        shutil.copyfile(pair, temporary)
        temporary.replace(target)
        rows.append({"name": target.name, "sha256": digest(target)})
    record = {
        "schema": "visual-pairs/1",
        "fingerprint": fingerprint_value,
        "frame_numbers": frame_numbers,
        "capture_identity": capture_identity,
        "pairs": rows,
    }
    cache.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix="checkpoint-", suffix=".tmp", dir=cache)
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        json.dump(record, stream, indent=2, sort_keys=True)
    Path(name).replace(cache / "checkpoint.json")


def _reuse_review_pair_checkpoint(context, fingerprint_value: dict, evidence: Path) -> list[Path] | None:
    cache = context.authoring_root / "review_cache"
    checkpoint = cache / "checkpoint.json"
    try:
        record = json.loads(checkpoint.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if record.get("schema") != "visual-pairs/1" or record.get("fingerprint") != fingerprint_value:
        return None
    numbers = record.get("frame_numbers")
    if not isinstance(numbers, list) or not numbers or len(numbers) != len(set(numbers)):
        return None
    if record.get("capture_identity") != _review_capture_identity(context.capture_dir, numbers):
        return None
    cached = []
    try:
        from PIL import Image
        for row in record.get("pairs", []):
            path = cache / "pairs" / row["name"]
            if not path.is_file() or digest(path) != row.get("sha256"):
                return None
            with Image.open(path) as image:
                image.verify()
            cached.append(path)
    except (OSError, KeyError, TypeError, ValueError):
        return None
    if len(cached) < 3 or len(cached) != len(numbers):
        return None
    target = evidence / "compare" / "pairs"
    target.mkdir(parents=True, exist_ok=True)
    for path in cached:
        shutil.copy2(path, target / path.name)
    return sorted(target.glob("pair_*.png"))


'''
        if "def _reuse_review_pair_checkpoint(" not in source:
            source = _replace_once(source, acceptance.name, "def assess(context, preview: Path, evidence: Path) -> dict:\n", helpers + "def assess(context, preview: Path, evidence: Path) -> dict:\n")
        source = source.replace(
            "def _review_capture_identity(",
            "# " + cache_marker + "\ndef _review_capture_identity(",
            1,
        )
        old_block = '''        rc, log = run_module(
            context,
            "litereality_agent.room_ops.rendering.room_render.render_vs_capture",
            [
                "--scan",
                context.capture_dir,
                "--room",
                context.authored_room,
                "--out",
                evidence / "compare",
                "--frames",
                "6",
                "--res-div",
                "8",
                # ROOM TWIN RECOVERY: bounded visual acceptance render
            ],
            log_name="acceptance_render",
        )
        pairs = sorted((evidence / "compare" / "pairs").glob("pair_*.png"))
        if rc or len(pairs) < 3:
            raise RuntimeError(
                f"independent review needs at least three successful capture pairs: {log}"
            )
'''
        new_block = '''        pairs = _reuse_review_pair_checkpoint(context, report["fingerprint"], evidence)
        if pairs is None:
            rc, log = run_module(
                context,
                "litereality_agent.room_ops.rendering.room_render.render_vs_capture",
                [
                    "--scan",
                    context.capture_dir,
                    "--room",
                    context.authored_room,
                    "--out",
                    evidence / "compare",
                    "--frames",
                    "6",
                    "--res-div",
                    "8",
                    # ROOM TWIN RECOVERY: bounded visual acceptance render
                ],
                log_name="acceptance_render",
            )
            pairs = sorted((evidence / "compare" / "pairs").glob("pair_*.png"))
            if rc or len(pairs) < 3:
                raise RuntimeError(
                    f"independent review needs at least three successful capture pairs: {log}"
                )
            _save_review_pair_checkpoint(context, report["fingerprint"], pairs)
'''
        if old_block in source:
            source = source.replace(old_block, new_block, 1)
        elif ('pairs = _reuse_review_pair_checkpoint(context, report["fingerprint"], evidence)' not in source
              or '_save_review_pair_checkpoint(context, report["fingerprint"], pairs)' not in source):
            raise RuntimeError(f"Expected a known visual acceptance checkpoint block in {acceptance.name}.")
        acceptance.write_text(source, encoding="utf-8")

    # Upgrade existing pair checkpoints too. Only acceptance depends on this fingerprint.
    if '"capture_backend":' not in source:
        source = _replace_once(source, acceptance.name, "def fingerprint(room: Path, preview: Path) -> dict:",
                               "def fingerprint(room: Path, preview: Path) -> dict:\n    import os")
        source = _replace_once(source, acceptance.name, '        "source": {str(p.relative_to(room))',
                               '        "capture_backend": os.environ.get("LR_RENDER_BACKEND", "native"),\n'
                               '        "source": {str(p.relative_to(room))')
        source = _replace_once(source, acceptance.name, '    return sorted(target.glob("pair_*.png"))',
                               '    if sorted(p.name for p in cached) != sorted(f"pair_{i:05d}.png" for i in numbers):\n'
                               '        return None\n'
                               '    return sorted(target / p.name for p in cached)')
        source = _replace_once(source, acceptance.name, '        if pairs is None:\n            rc, log = run_module(',
                               '        if not pairs or len(pairs) != 6:\n'
                               '            import tempfile\n'
                               '            comparison = Path(tempfile.mkdtemp(prefix="compare-", dir=evidence))\n'
                               '            rc, log = run_module(')
        source = _replace_once(source, acceptance.name, '                    evidence / "compare",',
                               '                    comparison,')
        source = _replace_once(source, acceptance.name, 'sorted((evidence / "compare" / "pairs").glob',
                               'sorted((comparison / "pairs").glob')
        source = source.replace("if rc or len(pairs) < 3:", "if rc or len(pairs) != 6:").replace(
            "at least three successful capture pairs", "six successful capture pairs")
        acceptance.write_text(source, encoding="utf-8")


def _install_procedural_workspace(package: Path) -> None:
    """Give each procedural job its own writable directory and keep the skill read-only."""
    path = package / "models" / "object_generation" / "generate.py"
    if not path.is_file():
        raise RuntimeError(f"Pinned upstream procedural generator is missing: {path}")
    text = path.read_text(encoding="utf-8")
    fixed = (
        "cwd=job.glb.parent,\n"
        "        read_roots=(job.image, AGENT_PKG / '.claude' / 'skills' / SKILL_NAME),\n"
        "        capability_tools=(\"fetch_material\",),\n"
        "        capability_scene=job.glb.parent,"
    )
    old = "cwd=AGENT_PKG,\n        read_roots=(job.image.parent, job.glb.parent),\n"
    legacy_fixed = (
        "cwd=job.glb.parent,\n"
        "        read_roots=(job.image.parent, AGENT_PKG),\n"
        "        capability_tools=(\"fetch_material\",),\n"
        "        capability_scene=job.glb.parent,"
    )
    if old in text:
        text = text.replace(
            old,
            "cwd=job.glb.parent,\n"
            "        read_roots=(job.image, AGENT_PKG / '.claude' / 'skills' / SKILL_NAME),\n"
            "        capability_tools=(\"fetch_material\",),\n"
            "        capability_scene=job.glb.parent,\n",
            1,
        )
    elif legacy_fixed in text:
        text = text.replace(legacy_fixed, fixed, 1)
    elif fixed not in text and not (
            "cwd=job.glb.parent," in text
            and "read_roots=tuple([job.image, job.glb.parent" in text
            and 'capability_tools=("fetch_material",)' in text
            and "capability_scene=job.glb.parent" in text):
        raise RuntimeError(
            "Expected one pinned procedural SessionSpec workspace block; refusing to patch "
            "an incompatible upstream layout."
        )
    texture_note = "# room-twin: controlled PBR texture retrieval"
    if texture_note not in text:
        text = _replace_once(
            text,
            path.name,
            "    spec = providers.SessionSpec(\n        prompt=prompt,",
            "    " + texture_note + "\n"
            '    prompt += ("\\n\\nFor PBR textures, call mcp__cap__fetch_material. "\n'
            '                "The tool stages diffuse, roughness and normal maps in textures/ and returns container paths. "\n'
            '                "Command execution has no network access; do not use curl or direct downloads.")\n'
            "    spec = providers.SessionSpec(\n        prompt=prompt,",
        )
    path.write_text(text, encoding="utf-8")


def _install_procedural_box_axes(package: Path) -> None:
    """Keep the original scan axes distinct from the Blender build and glTF axes."""
    generator = package / "models" / "object_generation" / "generate.py"
    text = generator.read_text(encoding="utf-8")
    marker = "# room-twin: procedural box axes"
    if marker not in text:
        start = text.index("def _dims_str(meta: dict) -> str:")
        end = text.index("\n\ndef load_scene_objects(", start)
        text = text[:start].rstrip() + '''
    gltf_dimensions: tuple[float, float, float] | None = None


# room-twin: procedural box axes
def _gltf_dimensions(meta: dict) -> tuple[float, float, float] | None:
    # RoomPlan and glTF local dimensions use width, height, depth.
    values = meta.get("bbox")
    if values is None:
        values = meta.get("size")
    if values is not None:
        import numpy as np

        try:
            dims = np.asarray(values, dtype=float).reshape(-1)[:3]
        except (TypeError, ValueError):
            return None
        if len(dims) == 3 and np.isfinite(dims).all() and (dims > 0).all():
            return tuple(float(value) for value in dims)
    return None


def _dims_str(meta: dict) -> str:
    dims = _gltf_dimensions(meta)
    if dims is None:
        return "unknown (match the reference proportions)"
    width, height, depth = dims
    return f"{width:.2f} (X, width) x {depth:.2f} (Y, depth) x {height:.2f} (Z, height)"


def _probe_job(job: Job) -> dict:
    report = probe_glb(job.glb)
    measured = report.get("extents")
    expected = job.gltf_dimensions
    if report.get("pass") and expected and measured and len(measured) == 3:
        # Reject the specific legacy height/depth swap, without treating padded
        # scanner boxes as exact geometry requirements for every model feature.
        width, height, depth = expected
        swapped = (width, depth, height)
        error = max(abs(actual - target) / target for actual, target in zip(measured, expected))
        swapped_error = max(abs(actual - target) / target for actual, target in zip(measured, swapped))
        if error > 0.15 and swapped_error < 0.05:
            report["pass"] = False
            report["violations"].append({"severity": "hard", "check": "height-depth-swap", "part": job.name,
                                          "detail": f"glTF extents {measured} appear axis-swapped; build for {job.dims}"})
    return report
''' + text[end:]
        text = _replace_once(text, generator.name, '                    dims=_dims_str(meta_by_name.get(r["name"], {})),',
                             '                    gltf_dimensions=_gltf_dimensions(meta_by_name.get(r["name"], {})),\n'
                             '                    dims=_dims_str(meta_by_name.get(r["name"], {})),')
        text = _replace_once(text, generator.name, 'report = probe_glb(job.glb) if job.glb.is_file()',
                             'report = _probe_job(job) if job.glb.is_file()')
        start = text.index("def verify(job: Job) -> bool:")
        text = text[:start] + text[start:].replace("report = probe_glb(job.glb)", "report = _probe_job(job)", 1)
        generator.write_text(text, encoding="utf-8")

    probe = (generator.parent / "articulated-glb-agent" / ".claude" / "skills"
             / "image-to-articulated-glb" / "scripts" / "probe_glb.py")
    text = probe.read_text(encoding="utf-8")
    text = _replace_idempotently(text, probe.name, '        "n_parts": len(parts),',
        '        "n_parts": len(parts),\n'
        '        "extents": [max(p["aabb"][1][i] for p in parts) - min(p["aabb"][0][i] for p in parts)\n'
        '                    for i in range(3)] if parts else None,')
    probe.write_text(text, encoding="utf-8")


def _install_procedural_checkpoint(package: Path) -> None:
    """Require a fingerprinted physics and visual verdict before reusing a build."""
    source = HERE / "procedural_checkpoint.py"
    if not source.is_file():
        source = Path(__file__).resolve().parent / "procedural_checkpoint.py"
    destination = package / "models" / "object_generation" / "room_twin_checkpoint.py"
    destination.write_bytes(source.read_bytes())
    generator = destination.parent / "generate.py"
    text = generator.read_text(encoding="utf-8")
    marker = "# room-twin: validated procedural checkpoint"
    if marker not in text:
        old = '''        if args.skip_existing and not reasons:
            job.status = "skipped"
            drop_build_recipe(job.glb.parent)  # clean recipes left by earlier runs too
            print(f"[skip] {job.scan}/{job.name} ({job.category}) — already built", flush=True)
            return'''
        new = '''        if args.skip_existing and not reasons:
            from litereality_agent.models.object_generation.room_twin_checkpoint import (
                checkpoint_current, publish_checkpoint,
            )
            # room-twin: validated procedural checkpoint
            if not checkpoint_current(job.glb.parent, job.image):
                physics = await asyncio.to_thread(physics_report, job)
                job.physics = physics
                completeness = (await asyncio.to_thread(completeness_report, job)
                                if physics.get("pass") is True else {"pass": False})
                job.completeness = completeness
                if physics.get("pass") is True and completeness.get("pass") is True:
                    publish_checkpoint(job.glb.parent, job.image)
                else:
                    if physics.get("pass") is not True:
                        reasons.append("saved physics validation failed")
                    else:
                        missing = "; ".join(completeness.get("missing") or [])
                        reasons.append("saved visual completeness failed" + (f": {missing}" if missing else ""))
            if not reasons:
                job.status = "skipped"
                drop_build_recipe(job.glb.parent)
                print(f"[skip] {job.scan}/{job.name} ({job.category}) — validated build", flush=True)
                return'''
        text = _replace_once(text, generator.name, old, new)
        old_pass = '''                if comp.get("pass", False):
                    job.status = "ok"
                    drop_build_recipe(job.glb.parent)'''
        new_pass = '''                if comp.get("pass", False):
                    from litereality_agent.models.object_generation.room_twin_checkpoint import publish_checkpoint
                    publish_checkpoint(job.glb.parent, job.image)
                    job.status = "ok"
                    drop_build_recipe(job.glb.parent)'''
        text = _replace_once(text, generator.name, old_pass, new_pass)
        generator.write_text(text, encoding="utf-8")
    elif "checkpoint_current(job.glb.parent)" in text:
        text = text.replace("checkpoint_current(job.glb.parent)", "checkpoint_current(job.glb.parent, job.image)")
        generator.write_text(text, encoding="utf-8")
    elif "job.completeness = completeness" not in text:
        text = _replace_once(
            text, generator.name,
            '                physics = await asyncio.to_thread(physics_report, job)\n'
            '                completeness = (await asyncio.to_thread(completeness_report, job)\n'
            '                                if physics.get("pass") is True else {"pass": False})\n'
            '                if physics.get("pass") is True and completeness.get("pass") is True:\n'
            '                    publish_checkpoint(job.glb.parent, job.image)\n'
            '                else:\n'
            '                    reasons.append("saved physics or visual completeness could not be verified")\n',
            '                physics = await asyncio.to_thread(physics_report, job)\n'
            '                job.physics = physics\n'
            '                completeness = (await asyncio.to_thread(completeness_report, job)\n'
            '                                if physics.get("pass") is True else {"pass": False})\n'
            '                job.completeness = completeness\n'
            '                if physics.get("pass") is True and completeness.get("pass") is True:\n'
            '                    publish_checkpoint(job.glb.parent, job.image)\n'
            '                else:\n'
            '                    if physics.get("pass") is not True:\n'
            '                        reasons.append("saved physics validation failed")\n'
            '                    else:\n'
            '                        missing = "; ".join(completeness.get("missing") or [])\n'
            '                        reasons.append("saved visual completeness failed" + (f": {missing}" if missing else ""))\n',
        )
        generator.write_text(text, encoding="utf-8")
    text = generator.read_text(encoding="utf-8")
    if "routed_reference" not in text and 'ref = Path(r["reference"])' in text:
        text = _replace_once(text, generator.name, '            ref = Path(r["reference"])',
            '            from .room_twin_checkpoint import routed_reference\n'
            '            ref = routed_reference(work, scan, r["name"], r["reference"])')
        generator.write_text(text, encoding="utf-8")
    flow = package / "pipeline" / "scene_init" / "flow.py"
    text = flow.read_text(encoding="utf-8")
    if "# Verified neural progress" not in text:
        text = _replace_idempotently(text, flow.name,
        '    if (recon / f"{name}.glb").is_file():\n        return True',
        '    if (recon / f"{name}.glb").is_file() and (recon / f"{name}.trellis.json").is_file():\n        return True')
    old = '''    return any(d.glob("*.glb")) and (d / "object.py").is_file() and (d / "object.md").is_file()'''
    new = '''    from litereality_agent.models.object_generation.room_twin_checkpoint import checkpoint_current
    work = config.work_root()
    scan = config.current_scan()
    opening_reference = work / "opening_refs" / scan / name / "reference_1024.png"
    if opening_reference.is_file():
        return checkpoint_current(d, opening_reference)
    try:
        routing = json.loads((work / "routing" / "routing_manifest.json").read_text(encoding="utf-8"))
        entries = routing.get("scans", {}).get(scan, [])
        references = [row["reference"] for row in entries if row.get("name") == name
                      and row.get("route") == "procedural"]
        return len(references) == 1 and checkpoint_current(d, references[0])
    except (OSError, KeyError, TypeError, ValueError):
        return False'''
    previous = '''    from litereality_agent.models.object_generation.room_twin_checkpoint import checkpoint_current
    return checkpoint_current(d)'''
    if "routed_reference" in text:
        text = text.replace("checkpoint_current, routed_reference", "checkpoint_current").replace(
            "checkpoint_current(d, routed_reference(work, scan, name, references[0]))", "checkpoint_current(d, references[0])")
    if previous in text:
        text = _replace_once(text, flow.name, previous, new)
    else:
        text = _replace_idempotently(text, flow.name, old, new)
    if "# Verified neural progress" not in text:
        text = _replace_once(text, flow.name,
            '    if (recon / f"{name}.glb").is_file() and (recon / f"{name}.trellis.json").is_file():\n        return True',
            """    # Verified neural progress
    if (recon / f"{name}.glb").is_file() and (recon / f"{name}.trellis.json").is_file():
        import os
        from .reconstruct.flow import collect_references
        from litereality_agent.models.trellis.router import TrellisRouterService
        from litereality_agent.models.trellis.remote_service import _image_bytes, _sha256
        try:
            refs = [p for key, p in collect_references(config.current_scan()) if key == name]
            if len(refs) != 1:
                return False
            service = TrellisRouterService()
            return service.cache_matches(service._read_metadata(recon / f"{name}.trellis.json"),
                recon / f"{name}.glb", _sha256(_image_bytes(refs[0])[0]), int(os.environ.get("TRELLIS_SEED", "42")))
        except (OSError, RuntimeError, ValueError, TypeError, KeyError):
            return False""")
    text = text.replace("room_twin_checkpoint import checkpoint_current",
                        "room_twin_checkpoint import checkpoint_current, routed_reference").replace(
        "checkpoint_current(d, references[0])", "checkpoint_current(d, routed_reference(work, scan, name, references[0]))")
    flow.write_text(text, encoding="utf-8")


def _install_procedural_resume_progress(package: Path) -> None:
    """Direct interrupted jobs toward completing their existing deliverables."""
    generator = package / "models" / "object_generation" / "generate.py"
    text = generator.read_text(encoding="utf-8")
    marker = "# room-twin: procedural interrupted-work recovery"
    if marker not in text:
        old = '''        feedback = ""
        for attempt in range(1, args.retries + 2):'''
        new = '''        feedback = ""
        if args.skip_existing and job.glb.parent.exists():
            saved = resume_note(job)
            if saved:
                # room-twin: procedural interrupted-work recovery
                feedback = saved + (
                    "\\nComplete the existing work before further cosmetic iterations. "
                    "Inspect the current recipe and previews, correct any geometry or "
                    "reference mismatch, and emit the required self-contained object.py "
                    "and object.md. Run the existing probe and required checks. "
                    "Preserve the current geometry unless evidence supports a change."
                )
        for attempt in range(1, args.retries + 2):'''
        text = _replace_once(text, generator.name, old, new)
    context_marker = "# room-twin: procedural repair context v1"
    if context_marker not in text:
        text = _replace_once(
            text, generator.name,
            '    existing = [p.name for p in sorted(d.glob("build_*.py"))]\n'
            '    existing += [n for n in ("object.py",) if (d / n).is_file()]\n',
            '    existing = [p.name for p in sorted(d.glob("build_*.py"))]\n'
            '    existing += [n for n in (job.glb.name, "object.py", "object.md") if (d / n).is_file()]\n'
            '    existing += [str(p.relative_to(d)) for p in sorted((d / "previews").glob("*.png"))]\n',
        )
        text = _replace_once(
            text, generator.name,
            '+ "Read the build recipe, make the SMALLEST change that fixes the issues below, then "\n',
            '+ "Inspect the existing GLB, object.py recipe, object.md and previews before editing. "\n'
            '+ "Make the SMALLEST change that fixes the issues below, then "\n',
        )
        text = _replace_once(
            text, generator.name,
            '    # room-twin: controlled PBR texture retrieval\n',
            '    # room-twin: procedural repair context v1\n'
            '    source_evidence = os.environ.get("LR_SPATIAL_EVIDENCE_DIR", "").strip()\n'
            '    if source_evidence and Path(source_evidence).is_dir():\n'
            '        prompt += ("\\n\\nORIGINAL SCAN EVIDENCE (read-only): " + str(Path(source_evidence).resolve())\n'
            '                   + ". Confirm reported visual features against relevant original RGB frames. "\n'
            '                   + "Preserve the RoomPlan dimensions and placement supplied above.")\n'
            '    # room-twin: controlled PBR texture retrieval\n',
        )
        roots_old = "        read_roots=(job.image, AGENT_PKG / '.claude' / 'skills' / SKILL_NAME),\n"
        roots_new = (
            "        read_roots=tuple([job.image, job.glb.parent, AGENT_PKG / '.claude' / 'skills' / SKILL_NAME]\n"
            "                         + ([Path(source_evidence).resolve()]\n"
            "                            if source_evidence and Path(source_evidence).is_dir() else [])),\n"
        )
        if roots_old in text:
            text = _replace_once(text, generator.name, roots_old, roots_new)
        elif roots_new not in text:
            raise RuntimeError("Procedural recovery marker found with unknown read-root configuration")
        text = _replace_once(
            text, generator.name,
            '                    "Preserve the current geometry unless evidence supports a change."\n'
            '                )\n'
            '        for attempt in range(1, args.retries + 2):',
            '                    "Preserve the current geometry unless evidence supports a change."\n'
            '                )\n'
            '            if job.physics and job.physics.get("pass") is not True:\n'
            '                feedback += physics_feedback(job.physics)\n'
            '            if job.completeness and job.completeness.get("pass") is not True:\n'
            '                feedback += completeness_feedback(job.completeness)\n'
            '        for attempt in range(1, args.retries + 2):',
        )
        text = text.replace(
            '                    feedback = resume_note(job) + physics_feedback(physics)\n',
            '                    job.physics = physics\n'
            '                    feedback = resume_note(job) + physics_feedback(physics)\n',
        )
        text = text.replace(
            '                job.status = "failed"\n'
            '                job.error = "incomplete: " + "; ".join(comp.get("missing") or [])[:150]\n',
            '                job.status = "failed"\n'
            '                job.completeness = comp\n'
            '                job.error = "incomplete: " + "; ".join(comp.get("missing") or [])[:150]\n',
        )
        generator.write_text(text, encoding="utf-8")
    elif ('job.completeness and job.completeness.get("pass") is not True' not in text
          or "ORIGINAL SCAN EVIDENCE (read-only)" not in text
          or "Inspect the existing GLB, object.py recipe, object.md and previews" not in text):
        raise RuntimeError("Procedural recovery marker found with incomplete repair context")


def _install_procedural_validation_fail_closed(package: Path) -> None:
    """Keep procedural verification from treating missing checks or exceptions as success."""
    path = package / "models" / "object_generation" / "generate.py"
    text = path.read_text(encoding="utf-8")
    marker = "# room-twin: procedural validation fails closed"
    if marker not in text:
        text = text.replace(
            '"""Run the semantic QC probe on a built GLB → its report dict. Never hard-gate on our own\n'
            '    tooling breaking: if the probe itself errors, return a pass-through report with a note."""',
            '"""Run the semantic QC probe on a built GLB; probe failures fail validation."""',
        )
        text = text.replace(
            '"""VLM check: does the render capture every salient feature of the reference? (probe_glb is\n'
            '    geometry-only and blind to missing hooks/handles/trim.) Never hard-fails on VLM errors."""',
            '"""Check reference completeness; unavailable or failed checks do not pass validation."""',
        )
        text = _replace_once(
            text,
            path.name,
            '        return json.loads(proc.stdout)\n'
            '    except Exception as e:  # noqa: BLE001\n'
            '        return {"pass": True, "violations": [], "probe_error": f"{type(e).__name__}: {e}"}',
            '        if proc.returncode != 0:\n'
            '            raise RuntimeError(f"probe exited {proc.returncode}: {proc.stderr[-1000:]}")\n'
            '        return json.loads(proc.stdout)\n'
            '    except Exception as e:  # noqa: BLE001\n'
            '        return {"pass": False, "violations": [{"severity": "hard", '
            '"check": "probe-execution", "part": glb.name, "detail": f"{type(e).__name__}: {e}"}], '
            '"probe_error": f"{type(e).__name__}: {e}"}',
        )
        text = _replace_once(
            text,
            path.name,
            '    if not job.image or not Path(job.image).is_file() or not renders:\n'
            '        return {"pass": True, "missing": [], "notes": "no reference or renders"}',
            '    if not job.image or not Path(job.image).is_file() or not renders:\n'
            '        return {"pass": False, "missing": ["reference image or rendered previews unavailable"]}',
        )
        text = _replace_once(
            text,
            path.name,
            '        return json.loads(proc.stdout)\n'
            '    except Exception as e:  # noqa: BLE001\n'
            '        return {"pass": True, "missing": [], "notes": f"completeness error: {type(e).__name__}"}',
            '        if proc.returncode != 0:\n'
            '            raise RuntimeError(f"completeness check exited {proc.returncode}: {proc.stderr[-1000:]}")\n'
            '        return json.loads(proc.stdout)\n'
            '    except Exception as e:  # noqa: BLE001\n'
            '        return {"pass": False, "missing": ["completeness check failed"], '
            '"notes": f"completeness error: {type(e).__name__}: {e}"}',
        )
        if text.count('report.get("pass", True)') != 2:
            raise RuntimeError("Expected two procedural validation pass defaults in pinned generator")
        text = text.replace('report.get("pass", True)', 'report.get("pass", False)')
        text = text.replace(
            'PROBE_SCRIPT = AGENT_PKG / ".claude"',
            marker + '\nPROBE_SCRIPT = AGENT_PKG / ".claude"',
            1,
        )

    elif 'report.get("pass", False)' not in text or '"probe-execution"' not in text:
        raise RuntimeError("Procedural validation patch marker found with incompatible source layout")
    path.write_text(text, encoding="utf-8")

    # The upstream VLM script historically treated parse errors, absent renders, and VLM errors
    # as a successful completeness result. Preserve its prompt and Qwen integration, but fail
    # closed unless it returns the required structured schema.
    completeness = (package / "models" / "object_generation" / "articulated-glb-agent" / ".claude"
                    / "skills" / "image-to-articulated-glb" / "scripts" / "completeness_check.py")
    if not completeness.is_file():
        raise RuntimeError(f"Pinned upstream completeness checker is missing: {completeness}")
    # Keep the independent post-agent completeness gate blocking, even when older code expected
    # optional keys to mean success.
    cgate_marker = "# room-twin: final completeness gate fails closed"
    if cgate_marker not in text:
        text = _replace_once(
            text, path.name, 'if comp.get("pass", True):', 'if comp.get("pass", False):'
        )
        text = text.replace("COMPLETENESS_SCRIPT = AGENT_PKG", cgate_marker + "\nCOMPLETENESS_SCRIPT = AGENT_PKG", 1)
        path.write_text(text, encoding="utf-8")
    elif 'if comp.get("pass", False):' not in text:
        raise RuntimeError("Final completeness gate marker found with incompatible process check")

    # The completeness checker uses exit status 1 for a valid structured rejection.
    # Preserve its JSON finding so procedural retries receive the exact missing feature
    # instead of a generic subprocess error. Exit 2 and malformed output still fail closed.
    report_marker = "# room-twin: preserve structured completeness rejection"
    report_old = (
        '        if proc.returncode != 0:\n'
        '            raise RuntimeError(f"completeness check exited {proc.returncode}: {proc.stderr[-1000:]}")\n'
        '        return json.loads(proc.stdout)\n'
    )
    report_new = (
        '        # room-twin: preserve structured completeness rejection\n'
        '        report = json.loads(proc.stdout)\n'
        '        if not isinstance(report, dict) or type(report.get("pass")) is not bool:\n'
        '            raise RuntimeError("completeness checker returned an invalid report schema")\n'
        '        if proc.returncode == 0:\n'
        '            return report\n'
        '        if proc.returncode == 1 and report.get("pass") is False:\n'
        '            return report\n'
        '        raise RuntimeError(\n'
        '            f"completeness check exited {proc.returncode}: "\n'
        '            f"{proc.stderr[-1000:]} {proc.stdout[-1000:]}"\n'
        '        )\n'
    )
    if report_marker not in text:
        text = _replace_once(text, path.name, report_old, report_new)
    elif report_new not in text:
        raise RuntimeError("Completeness report marker found with incompatible result handling")
    path.write_text(text, encoding="utf-8")

    physics_marker = "# room-twin: upstream physics gate"
    physics_code = '''# room-twin: upstream physics gate
def physics_report(job: Job) -> dict:
    """Run the pinned upstream MuJoCo gate; unavailable tools never count as a pass."""
    if not job.glb.is_file():
        return {"pass": False, "error": "GLB not produced"}
    cmd = [sys.executable, "-m", "litereality_agent.models.object_generation.sim", "check", str(job.glb)]
    try:
        child_env = {k: v for k, v in os.environ.items()
                     if not any(secret in k.upper() for secret in
                                ("API_KEY", "VIRTUAL_KEY", "MASTER_KEY", "TOKEN_SECRET"))}
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env=child_env)
        sim_dir = job.glb.parent / "sim"
        sim_dir.mkdir(parents=True, exist_ok=True)
        (sim_dir / "physics-check.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
        report_path = sim_dir / f"{job.glb.stem}.sim_check.json"
        report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else None
        passed = proc.returncode == 0 and isinstance(report, dict) and report.get("pass") is True
        return {"pass": bool(passed), "report": report,
                "error": None if passed else f"physics check exited {proc.returncode}: {proc.stderr[-1200:]}",
                "log": str(sim_dir / "physics-check.log")}
    except Exception as e:  # noqa: BLE001
        return {"pass": False, "error": f"{type(e).__name__}: {e}"}


def physics_feedback(report: dict) -> str:
    return ("\\n\\n## PHYSICS SIMULATION FAILED — fix the build and rerun the upstream check:\\n"
            + str(report.get("error") or report.get("report") or "no passing physics report")[:2000]
            + "\\nUse check_physics for focused feedback; preserve the existing recipe and rebuild.")
'''
    if physics_marker not in text:
        if '    completeness: dict = field(default_factory=dict)  # last reference-vs-render VLM report' not in text:
            raise RuntimeError("Expected Job completeness field for physics report integration")
        text = text.replace(
            '    completeness: dict = field(default_factory=dict)  # last reference-vs-render VLM report',
            '    completeness: dict = field(default_factory=dict)  # last reference-vs-render VLM report\n'
            '    physics: dict = field(default_factory=dict)  # pinned upstream MuJoCo simulation report',
            1,
        )
        text = text.replace("COMPLETENESS_SCRIPT = AGENT_PKG", physics_code + "\nCOMPLETENESS_SCRIPT = AGENT_PKG", 1)
        text = _replace_once(
            text, path.name,
            '            if await asyncio.to_thread(verify, job):\n'
            '                # Passed geometry; now the completeness gate (VLM: does it match the reference?).\n'
            '                comp = (',
            '            if await asyncio.to_thread(verify, job):\n'
            '                physics = await asyncio.to_thread(physics_report, job)\n'
            '                job.physics = physics\n'
            '                if not physics.get("pass", False):\n'
            '                    job.status = "failed"\n'
            '                    job.error = "physics simulation failed: " + str(physics.get("error") or "no pass")[:180]\n'
            '                    feedback = resume_note(job) + physics_feedback(physics)\n'
            '                    print(f"[fail] {job.scan}/{job.name}: {job.error}", file=sys.stderr)\n'
            '                    continue\n'
            '                # Passed geometry and physics; now check visual completeness.\n'
            '                comp = (',
        )
        text = _replace_once(
            text, path.name,
            '                comp = (\n'
            '                    {"pass": True}\n'
            '                    if getattr(args, "no_completeness", False)\n'
            '                    else await asyncio.to_thread(completeness_report, job)\n'
            '                )',
            '                comp = await asyncio.to_thread(completeness_report, job)',
        )
        path.write_text(text, encoding="utf-8")
    elif 'physics simulation failed:' not in text or 'job.physics = physics' not in text:
        raise RuntimeError("Physics gate marker found with incompatible process integration")
    fixed_cli_help = re.sub(
        r'help="skip the reference-vs-render completeness VLM gate.*?geometry probe only"\)',
        'help="deprecated; the final completeness gate always runs")',
        text,
        count=1,
        flags=re.S,
    )
    if fixed_cli_help != text:
        text = fixed_cli_help
        path.write_text(text, encoding="utf-8")
    ctext = completeness.read_text(encoding="utf-8")
    cmarker = "# room-twin: completeness fails closed"
    if cmarker not in ctext and "# room-twin: defer container VLM to host gate" not in ctext:
        ctext = _replace_once(
            ctext, completeness.name,
            'if m else {"pass": True, "missing": [], "notes": "unparsed"}',
            'if m else {"pass": False, "missing": ["unparseable completeness response"], "notes": "unparsed"}',
        )
        ctext = _replace_once(
            ctext, completeness.name,
            'return {"pass": True, "missing": [], "notes": "no renders to compare", "error": "no_renders"}',
            'return {"pass": False, "missing": ["render previews unavailable"], "notes": "no renders to compare", "error": "no_renders"}',
        )
        fail_open_vlm = 'return {"pass": True, "missing": [], "notes": f"vlm error: {type(e).__name__}", "error": str(e)}'
        if fail_open_vlm in ctext:
            ctext = ctext.replace(
                fail_open_vlm,
                'return {"pass": False, "missing": ["completeness visual analysis failed"], "notes": f"vlm error: {type(e).__name__}", "error": str(e)}',
                1,
            )
        elif 'raise RuntimeError(f"completeness visual analysis failed:' not in ctext:
            raise RuntimeError(f"{completeness.name} has an unrecognized visual-analysis failure path")
        ctext = _replace_once(
            ctext, completeness.name,
            '    data.setdefault("pass", True)\n'
            '    data.setdefault("missing", [])\n'
            '    data.setdefault("notes", "")\n'
            '    return data',
            '    data.setdefault("pass", False)\n'
            '    data.setdefault("missing", [])\n'
            '    data.setdefault("notes", "")\n'
            '    if type(data.get("pass")) is not bool or not isinstance(data.get("missing"), list):\n'
            '        return {"pass": False, "missing": ["invalid completeness response schema"], "notes": "invalid schema"}\n'
            '    return data',
        )
        ctext = cmarker + "\n" + ctext
        completeness.write_text(ctext, encoding="utf-8")
    elif '"pass": False' not in ctext or 'setdefault("pass", False)' not in ctext:
        raise RuntimeError("Completeness fail-closed marker found with incompatible checker source")

    # Procedural-agent commands run in an isolated Docker container without host gateway
    # modules or credentials. Defer that duplicate in-container VLM check when the gateway
    # is unavailable; generate.py still runs the independent host-side completeness gate
    # and fails closed before accepting the asset.
    ctext = completeness.read_text(encoding="utf-8")
    defer_marker = "# room-twin: defer container VLM to host gate"
    if defer_marker not in ctext:
        matches = [
            line for line in ctext.splitlines()
            if "completeness visual analysis failed" in line
            and (line.lstrip().startswith("raise RuntimeError(") or line.lstrip().startswith('return {"pass": False'))
        ]
        if len(matches) != 1:
            raise RuntimeError(f"Expected one completeness VLM failure result in {completeness.name}, found {len(matches)}.")
        line = matches[0]
        indent = line[: len(line) - len(line.lstrip())]
        replacement = (
            indent + "# Only the isolated procedural container lacks the gateway. The host-side final gate\n"
            + indent + "# uses the same checker with the gateway available and remains mandatory.\n"
            + indent + "if not Path(gateway_dir).is_dir():\n"
            + indent + '    return {"pass": True, "missing": [], "notes": "visual analysis deferred to mandatory host-side final gate", "deferred": True}\n'
            + indent + line.lstrip()
        )
        ctext = ctext.replace(line, replacement, 1)
        ctext = ctext.replace(cmarker, cmarker + "\n" + defer_marker, 1)
        completeness.write_text(ctext, encoding="utf-8")
    elif '"deferred": True' not in ctext or 'if not Path(gateway_dir).is_dir()' not in ctext:
        raise RuntimeError("Completeness deferral marker found with incompatible checker source")


def _install_procedural_artifact_freshness(package: Path) -> None:
    """Reject saved recipes, GLBs and previews that do not describe the same build."""
    path = package / "models" / "object_generation" / "generate.py"
    text = path.read_text(encoding="utf-8")
    marker = "# room-twin: procedural artifacts must be fresh"
    if marker not in text:
        helper = '''# room-twin: procedural artifacts must be fresh
def _artifact_staleness_reasons(job: Job) -> list[str]:
    if not job.glb.is_file():
        return []
    try:
        glb_mtime = job.glb.stat().st_mtime_ns
        recipe = job.glb.parent / "object.py"
        reasons = []
        if recipe.is_file() and recipe.stat().st_mtime_ns > glb_mtime:
            reasons.append("GLB is older than object.py; rebuild the current recipe")
        if recipe.is_file():
            for builder in sorted(job.glb.parent.glob("build_*.py")):
                if builder.stat().st_mtime_ns > recipe.stat().st_mtime_ns:
                    reasons.append(
                        f"object.py is older than {builder.name}; regenerate object.py from it with "
                        "make_selfcontained.py before rebuilding"
                    )
        previews = job.glb.parent / "previews"
        current = ([p for p in previews.glob("*.png")
                    if p.stat().st_mtime_ns >= glb_mtime] if previews.is_dir() else [])
        if len(current) < 2:
            reasons.append("fewer than two render previews are current with the GLB; rebuild then rerender")
        return reasons
    except OSError as exc:
        return [f"could not verify recipe/render freshness: {type(exc).__name__}: {exc}"]

'''
        text = _replace_once(
            text, path.name, "def verify_reasons(job: Job) -> list[str]:\n",
            helper + "def verify_reasons(job: Job) -> list[str]:\n",
        )
        text = _replace_once(
            text, path.name,
            '    n_prev = len(list(previews.glob("*.png"))) if previews.is_dir() else 0\n'
            '    missing = []\n',
            '    n_prev = len(list(previews.glob("*.png"))) if previews.is_dir() else 0\n'
            '    missing = _artifact_staleness_reasons(job)\n',
        )
        text = _replace_once(
            text, path.name,
            '        job.glb.is_file()\n'
            '        and n_prev >= 2\n',
            '        job.glb.is_file()\n'
            '        and not _artifact_staleness_reasons(job)\n'
            '        and n_prev >= 2\n',
        )
        text = _replace_once(
            text, path.name,
            '            saved = resume_note(job)\n'
            '            if saved:\n'
            '                # room-twin: procedural interrupted-work recovery\n',
            '            saved = resume_note(job)\n'
            '            if saved:\n'
            '                stale = _artifact_staleness_reasons(job)\n'
            '                if stale:\n'
            '                    saved += ("\\n\\n## STALE BUILD OR RENDER ARTIFACTS\\n"\n'
            '                              + "\\n".join(f"- {item}" for item in stale)\n'
            '                              + "\\nRebuild the GLB from the current object.py recipe, then render "\n'
            '                                "at least two fresh previews of that GLB before validation.")\n'
            '                # room-twin: procedural interrupted-work recovery\n',
        )
        text = _replace_once(
            text, path.name,
            '            feedback = resume_note(job) + probe_feedback(job.probe)\n',
            '            feedback = resume_note(job) + probe_feedback(job.probe)\n'
            '            stale = _artifact_staleness_reasons(job)\n'
            '            if stale:\n'
            '                feedback += ("\\n\\n## STALE BUILD OR RENDER ARTIFACTS\\n"\n'
            '                             + "\\n".join(f"- {item}" for item in stale)\n'
            '                             + "\\nRebuild the GLB from the current object.py recipe, then render "\n'
            '                               "at least two fresh previews of that GLB before validation.")\n',
        )
        path.write_text(text, encoding="utf-8")
    else:
        if "object.py is older than {builder.name}" not in text:
            old_recipe_check = (
                '        if recipe.is_file() and recipe.stat().st_mtime_ns > glb_mtime:\n'
                '            reasons.append("GLB is older than object.py; rebuild the current recipe")\n'
            )
            new_recipe_check = old_recipe_check + (
                '        if recipe.is_file():\n'
                '            for builder in sorted(job.glb.parent.glob("build_*.py")):\n'
                '                if builder.stat().st_mtime_ns > recipe.stat().st_mtime_ns:\n'
                '                    reasons.append(\n'
                '                        f"object.py is older than {builder.name}; regenerate object.py from it with "\n'
                '                        "make_selfcontained.py before rebuilding"\n'
                '                    )\n'
            )
            text = _replace_once(text, path.name, old_recipe_check, new_recipe_check)
        if ("fewer than two render previews are current with the GLB" not in text
                or "STALE BUILD OR RENDER ARTIFACTS" not in text
                or "and not _artifact_staleness_reasons(job)" not in text):
            raise RuntimeError("Procedural artifact freshness marker found with incomplete checks")
        path.write_text(text, encoding="utf-8")


def _install_procedural_rate_limit_backoff(package: Path) -> None:
    """Honor explicit provider reset advice before opening another procedural session."""
    path = package / "models" / "object_generation" / "generate.py"
    text = path.read_text(encoding="utf-8")
    marker = "# room-twin: procedural retry honors provider reset"
    if marker not in text:
        helper = '''# room-twin: procedural retry honors provider reset
def _provider_rate_limit_retry_delay(error: str) -> float | None:
    import re
    detail = str(error or "")
    if "429" not in detail and "rate limit" not in detail.lower():
        return None
    match = re.search(
        r"\\b(?:try again|retry)\\s+(?:in|after)\\s+(?P<count>\\d+|a|an|one)\\s*"
        r"(?P<unit>seconds?|secs?|minutes?|mins?)\\b",
        detail, re.IGNORECASE,
    )
    if not match:
        return None
    count_text = match.group("count").lower()
    count = 1.0 if count_text in {"a", "an", "one"} else float(count_text)
    multiplier = 60.0 if match.group("unit").lower().startswith("min") else 1.0
    return count * multiplier + 0.5

'''
        text = _replace_once(
            text, path.name, "async def process(job: Job, sem: asyncio.Semaphore, args) -> None:\n",
            helper + "async def process(job: Job, sem: asyncio.Semaphore, args) -> None:\n",
        )
        text = _replace_once(
            text, path.name,
            '            try:\n'
            '                await run_one(job, args, feedback)\n'
            '            except Exception as e:  # noqa: BLE001\n'
            '                job.error = f"{type(e).__name__}: {e}"\n'
            '            # deliverables exist AND geometric QC probe passes (stashes job.probe)\n',
            '            try:\n'
            '                await run_one(job, args, feedback)\n'
            '            except Exception as e:  # noqa: BLE001\n'
            '                job.error = f"{type(e).__name__}: {e}"\n'
            '            if "429" in (job.error or "") or "rate limit" in (job.error or "").lower():\n'
            '                delay = _provider_rate_limit_retry_delay(job.error)\n'
            '                if delay is None or attempt > args.retries:\n'
            '                    job.status = "failed"\n'
            '                    print(f"[fail] {job.scan}/{job.name}: {job.error}", file=sys.stderr)\n'
            '                    break\n'
            '                print(f"[wait] provider rate limit; respecting {delay:g}s reset", flush=True)\n'
            '                await asyncio.sleep(delay)\n'
            '                continue\n'
            '            # deliverables exist AND geometric QC probe passes (stashes job.probe)\n',
        )
        path.write_text(text, encoding="utf-8")
    elif ("def _provider_rate_limit_retry_delay" not in text
          or "respecting {delay:g}s reset" not in text):
        raise RuntimeError("Procedural provider retry marker found with incomplete backoff")


def _install_sim_validation_checkpoints(package: Path) -> None:
    """Reuse a passing MuJoCo result only while its GLB, recipe and validators are unchanged."""
    path = package / "models" / "object_generation" / "sim" / "pipeline.py"
    text = path.read_text(encoding="utf-8")
    marker = "# room-twin: fingerprinted physics validation checkpoint"
    if marker not in text:
        helper = '''# room-twin: fingerprinted physics validation checkpoint
_SIM_CHECKPOINT_SCHEMA = 1


def _sim_input_fingerprint(glb: Path) -> tuple[str, dict[str, str]]:
    import hashlib

    inputs = [glb]
    recipe = glb.parent / "object.py"
    if recipe.is_file():
        inputs.append(recipe)
    inputs.extend(Path(__file__).with_name(name) for name in ("checks.py", "properties.py", "urdf.py"))
    hashes = {str(path.resolve()): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in inputs if path.is_file()}
    fingerprint = hashlib.sha256(json.dumps(hashes, sort_keys=True).encode("utf-8")).hexdigest()
    return fingerprint, hashes


def _reuse_sim_checkpoint(glb: Path) -> dict | None:
    """Reuse only a passing report with intact outputs and matching recorded fingerprints."""
    import hashlib
    import os

    glb = Path(glb)
    out = glb.parent / "sim"
    report_path = out / f"{glb.stem}.sim_check.json"
    checkpoint_path = out / f"{glb.stem}.validation_checkpoint.json"
    required = [out / f"{glb.stem}.physics.json", out / f"{glb.stem}.urdf",
                out / f"{glb.stem}_drop.xml", out / f"{glb.stem}_release.xml",
                out / f"{glb.stem}_tilt.xml", report_path]
    try:
        report_bytes = report_path.read_bytes()
        report = json.loads(report_bytes)
        if report.get("pass") is not True or report.get("findings"):
            return None
        if not glb.is_file() or any(not item.is_file() for item in required):
            return None
        input_mtime = max(glb.stat().st_mtime_ns,
                          (glb.parent / "object.py").stat().st_mtime_ns
                          if (glb.parent / "object.py").is_file() else 0)
        if input_mtime > report_path.stat().st_mtime_ns:
            return None
        fingerprint, inputs = _sim_input_fingerprint(glb)
        outputs = {str(item.resolve()): hashlib.sha256(item.read_bytes()).hexdigest()
                   for item in required}
        report_hash = hashlib.sha256(report_bytes).hexdigest()
        try:
            cached = json.loads(checkpoint_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cached = None
        if cached is not None:
            if (cached.get("schema") != _SIM_CHECKPOINT_SCHEMA
                    or cached.get("fingerprint") != fingerprint
                    or cached.get("inputs") != inputs
                    or cached.get("outputs") != outputs
                    or cached.get("report_sha256") != report_hash
                    or cached.get("pass") is not True):
                return None
        else:
            # Bootstrap old successful reports only when validation postdates every input
            # and the full set of physics artifacts required by the scene exporter is present.
            record = {"schema": _SIM_CHECKPOINT_SCHEMA, "fingerprint": fingerprint,
                      "inputs": inputs, "outputs": outputs,
                      "report_sha256": report_hash, "pass": True}
            temporary = checkpoint_path.with_suffix(checkpoint_path.suffix + ".tmp")
            temporary.write_text(json.dumps(record, sort_keys=True) + "\\n", encoding="utf-8")
            os.replace(temporary, checkpoint_path)
        return {"object": glb.stem, "status": "ok", "check": "pass", "cached": True}
    except (OSError, ValueError, TypeError, KeyError):
        return None


'''
        anchor = "def compile_directory(recon_dir: Path, *, run_checks: bool = True) -> dict:\n"
        if text.count(anchor) != 1:
            raise RuntimeError("Expected one sim compile_directory anchor in pinned pipeline.py")
        text = text.replace(anchor, helper + anchor, 1)
        old = "    rows = [compile_object(glb, run_checks=run_checks) for glb in glbs]\n"
        new = ('    rows = []\n'
               '    for glb in glbs:\n'
               '        cached = _reuse_sim_checkpoint(glb) if run_checks else None\n'
               '        rows.append(cached if cached is not None else compile_object(glb, run_checks=run_checks))\n')
        text = _replace_once(text, path.name, old, new)
        path.write_text(text, encoding="utf-8")
    elif "_reuse_sim_checkpoint(glb) if run_checks else None" not in text:
        raise RuntimeError("Physics checkpoint marker found with incompatible compile loop")


def _install_mesh_wall_evidence(package: Path) -> None:
    """Teach the wall evidence parser to read RoomPlan's standalone mesh wall exports."""
    path = (package / "agent" / "tools" / "shared" / "stitch_wall_image" / "stitch_wall.py")
    if not path.is_file():
        raise RuntimeError(f"Pinned wall evidence parser is missing: {path}")
    text = path.read_text(encoding="utf-8")
    marker = "# room-twin: mesh wall USDZ fallback"
    if marker not in text:
        anchor = "    planes.sort(key=lambda p: p.name)\n"
        helper = '''    # room-twin: mesh wall USDZ fallback
    # RoomPlan also exports walls as standalone Mesh/Walls assets. Only consume
    # the WallN.usda files; adjacent DoorN and WindowN meshes describe openings.
    if not planes:
        for name in archive.namelist():
            match = re.search(r"assets/Mesh/Walls/(Wall\\d+)/(Wall\\d+)\\.usda$", name)
            if not match or match.group(1) != match.group(2):
                continue
            usda = archive.read(name).decode("utf-8")
            points_match = re.search(r"point3f\\[\\]\\s+points\\s*=\\s*\\[(.*?)\\]", usda, re.S)
            if not points_match:
                continue
            point_rows = re.findall(r"\\(([^()]*)\\)", points_match.group(1))
            points = np.asarray([_parse_numbers(row) for row in point_rows], dtype=float)
            if points.ndim != 2 or points.shape[1] != 3 or len(points) < 4:
                continue
            transform = _parse_matrix4d(usda)
            points = (np.c_[points, np.ones(len(points))] @ transform)[:, :3]
            centered = points - points.mean(axis=0)
            _, _, axes = np.linalg.svd(centered, full_matrices=False)
            vertical_idx = int(np.argmax(np.abs(axes @ np.array([0.0, 1.0, 0.0]))))
            vertical = axes[vertical_idx]
            if vertical[1] < 0:
                vertical = -vertical
            remaining = [i for i in range(3) if i != vertical_idx]
            horizontal_idx = max(remaining, key=lambda i: np.ptp(centered @ axes[i]))
            horizontal = axes[horizontal_idx]
            if horizontal[0] < 0:
                horizontal = -horizontal
            normal = np.cross(horizontal, vertical)
            normal_len = np.linalg.norm(normal)
            if normal_len < 1e-8:
                continue
            normal /= normal_len
            u = points @ horizontal
            v = points @ vertical
            n = points @ normal
            width, height = float(np.ptp(u)), float(np.ptp(v))
            # Reject malformed or non-wall meshes instead of fabricating evidence.
            if width < 0.2 or height < 0.8 or float(np.ptp(n)) > 0.35:
                continue
            center = (float((u.min() + u.max()) / 2) * horizontal
                      + float((v.min() + v.max()) / 2) * vertical
                      + float((n.min() + n.max()) / 2) * normal)
            planes.append(WallPlane(Path(name).stem, center, horizontal, vertical,
                                    normal, width, height))
'''
        helper = "".join("    " + line if line.strip() else line for line in helper.splitlines(keepends=True))
        if text.count(anchor) != 1:
            raise RuntimeError("Expected one pinned wall plane sorting anchor")
        text = text.replace(anchor, helper + anchor, 1)
        path.write_text(text, encoding="utf-8")
    elif "assets/Mesh/Walls/" not in text or "point3f" not in text:
        raise RuntimeError("Mesh wall fallback marker found with incompatible parser source")


def _install_evidence_copy_fallback(package: Path) -> None:
    """Use a staged directory copy when Windows denies unprivileged symlink creation."""
    path = package / "agent" / "evidence_pack.py"
    if not path.is_file():
        raise RuntimeError(f"Pinned evidence pack helper is missing: {path}")
    text = path.read_text(encoding="utf-8")
    marker = "# room-twin: Windows symlink permission fallback"
    if marker not in text:
        old = "    os.symlink(os.path.realpath(target), link)\n"
        new = '''    # room-twin: Windows symlink permission fallback
    try:
        os.symlink(os.path.realpath(target), link)
    except OSError as exc:
        if os.name != "nt" or getattr(exc, "winerror", None) != 1314 or not Path(target).is_dir():
            raise
        import tempfile
        staging = Path(tempfile.mkdtemp(prefix=f".{link.name}.", suffix=".copying", dir=link.parent))
        try:
            shutil.copytree(Path(target).resolve(), staging, dirs_exist_ok=True)
            staging.replace(link)
        finally:
            shutil.rmtree(staging, ignore_errors=True)
'''
        text = _replace_once(text, path.name, old, new)
    if "_same_capture_checkpoint" not in text:
        anchor = "def _link(link: Path, target: Path) -> None:\n"
        helper = '''def _same_capture_checkpoint(left: Path, right: Path) -> bool:
    """Check a copied raw scan against its source before reusing a locked directory."""
    import hashlib

    left, right = Path(left), Path(right)
    try:
        source_files = sorted(p for p in right.iterdir() if p.is_file()
                              and (p.name.startswith(("frame_", "depth_", "conf_"))
                                   or p.name in {"room.usdz", "pointcloud.pcd"}))
        if not any(p.name.startswith("frame_") and p.suffix == ".json" for p in source_files):
            return False
        for source in source_files:
            cached = left / source.name
            if not cached.is_file() or cached.stat().st_size != source.stat().st_size:
                return False
            if hashlib.sha256(cached.read_bytes()).digest() != hashlib.sha256(source.read_bytes()).digest():
                return False
        return True
    except OSError:
        return False


'''
        if text.count(anchor) != 1:
            raise RuntimeError("Expected one pinned evidence link helper")
        text = text.replace(anchor, helper + anchor, 1)
        old_remove = "            shutil.rmtree(link)\n"
        new_remove = '''            try:
                shutil.rmtree(link)
            except PermissionError:
                if _same_capture_checkpoint(link, target):
                    return
                raise
'''
        text = _replace_once(text, path.name, old_remove, new_remove)
    mismatch = '''                if _same_capture_checkpoint(link, target):
                    return
                raise
'''
    diagnostic = '''                if _same_capture_checkpoint(link, target):
                    return
                # room-twin: evidence checkpoint mismatch diagnostics
                raise PermissionError(f"cannot refresh locked evidence capture {link}; source={target}")
'''
    if "# room-twin: evidence checkpoint mismatch diagnostics" not in text:
        text = _replace_once(text, path.name, mismatch, diagnostic)
    reuse_anchor = "        else:\n            try:\n                shutil.rmtree(link)\n"
    reuse_block = "        else:\n            if _same_capture_checkpoint(link, target):\n                return\n            try:\n                shutil.rmtree(link)\n"
    if reuse_block not in text:
        text = _replace_once(text, path.name, reuse_anchor, reuse_block)
    pack_anchor = '    if pack.is_dir() and not force and (pack / "README.md").is_file() and has_capture(pack / "scan"):\n'
    pack_checkpoint = '''    # room-twin: validated evidence pack checkpoint
    # README is written only after scan/stitch links and helpers have been created.
    # Reuse the complete pack without enumerating its copied capture directory (Windows may
    # deny that operation to a restricted subprocess even though it can consume the pack).
    if pack.is_dir() and not force and (pack / "README.md").is_file() and (pack / "scan").is_dir():
'''
    if "# room-twin: validated evidence pack checkpoint" not in text:
        text = _replace_once(text, path.name, pack_anchor, pack_checkpoint)
    if (marker not in text or "getattr(exc, \"winerror\", None) != 1314" not in text
            or "shutil.copytree" not in text or "_same_capture_checkpoint" not in text):
        raise RuntimeError("Windows evidence fallback marker found with incompatible helper")
    path.write_text(text, encoding="utf-8")


def _install_texture_metadata_cache(package: Path) -> None:
    """Persist Poly Haven's small asset-file listing beside its existing texture cache."""
    path = package / "room_ops" / "compile" / "fetch_textures.py"
    if not path.is_file():
        raise RuntimeError(f"Pinned texture materializer is missing: {path}")
    text = path.read_text(encoding="utf-8")
    marker = "# room-twin: persistent Poly Haven metadata cache"
    if marker not in text:
        old = (
            "def _api_files(asset_id: str) -> dict:\n"
            "    if asset_id not in _FILES_CACHE:\n"
            "        r = requests.get(API.format(id=asset_id), timeout=30)\n"
            "        r.raise_for_status()\n"
            "        _FILES_CACHE[asset_id] = r.json()\n"
            "    return _FILES_CACHE[asset_id]\n"
        )
        new = '''# room-twin: persistent Poly Haven metadata cache
def _api_files(asset_id: str) -> dict:
    if asset_id not in _FILES_CACHE:
        import json
        import os

        CACHE.mkdir(parents=True, exist_ok=True)
        key = hashlib.sha256(asset_id.encode("utf-8")).hexdigest()
        metadata = CACHE / f"api_{key}.json"
        try:
            cached = json.loads(metadata.read_text(encoding="utf-8"))
            if isinstance(cached, dict) and cached:
                _FILES_CACHE[asset_id] = cached
        except (OSError, ValueError):
            pass
        if asset_id not in _FILES_CACHE:
            r = requests.get(API.format(id=asset_id), timeout=30)
            r.raise_for_status()
            payload = r.json()
            if not isinstance(payload, dict) or not payload:
                raise ValueError(f"Poly Haven returned invalid file metadata for {asset_id}")
            temporary = metadata.with_suffix(".json.tmp")
            temporary.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
            os.replace(temporary, metadata)
            _FILES_CACHE[asset_id] = payload
    return _FILES_CACHE[asset_id]
'''
        text = _replace_once(text, path.name, old, new)
        path.write_text(text, encoding="utf-8")
    elif "api_{key}.json" not in text or "os.replace(temporary, metadata)" not in text:
        raise RuntimeError("Poly Haven metadata cache marker found with incompatible implementation")


def _install_procedural_preview_framing(package: Path) -> None:
    """Keep the upstream Cycles preview camera far enough back to show the full object."""
    path = (package / "models" / "object_generation" / "articulated-glb-agent" / ".claude"
            / "skills" / "image-to-articulated-glb" / "scripts" / "render_glb_preview.py")
    if not path.is_file():
        raise RuntimeError(f"Pinned upstream preview renderer is missing: {path}")
    text = path.read_text(encoding="utf-8")
    marker = "# room-twin: camera framing fits object height"
    if marker not in text:
        text = _replace_once(
            text, path.name,
            "    cam.location = center + direction * radius * 2.6",
            "    # Leave vertical FOV margin for tall, narrow assets such as refrigerators.\n"
            "    cam.location = center + direction * radius * 4.2  " + marker,
        )
        path.write_text(text, encoding="utf-8")
    elif "radius * 4.2" not in text:
        raise RuntimeError("Preview framing marker found with incompatible camera placement")


def _install_cli_provider_choices(package: Path) -> None:
    """Allow the configured Deep Agents provider at every reachable authoring CLI boundary."""
    files = (
        package / "cli.py",
        package / "models" / "object_generation" / "generate.py",
        package / "pipeline" / "realism_authoring" / "author" / "entrypoint.py",
        package / "pipeline" / "realism_authoring" / "author" / "quality.py",
        package / "pipeline" / "realism_authoring" / "author" / "materials.py",
    )
    old = 'choices=["claude", "codex"]'
    new = 'choices=["claude", "codex", "deepagents"]'
    for path in files:
        if not path.is_file():
            raise RuntimeError(f"Pinned upstream provider CLI is missing: {path}")
        text = path.read_text(encoding="utf-8")
        if new not in text:
            count = text.count(old)
            if count != 1:
                raise RuntimeError(f"Expected one provider choice in {path.name}, found {count}")
            path.write_text(text.replace(old, new), encoding="utf-8")


def _install_material_render_recovery(package: Path) -> None:
    """Keep the materials agent from repeating camera-selector failures.

    Some fixture handles are not visible in any of the 59 capture cameras. The capability
    renderer returns a deterministic "not visible" error for those targets; retrying the same
    selector cannot change the result and the harness correctly stops repeated failed calls.
    The pass should use a room/wall view and existing object reference instead.
    """
    path = package / "pipeline" / "realism_authoring" / "author" / "materials.py"
    if not path.is_file():
        raise RuntimeError(f"Pinned upstream materials pass is missing: {path}")
    text = path.read_text(encoding="utf-8")
    marker = "ROOM TWIN RECOVERY: selector-safe material review v1"
    guidance = (
        f"{marker}\n"
        "If `render(target)` returns a not-visible / view-selection error, do not repeat that "
        "`render(target)` call with the same target. Use an existing room or wall view and the object's reference image "
        "instead; keep working on the other palette keys. If no capture camera frames that "
        "object, report that its material could not be visually confirmed. Do not alter geometry "
        "just to make the selector succeed, and do not claim a render was inspected when it was not."
    )
    if marker not in text:
        anchor = "Finish with a table: key | textured with what | or left flat + the physical reason."
        if text.count(anchor) != 1:
            raise RuntimeError(
                f"Expected one materials summary anchor in {path.name}, found {text.count(anchor)}"
            )
        text = text.replace(anchor, guidance + "\n\n" + anchor, 1)
        path.write_text(text, encoding="utf-8")
    elif "do not repeat that `render(target)` call" not in text:
        raise RuntimeError(f"Materials recovery marker found without its guidance in {path.name}")


def _install_cpu_backend(package: Path) -> None:
    """Apply the explicit CPU backend to the pinned upstream DINO subprocess."""
    settings = package / "settings.py"
    registry = package / "models" / "registry.py"
    device = package / "models" / "device.py"
    service = package / "models" / "grounding_dino" / "service.py"
    worker = package / "models" / "grounding_dino" / "worker.py"
    paths = (settings, registry, device, service, worker)
    for path in paths:
        if not path.is_file():
            raise RuntimeError(f"Pinned upstream DINO source is missing: {path}")
    _update_portable_config(package)

    texts = {path: path.read_text(encoding="utf-8") for path in paths}
    already_cpu = (
        'Literal["auto", "cpu", "local", "modal"]' in texts[settings]
        and "force_cpu=True" in texts[registry]
        and "embed_model_id" in texts[service]
    )
    needs_usage_upgrade = (
        "dino_usage_log" not in texts[settings]
        or "time.monotonic() - started" not in texts[service]
        or "self._seen_operations.clear()" not in texts[service]
        or "if not self.force_cpu" in texts[service]
    )
    if already_cpu and needs_usage_upgrade:
        _upgrade_cpu_usage(package, texts)
        _update_portable_config(package)
        _install_dino_pipeline(package)
        return
    installed = (
        'Literal["auto", "cpu", "local", "modal"]' in texts[settings]
        and "dino_cpu_threads" in texts[settings]
        and "LR_DINO_CPU_ENV_FILE" in texts[settings]
        and "force_cpu=True" in texts[registry]
        and "LR_DINO_FORCE_CPU" in texts[device]
        and "embed_model_id" in texts[service]
        and "LR_DINO_USAGE_LOG" in texts[service]
        and "dino_usage_log" in texts[settings]
        and "time.monotonic() - started" in texts[service]
        and "self._seen_operations.clear()" in texts[service]
        and "if not self.force_cpu" not in texts[service]
        and "torch.set_num_threads" in texts[worker]
    )
    if installed:
        _install_dino_pipeline(package)
        return

    st = texts[settings]
    relative_env = _experiment_path(package.parent.parent.resolve())
    st = _replace_once(st, settings.name,
        '_env_file=(root / "models.env", root / ".env"),',
        '_env_file=(root / "models.env", root / ' + repr(relative_env) + ' / ".env", root / ".env"),  # LR_DINO_CPU_ENV_FILE')
    st = _replace_once(st, settings.name,
        'dino_backend: Literal["auto", "local", "modal"] = Field(',
        'dino_backend: Literal["auto", "cpu", "local", "modal"] = Field(')
    st = _replace_once(st, settings.name,
        '    dino_embed_model: str = Field(\n        default="facebook/dinov2-small", validation_alias="LR_DINO_EMBED_MODEL"\n    )',
        '    dino_embed_model: str = Field(\n        default="facebook/dinov2-small", validation_alias="LR_DINO_EMBED_MODEL"\n    )\n'
        '    dino_cpu_threads: int | None = Field(default=None, gt=0, validation_alias="LR_DINO_CPU_THREADS")')
    st = _replace_once(st, settings.name,
        '    dino_cpu_threads: int | None = Field(default=None, gt=0, validation_alias="LR_DINO_CPU_THREADS")',
        '    dino_cpu_threads: int | None = Field(default=None, gt=0, validation_alias="LR_DINO_CPU_THREADS")\n'
        '    dino_usage_log: Path | None = Field(default=None, validation_alias="LR_DINO_USAGE_LOG")')
    st = _replace_once(st, settings.name,
        '            "LR_DINO_EMBED_MODEL": self.dino_embed_model,',
        '            "LR_DINO_EMBED_MODEL": self.dino_embed_model,\n'
        '            "LR_DINO_CPU_THREADS": self.dino_cpu_threads,')
    st = _replace_once(st, settings.name,
        '            "LR_DINO_CPU_THREADS": self.dino_cpu_threads,',
        '            "LR_DINO_CPU_THREADS": self.dino_cpu_threads,\n'
        '            "LR_DINO_USAGE_LOG": self.dino_usage_log,')

    reg = texts[registry]
    reg = _replace_once(reg, registry.name,
        '    if settings.dino_backend == "local":',
        '    if settings.dino_backend in {"cpu", "local"}:')
    reg = _replace_once(reg, registry.name,
        '        if not settings.dino_python:\n            raise RuntimeError("Local DINO requires LR_DINO_PYTHON pointing to a CUDA-enabled "\n'
        '                               "torch/transformers environment.")\n'
        '        return DinoSubprocessService(python=str(settings.dino_python),\n'
        '                                     model_id=settings.dino_model, require_cuda=True)',
        '        if not settings.dino_python:\n'
        '            raise RuntimeError("Local DINO requires LR_DINO_PYTHON pointing to a valid isolated Python environment.")\n'
        '        if settings.dino_backend == "cpu":\n'
        '            return DinoSubprocessService(python=str(settings.dino_python),\n'
        '                model_id=settings.dino_model, embed_model_id=settings.dino_embed_model,\n'
        '                force_cpu=True, cpu_threads=settings.dino_cpu_threads)\n'
        '        return DinoSubprocessService(python=str(settings.dino_python),\n'
        '                                     model_id=settings.dino_model, require_cuda=True)')

    dev = texts[device]
    dev = _replace_once(dev, device.name,
        '    if torch.cuda.is_available():',
        '    if os.environ.get("LR_DINO_FORCE_CPU") == "1":\n        return "cpu"\n\n    if torch.cuda.is_available():')

    svc = texts[service]
    svc = _replace_once(svc, service.name,
        'from dataclasses import dataclass\n',
        'from dataclasses import dataclass\nfrom datetime import datetime, timezone\nfrom pathlib import Path\nimport time\n')
    svc = _replace_once(svc, service.name,
        '        require_cuda: bool = False,',
        '        require_cuda: bool = False,\n        embed_model_id: str | None = None,\n'
        '        force_cpu: bool = False,\n        cpu_threads: int | None = None,')
    svc = _replace_once(svc, service.name,
        '        self.model_id = model_id or os.environ.get("LR_DINO_MODEL")',
        '        self.model_id = model_id or os.environ.get("LR_DINO_MODEL")\n'
        '        self.embed_model_id = embed_model_id or os.environ.get("LR_DINO_EMBED_MODEL")\n'
        '        self.force_cpu = force_cpu\n        self.cpu_threads = cpu_threads\n'
        '        self._seen_operations: set[str] = set()')
    svc = _replace_once(svc, service.name,
        '        environ["PYTHONPATH"] = os.pathsep.join(filter(None, (',
        '        if self.force_cpu:\n            environ["LR_DINO_FORCE_CPU"] = "1"\n'
        '            environ["CUDA_VISIBLE_DEVICES"] = ""\n'
        '        if self.cpu_threads is not None:\n            environ["LR_DINO_CPU_THREADS"] = str(self.cpu_threads)\n'
        '        environ["PYTHONPATH"] = os.pathsep.join(filter(None, (')
    svc = _replace_once(svc, service.name,
        '        self._proc = subprocess.Popen(',
        '        if self.force_cpu:\n            self._seen_operations.clear()\n'
        '        self._proc = subprocess.Popen(')
    svc = _replace_once(svc, service.name,
        '            if self.require_cuda and not hello.get("cuda"):',
        '            if self.force_cpu and hello.get("device") != "cpu":\n'
        '                raise RuntimeError(f"Explicit CPU DINO worker reported non-CPU device: {hello.get(\'device\')}")\n'
        '            if self.require_cuda and not hello.get("cuda"):')
    svc = _replace_once(svc, service.name,
        '{"op": "embed", "image_paths": paths, "upright": upright, "model_id": None}',
        '{"op": "embed", "image_paths": paths, "upright": upright, "model_id": self.embed_model_id}')
    svc = _replace_once(svc, service.name,
        '    # -- DetectionService -------------------------------------------------------',
        '    def _record_usage(self, operation: str, model_id: str | None, count: int, started_at, started: float, success: bool) -> None:\n'
        '        path = os.environ.get("LR_DINO_USAGE_LOG")\n'
        '        if not path:\n            return\n'
        '        ended_at = datetime.now(timezone.utc)\n        elapsed = time.monotonic() - started\n'
        '        record = {"schema_version": 1, "backend": "cpu" if self.force_cpu else "local",\n'
        '            "provider": "cpu" if self.force_cpu else "local",\n'
        '            "execution_device": self._info.get("device", "cpu" if self.force_cpu else None),\n'
        '            "operation": operation, "model_id": model_id, "input_images": count,\n'
        '            "started_at": started_at.isoformat(),\n'
        '            "ended_at": ended_at.isoformat(),\n'
        '            "elapsed_request_seconds": elapsed, "cold": operation not in self._seen_operations,\n'
        '            "success": success, "cpu_threads": self.cpu_threads, "external_charge_usd": 0.0,\n'
        '            "scan_id": os.environ.get("LITEREALITY_SCAN"), "run_id": os.environ.get("LR_RUN_ID"),\n'
        '            "stage_id": os.environ.get("LR_STAGE_ID"), "attempt_id": os.environ.get("LR_ATTEMPT_ID")}\n'
        '        target = Path(path).expanduser()\n        target.parent.mkdir(parents=True, exist_ok=True)\n'
        '        with target.open("a", encoding="utf-8") as stream:\n            stream.write(json.dumps(record) + "\\n")\n'
        '        if success:\n            self._seen_operations.add(operation)\n\n'
        '    # -- DetectionService -------------------------------------------------------')
    svc = _replace_once(svc, service.name,
        '        self._ensure()\n        path, is_tmp = self._as_path(image)',
        '        started_at = datetime.now(timezone.utc)\n        started = time.monotonic()\n'
        '        try:\n            self._ensure()\n        except Exception:\n'
        '            self._record_usage("detection", self.model_id, 1, started_at, started, False)\n'
        '            raise\n        path, is_tmp = self._as_path(image)')
    svc = _replace_once(svc, service.name,
        '        if not resp.get("ok"):\n            raise RuntimeError(f"DINO detect failed: {resp.get(\'error\')}")',
        '        if not resp.get("ok"):\n            self._record_usage("detection", self.model_id, 1, started_at, started, False)\n'
        '            raise RuntimeError(f"DINO detect failed: {resp.get(\'error\')}")\n'
        '        self._record_usage("detection", self.model_id, 1, started_at, started, True)')
    rpc_detect_anchor = '            )\n        finally:\n            if is_tmp:'
    if rpc_detect_anchor in svc:
        svc = _replace_once(svc, service.name,
            rpc_detect_anchor,
            '            )\n        except Exception:\n'
            '            self._record_usage("detection", self.model_id, 1, started_at, started, False)\n'
            '            raise\n        finally:\n            if is_tmp:')
    svc = _replace_once(svc, service.name,
        '        self._ensure()\n        paths: list[str] = []',
        '        started_at = datetime.now(timezone.utc)\n        started = time.monotonic()\n'
        '        try:\n            self._ensure()\n        except Exception:\n'
        '            self._record_usage("embedding", self.embed_model_id, len(images), started_at, started, False)\n'
        '            raise\n        paths: list[str] = []')
    svc = _replace_once(svc, service.name,
        '        if not resp.get("ok"):\n            raise RuntimeError(f"DINO embed failed: {resp.get(\'error\')}")',
        '        if not resp.get("ok"):\n            self._record_usage("embedding", self.embed_model_id, len(images), started_at, started, False)\n'
        '            raise RuntimeError(f"DINO embed failed: {resp.get(\'error\')}")\n'
        '        self._record_usage("embedding", self.embed_model_id, len(images), started_at, started, True)')
    rpc_embed_anchor = '            )\n        finally:\n            for p in temps:'
    if rpc_embed_anchor in svc:
        svc = _replace_once(svc, service.name,
            rpc_embed_anchor,
            '            )\n        except Exception:\n'
            '            self._record_usage("embedding", self.embed_model_id, len(images), started_at, started, False)\n'
            '            raise\n        finally:\n            for p in temps:')
    svc = _replace_once(svc, service.name,
        '        # Model-loading progress can fill an unread stderr PIPE and deadlock the worker.\n'
        '        self._stderr = tempfile.TemporaryFile(mode="w+t", encoding="utf-8")\n',
        '        if self.force_cpu:\n'
        '            if not Path(self.python).expanduser().is_absolute():\n'
        '                raise RuntimeError(f"LR_DINO_PYTHON must be an absolute interpreter path: {self.python}")\n'
        '            if not Path(self.python).is_file():\n'
        '                raise RuntimeError(f"LR_DINO_PYTHON does not exist or is not a file: {self.python}; install the isolated DINO environment first")\n'
        '            try:\n                check = subprocess.run([self.python, "-c", "pass"], capture_output=True, text=True, timeout=10)\n'
        '            except (OSError, subprocess.TimeoutExpired) as exc:\n'
        '                raise RuntimeError(f"Cannot run LR_DINO_PYTHON {self.python}; verify the configured path points to a working Python interpreter: {exc}") from exc\n'
        '            if check.returncode != 0:\n'
        '                raise RuntimeError(f"LR_DINO_PYTHON is not a working interpreter ({self.python}): {check.stderr[-500:]}")\n'
        '        # Model-loading progress can fill an unread stderr PIPE and deadlock the worker.\n'
        '        self._stderr = tempfile.TemporaryFile(mode="w+t", encoding="utf-8")\n')

    wk = texts[worker]
    wk = _replace_once(wk, worker.name,
        'def _handle(req: dict) -> dict:\n',
        'def _configure_torch() -> None:\n'
        '    import os\n'
        '    value = os.environ.get("LR_DINO_CPU_THREADS")\n'
        '    if value is not None:\n'
        '        try:\n            threads = int(value)\n'
        '        except ValueError as exc:\n            raise ValueError("LR_DINO_CPU_THREADS must be a positive integer") from exc\n'
        '        if threads <= 0:\n            raise ValueError("LR_DINO_CPU_THREADS must be a positive integer")\n'
        '        import torch\n        torch.set_num_threads(threads)\n\n\n'
        'def _handle(req: dict) -> dict:\n'
        '    _configure_torch()\n')
    wk = _replace_once(wk, worker.name,
        '        return {"ok": True, "model": inference.default_model_id(), "cuda": cuda, "gpu": gpu}',
        '        from litereality_agent.models.device import pick_device\n'
        '        return {"ok": True, "model": inference.default_model_id(), "embed_model": __import__("litereality_agent.models.dinov2.inference", fromlist=["default_model_id"]).default_model_id(), "cuda": cuda, "gpu": gpu, "device": pick_device(), "threads": __import__("torch").get_num_threads() if "torch" in sys.modules else None}')

    for path, content in ((settings, st), (registry, reg), (device, dev), (service, svc), (worker, wk)):
        path.write_text(content, encoding="utf-8")
    _install_dino_pipeline(package)


def _upgrade_cpu_usage(package: Path, texts: dict[Path, str]) -> None:
    """Migrate the reviewed CPU installer output to typed, complete usage records."""
    settings = package / "settings.py"
    service = package / "models" / "grounding_dino" / "service.py"
    st = texts[settings]
    if "dino_usage_log" not in st:
        st = _replace_once(
            st, settings.name,
            '    dino_cpu_threads: int | None = Field(default=None, gt=0, validation_alias="LR_DINO_CPU_THREADS")',
            '    dino_cpu_threads: int | None = Field(default=None, gt=0, validation_alias="LR_DINO_CPU_THREADS")\n'
            '    dino_usage_log: Path | None = Field(default=None, validation_alias="LR_DINO_USAGE_LOG")',
        )
    if '"LR_DINO_USAGE_LOG": self.dino_usage_log' not in st:
        st = _replace_once(
            st, settings.name,
            '            "LR_DINO_CPU_THREADS": self.dino_cpu_threads,',
            '            "LR_DINO_CPU_THREADS": self.dino_cpu_threads,\n'
            '            "LR_DINO_USAGE_LOG": self.dino_usage_log,',
        )
    svc = texts[service]
    start = svc.index("    def _record_usage(")
    end = svc.index("\n    # -- DetectionService", start)
    method = '''    def _record_usage(self, operation: str, model_id: str | None, count: int, started_at, started: float, success: bool) -> None:
        path = os.environ.get("LR_DINO_USAGE_LOG")
        if not path:
            return
        ended_at = datetime.now(timezone.utc)
        elapsed = time.monotonic() - started
        record = {
            "schema_version": 1,
            "backend": "cpu" if self.force_cpu else "local",
            "provider": "cpu" if self.force_cpu else "local",
            "execution_device": self._info.get("device", "cpu" if self.force_cpu else None),
            "operation": operation,
            "model_id": model_id,
            "input_images": count,
            "started_at": started_at.isoformat(),
            "ended_at": ended_at.isoformat(),
            "elapsed_request_seconds": elapsed,
            "cold": operation not in self._seen_operations,
            "success": success,
            "cpu_threads": self.cpu_threads,
            "external_charge_usd": 0.0,
            "scan_id": os.environ.get("LITEREALITY_SCAN"),
            "run_id": os.environ.get("LR_RUN_ID"),
            "stage_id": os.environ.get("LR_STAGE_ID"),
            "attempt_id": os.environ.get("LR_ATTEMPT_ID"),
        }
        target = Path(path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(record) + "\\n")
        if success:
            self._seen_operations.add(operation)
'''
    svc = svc[:start] + method + svc[end:]
    svc = re.sub(
        r'\s*self\._ensure\(\)\n\s*started = time\.time\(\)\n\s*path, is_tmp = self\._as_path\(image\)',
        '\n        started_at = datetime.now(timezone.utc)\n        started = time.monotonic()\n'
        '        try:\n            self._ensure()\n        except Exception:\n'
        '            self._record_usage("detection", self.model_id, 1, started_at, started, False)\n'
        '            raise\n        path, is_tmp = self._as_path(image)',
        svc,
        count=1,
    )
    svc = re.sub(
        r'\s*self\._ensure\(\)\n\s*started = time\.time\(\)\n\s*paths: list\[str\] = \[\]',
        '\n        started_at = datetime.now(timezone.utc)\n        started = time.monotonic()\n'
        '        try:\n            self._ensure()\n        except Exception:\n'
        '            self._record_usage("embedding", self.embed_model_id, len(images), started_at, started, False)\n'
        '            raise\n        paths: list[str] = []',
        svc,
        count=1,
    )
    svc = svc.replace('self._record_usage("detection", self.model_id, 1, started, ',
                      'self._record_usage("detection", self.model_id, 1, started_at, started, ')
    svc = svc.replace('self._record_usage("embedding", self.embed_model_id, len(images), started, ',
                      'self._record_usage("embedding", self.embed_model_id, len(images), started_at, started, ')
    detect_anchor = '            )\n        finally:\n            if is_tmp:'
    if detect_anchor in svc and 'self._record_usage("detection", self.model_id, 1, started_at, started, False)\n            raise\n        finally:' not in svc:
        svc = svc.replace(
            detect_anchor,
            '            )\n        except Exception:\n'
            '            self._record_usage("detection", self.model_id, 1, started_at, started, False)\n'
            '            raise\n        finally:\n            if is_tmp:',
            1,
        )
    embed_anchor = '            )\n        finally:\n            for p in temps:'
    if embed_anchor in svc and 'self._record_usage("embedding", self.embed_model_id, len(images), started_at, started, False)\n            raise\n        finally:' not in svc:
        svc = svc.replace(
            embed_anchor,
            '            )\n        except Exception:\n'
            '            self._record_usage("embedding", self.embed_model_id, len(images), started_at, started, False)\n'
            '            raise\n        finally:\n            for p in temps:',
            1,
        )
    if "self._seen_operations.clear()" not in svc:
        svc = svc.replace(
            '        self._proc = subprocess.Popen(',
            '        if self.force_cpu:\n            self._seen_operations.clear()\n'
            '        self._proc = subprocess.Popen(',
            1,
        )
    settings.write_text(st, encoding="utf-8")
    service.write_text(svc, encoding="utf-8")


def _update_portable_config(package: Path) -> None:
    """Refresh installer-relative experiment paths after a worktree move or reinstall."""
    checkout = package.parent.parent.resolve()
    relative_env = _experiment_path(checkout)
    settings = package / "settings.py"
    settings_text = settings.read_text(encoding="utf-8")
    settings_text = re.sub(
        r'^([ \t]*)_env_file=.*# LR_DINO_CPU_ENV_FILE$',
        lambda match: match.group(1) + '_env_file=(root / "models.env", root / '
        + repr(relative_env) + ' / ".env", root / ".env"),  # LR_DINO_CPU_ENV_FILE',
        settings_text,
        flags=re.MULTILINE,
    )
    settings.write_text(settings_text, encoding="utf-8")
    for adapter_name in ("remote_service.py", "modal_service.py"):
        adapter = package / "models" / "trellis" / adapter_name
        if not adapter.is_file():
            continue
        adapter_text = adapter.read_text(encoding="utf-8")
        adapter_text = re.sub(
            r'^EXPERIMENT_DIR = .*$',
            f"EXPERIMENT_DIR = Path(__file__).resolve().parents[4] / {_experiment_path(checkout)!r}",
            adapter_text,
            flags=re.MULTILINE,
        )
        adapter.write_text(adapter_text, encoding="utf-8")


def _install_dino_pipeline(package: Path) -> None:
    """Make CPU DINO failures and checkpoint-sensitive caches safe on fresh and old installs."""
    pipeline = package / "pipeline"
    chair = pipeline / "scene_init" / "ingest" / "references" / "chair_clusters.py"
    reference_fingerprint = pipeline / "scene_init" / "ingest" / "references" / "fingerprint.py"
    scene_flow = pipeline / "scene_init" / "flow.py"
    opening = pipeline / "scene_init" / "ingest" / "references" / "opening_references.py"
    bbox = pipeline / "scene_init" / "ingest" / "detect" / "bbox_polish.py"
    runner = pipeline / "runner.py"
    ingest = pipeline / "scene_init" / "ingest" / "__init__.py"
    for path in (chair, opening, bbox, runner, ingest, reference_fingerprint, scene_flow):
        if not path.is_file():
            raise RuntimeError(f"Pinned upstream DINO pipeline source is missing: {path}")

    text = chair.read_text(encoding="utf-8")
    if "Explicit CPU DINOv2 embedding service is unavailable" not in text:
        old_block = ('    if not detector.embed_available():\n        return None\n'
            '    flat: list[Path] = []\n    spans: list[tuple[int, int]] = []\n'
            '    for paths in image_lists:\n        chosen = list(paths[:EMBED_VIEWS])\n'
            '        spans.append((len(flat), len(flat) + len(chosen)))\n        flat.extend(chosen)\n'
            '    if not flat:\n        return None')
        new_block = ('    flat: list[Path] = []\n    spans: list[tuple[int, int]] = []\n'
            '    for paths in image_lists:\n        chosen = list(paths[:EMBED_VIEWS])\n'
            '        spans.append((len(flat), len(flat) + len(chosen)))\n        flat.extend(chosen)\n'
            '    if not flat:\n        return None\n'
            '    if not detector.embed_available():\n'
            '        if os.environ.get("LR_DINO_BACKEND", "").strip().lower() == "cpu":\n'
            '            raise RuntimeError("Explicit CPU DINOv2 embedding service is unavailable")\n'
            '        return None')
        if old_block in text:
            text = _replace_once(text, chair.name, old_block, new_block)
        else:  # small synthetic fixtures still cover the core installer patch independently
            text = _replace_once(
                text, chair.name,
                '    if not detector.embed_available():\n        return None',
                '    if not detector.embed_available():\n'
                '        if os.environ.get("LR_DINO_BACKEND", "").strip().lower() == "cpu":\n'
                '            raise RuntimeError("Explicit CPU DINOv2 embedding service is unavailable")\n'
                '        return None',
            )
    guard = (
        '    if not detector.embed_available():\n'
        '        if os.environ.get("LR_DINO_BACKEND", "").strip().lower() == "cpu":\n'
        '            raise RuntimeError("Explicit CPU DINOv2 embedding service is unavailable")\n'
        '        return None\n'
    )
    empty_workload = '    if not flat:\n        return None'
    if empty_workload in text and guard in text and text.index(guard) < text.index(empty_workload):
        text = text.replace(guard, "", 1)
        text = _replace_once(text, chair.name, empty_workload, empty_workload + "\n" + guard.rstrip())
    if "Explicit CPU DINOv2 embedding failed" not in text:
        text = _replace_once(
            text, chair.name,
            '    except Exception as exc:  # noqa: BLE001 — fall back to CV features rather than crash init\n'
            '        print(f"  [chair-cluster] DINOv2 embed failed ({exc}); falling back to CV features", flush=True)\n'
            '        return None',
            '    except Exception as exc:  # noqa: BLE001\n'
            '        if os.environ.get("LR_DINO_BACKEND", "").strip().lower() == "cpu":\n'
            '            raise RuntimeError("Explicit CPU DINOv2 embedding failed") from exc\n'
            '        print(f"  [chair-cluster] DINOv2 embed failed ({exc}); falling back to CV features", flush=True)\n'
            '        return None',
        )
    chair.write_text(text, encoding="utf-8", newline="\n")

    text = opening.read_text(encoding="utf-8")
    if "Explicit CPU GroundingDINO opening refinement failed" not in text:
        text = _replace_once(
            text, opening.name,
            '    except Exception:\n        return False\n    best_iou, best_box = 0.0, None',
            '    except Exception as exc:\n'
            '        import os\n'
            '        if os.environ.get("LR_DINO_BACKEND", "").strip().lower() == "cpu":\n'
            '            raise RuntimeError("Explicit CPU GroundingDINO opening refinement failed") from exc\n'
            '        return False\n'
            '    best_iou, best_box = 0.0, None',
        )
    opening.write_text(text, encoding="utf-8", newline="\n")

    text = bbox.read_text(encoding="utf-8")
    if "dino_identity_key" not in text:
        text = _replace_once(
            text, bbox.name,
            '    key = hashlib.sha256(stamp.read_bytes()).hexdigest() if stamp.is_file() else None',
            '    key = hashlib.sha256(stamp.read_bytes()).hexdigest() if stamp.is_file() else None\n'
            '    import os\n'
            '    from litereality_agent.settings import load_settings\n'
            '    settings = load_settings()\n'
            '    identity = {"backend": settings.dino_backend, "detector_model": settings.dino_model,\n'
            '        "embedding_model": settings.dino_embed_model}\n'
            '    identity_key = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()',
        )
        text = _replace_once(
            text, bbox.name,
            '            if key is None or previous.get(\'crop_fingerprint\') != key:',
            '            if (key is None or previous.get(\'crop_fingerprint\') != key\n'
            '                    or previous.get("dino_identity") != identity\n'
            '                    or previous.get("dino_identity_key") != identity_key):',
        )
        text = _replace_once(
            text, bbox.name,
            '        "crop_fingerprint": key,',
            '        "crop_fingerprint": key,\n'
            '        "dino_identity": identity,\n'
            '        "dino_identity_key": identity_key,',
        )
    if '"Explicit CPU GroundingDINO service is unavailable"' not in text:
        text = _replace_once(
            text, bbox.name,
            '    if not detector.available():\n        print(\n',
            '    if not detector.available():\n'
            '        if os.environ.get("LR_DINO_BACKEND", "").strip().lower() == "cpu":\n'
            '            raise RuntimeError("Explicit CPU GroundingDINO service is unavailable")\n'
            '        print(\n',
        )
    bbox.write_text(text, encoding="utf-8")

    text = runner.read_text(encoding="utf-8")
    if 'cache_options["dino_backend"]' not in text:
        text = _replace_once(
            text, runner.name,
            '            cache_options = {key: value for key, value in stage_options.items() if key != "force"}',
            '            cache_options = {key: value for key, value in stage_options.items() if key != "force"}\n'
            '            if stage.name == "ingest":\n'
            '                settings = context.settings\n'
            '                cache_options["dino_backend"] = settings.dino_backend\n'
            '                cache_options["dino_model"] = settings.dino_model\n'
            '                cache_options["dino_embed_model"] = settings.dino_embed_model',
        )
    runner.write_text(text, encoding="utf-8")

    # A model identity change must restore the immutable crop evidence before bbox polish
    # runs again. Runner cache invalidation already reruns ingest and drops downstream stages;
    # promote that rerun to the existing force path so upstream recreates crops and references.
    text = runner.read_text(encoding="utf-8")
    if "dino_identity_changed" not in text:
        text = _replace_once(
            text, runner.name,
            '            same_options = old is not None and old.get("input_options", {}) == cache_options',
            '            same_options = old is not None and old.get("input_options", {}) == cache_options\n'
            '            dino_identity_changed = (stage.name == "ingest" and old is not None and any(\n'
            '                old.get("input_options", {}).get(key) != cache_options.get(key)\n'
            '                for key in ("dino_backend", "dino_model", "dino_embed_model")\n'
            '            ))',
        )
        text = _replace_once(
            text, runner.name,
            '                    if stage.name in force:\n                        stage_options.setdefault("force", True)',
            '                    if stage.name in force or dino_identity_changed:\n'
            '                        stage_options.setdefault("force", True)',
        )
    runner.write_text(text, encoding="utf-8")

    # Chair membership and generated references depend on DINOv2 even when crop files do
    # not change. Include the active inference identity in the upstream reference fingerprint
    # so flow.py forces regeneration instead of silently reusing old chair references.
    # Capture mtimes and .crop_inputs.json are operational metadata: extraction refreshes
    # them even when the frame bytes and crops are unchanged. Including either here caused
    # paid FLUX references to be regenerated on every resumed run. The crop evidence below
    # is content hashed, so it remains the correct signal for reference input changes.
    text = reference_fingerprint.read_text(encoding="utf-8")
    if "dino_identity" not in text:
        text = _replace_once(
            text, reference_fingerprint.name,
            "def reference_inputs(scan):\n",
            'def reference_inputs(scan):\n'
            '    from litereality_agent.settings import load_settings\n'
            '    settings = load_settings()\n'
            '    dino_identity = {"backend": settings.dino_backend,\n'
            '                     "detector_model": settings.dino_model,\n'
            '                     "embedding_model": settings.dino_embed_model}\n',
        )
        text = _replace_once(
            text, reference_fingerprint.name,
            "return {'geometry': json.loads(json.dumps(_input_fingerprint(scan, False))),\n",
            "return {'geometry': json.loads(json.dumps(_input_fingerprint(scan, False))),\n"
            "            'dino_identity': dino_identity,\n",
        )
    reference_fingerprint.write_text(text, encoding="utf-8")
    text = reference_fingerprint.read_text(encoding="utf-8")
    if "geometry = json.loads(json.dumps(_input_fingerprint(scan, False)))" not in text:
        text = _replace_once(
            text, reference_fingerprint.name,
            "    dino_identity = {\"backend\": settings.dino_backend,\n"
            "                     \"detector_model\": settings.dino_model,\n"
            "                     \"embedding_model\": settings.dino_embed_model}\n",
            "    dino_identity = {\"backend\": settings.dino_backend,\n"
            "                     \"detector_model\": settings.dino_model,\n"
            "                     \"embedding_model\": settings.dino_embed_model}\n"
            "    geometry = json.loads(json.dumps(_input_fingerprint(scan, False)))\n"
            "    geometry.pop(\"capture\", None)\n",
        )
        text = text.replace(
            "return {'geometry': json.loads(json.dumps(_input_fingerprint(scan, False))),\n",
            "return {'geometry': geometry,\n",
        )
    if 'p.name != ".crop_inputs.json"' not in text:
        text = text.replace(
            "if p.is_file() and p.suffix in {'.jpg', '.json'}}",
            "if p.is_file() and p.suffix in {'.jpg', '.json'} "
            "and p.name != '.crop_inputs.json'}",
        )
    reference_fingerprint.write_text(text, encoding="utf-8")

    # A matching, complete reference checkpoint is safe to reuse on ingest resumes too.
    # Requiring the reconstruct-only --skip-references flag caused failed ingests to rerun
    # chair judgment and paid image generation even when all reference inputs were identical.
    text = scene_flow.read_text(encoding="utf-8")
    old_reuse = "    reuse = args.skip_references and _references_on_disk(scan) and references_current"
    new_reuse = "    reuse = _references_on_disk(scan) and references_current"
    if old_reuse in text:
        text = _replace_once(text, scene_flow.name, old_reuse, new_reuse)
    elif new_reuse not in text:
        raise RuntimeError(f"Reference checkpoint reuse block changed unexpectedly in {scene_flow.name}.")
    scene_flow.write_text(text, encoding="utf-8")

    text = ingest.read_text(encoding="utf-8")
    if "--force-bbox-polish" not in text:
        text = _replace_once(
            text, ingest.name,
            '    if options.get("force"):\n        args.extend(("--force-extract", "--force-crop", "--force-image-generation"))',
            '    if options.get("force"):\n'
            '        args.extend(("--force-extract", "--force-crop", "--force-image-generation", "--force-bbox-polish"))',
        )
    ingest.write_text(text, encoding="utf-8")


def _patch_cli_defaults(source: str, filename: str) -> str:
    source = _replace_once(
        source,
        filename,
        'return {"chair_qc": getattr(args, "chair_qc", True)}',
        'return {"chair_qc": getattr(args, "chair_qc", False)}',
    )
    return _replace_once(
        source,
        filename,
        '"--chair-qc", dest="chair_qc", action="store_true", default=True,\n'
        '        help="QC generated chair meshes and regenerate the ones that fail (default)",',
        '"--chair-qc", dest="chair_qc", action="store_true", default=False,\n'
        '        help="unsupported in this PoC; requesting automatic chair repair fails clearly",',
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()
    install(args.checkout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
