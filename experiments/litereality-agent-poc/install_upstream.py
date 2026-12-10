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


def _replace_once(source: str, filename: str, old: str, new: str) -> str:
    count = source.count(old)
    if count != 1:
        raise RuntimeError(f"Expected one pinned source block in {filename}, found {count}.")
    return source.replace(old, new)


def install(checkout: Path) -> None:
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
        print(f"Refreshed installed TRELLIS backend router in {checkout}")
        return
    if legacy_trellis_installed and not integration_installed:
        if not cli_defaults_patched:
            cli.write_text(_patch_cli_defaults(cli_text, cli.name), encoding="utf-8")
        _upgrade_trellis_router(package, checkout)
        _install_cpu_backend(package)
        _install_model_integrations(package, checkout)
        _install_layout_fixes(package)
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
        print(f"Updated LiteReality-Agent CLI defaults in {checkout}")
        return
    if integration_installed and cli_defaults_patched:
        _upgrade_trellis_router(package, checkout)
        _install_cpu_backend(package)
        _install_model_integrations(package, checkout)
        _install_layout_fixes(package)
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
        f"EXPERIMENT_DIR = Path(__file__).resolve().parents[4] / {os.path.relpath(HERE, checkout).replace(os.sep, '/')!r}",
        1,
    )
    modal_source = (HERE / "trellis_modal_service.py").read_text(encoding="utf-8")
    modal_source = modal_source.replace(
        old_dir,
        f"EXPERIMENT_DIR = Path(__file__).resolve().parents[4] / {os.path.relpath(HERE, checkout).replace(os.sep, '/')!r}",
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
        "            return root.is_dir() and bool(list(root.glob('*.glb')) + list(root.glob('*/*.glb')))",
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
    _install_cpu_backend(package)
    _install_model_integrations(package, checkout)
    _install_layout_fixes(package)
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


def _install_layout_fixes(package: Path) -> None:
    """Fix the observed slab-height and legacy layout-review integration failures."""
    layout = package / "pipeline" / "scene_init" / "layout"
    adapter = layout / "adapter.py"
    stage = layout / "stage.py"
    validation = layout / "validation.py"
    agent = layout / "agent.py"
    converge = layout / "converge.py"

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
    text = _replace_idempotently(text, stage.name, old_baseline_guard, new_baseline_guard)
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
    text = _replace_idempotently(
        text, converge.name,
        "def solve(shell, baseline, *, use_agent, max_rounds=6):\n",
        '''def _room_twin_clamp_fidelity(shell, baseline, max_horizontal=0.59):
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
''',
    )
    text = _replace_idempotently(
        text, converge.name,
        "    current, moves, log = repair(shell)\n",
        "    current, moves, log = repair(shell)\n    current = _room_twin_clamp_fidelity(current, baseline)\n",
    )
    text = _replace_idempotently(
        text, converge.name,
        "    calls = 0\n    stalled_rounds = 0\n",
        "    calls = 0\n    reviewed_objects = set()\n    stalled_rounds = 0\n",
    )
    text = _replace_idempotently(
        text, converge.name,
        "            calls += 1\n            proposal = propose(current, violation, root, suspicion='remaining geometry/fidelity violation')\n",
        "            if oid in reviewed_objects:\n                continue\n            reviewed_objects.add(oid)\n"
        "            calls += 1\n            proposal = propose(current, violation, root, suspicion='remaining geometry/fidelity violation')\n",
    )
    converge.write_text(text, encoding="utf-8")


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
            refs = dict(collect_references(context.scan))
        except (OSError, ValueError, KeyError, TypeError):
            return False
        trellis_expected = expected["trellis"] or (sorted(refs) if not any(expected.values()) else [])
        if set(trellis_expected) - refs.keys():
            return False
        if _missing_assets(context.scan, expected["procedural"] + expected["openings"]):
            return False
        if not trellis_expected:
            if any(expected.values()):
                return True
            return root.is_dir() and bool(list(root.glob('*.glb')) + list(root.glob('*/*.glb')))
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
    relative = os.path.relpath(HERE, checkout).replace(os.sep, "/")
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
    _install_cli_provider_choices(package)
    _install_procedural_workspace(package)
    _install_procedural_preview_framing(package)
    _install_procedural_validation_fail_closed(package)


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

    providers_init = package / "agent" / "providers" / "__init__.py"
    text = providers_init.read_text(encoding="utf-8")
    registration = "# room-twin: activate the explicitly configured Deep Agents provider\n"
    if registration not in text:
        text += ('\n' + registration
                 + 'from lr_deepagents.model_factory import make_model as _room_twin_model_factory\n'
                 + 'from lr_deepagents.register import install as _room_twin_install\n'
                 + '_room_twin_install(_room_twin_model_factory)\n')
        providers_init.write_text(text, encoding="utf-8")

    _install_runtime_image_model_default(package)
    _install_classification_resume(package)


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
    elif fixed not in text:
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
        path.write_text(text, encoding="utf-8")

    elif 'report.get("pass", False)' not in text or '"probe-execution"' not in text:
        raise RuntimeError("Procedural validation patch marker found with incompatible source layout")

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
    if cmarker not in ctext:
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
    relative_env = os.path.relpath(HERE.resolve(), package.parent.parent.resolve()).replace(os.sep, "/")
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
    relative_env = os.path.relpath(HERE.resolve(), checkout).replace(os.sep, "/")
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
            f"EXPERIMENT_DIR = Path(__file__).resolve().parents[4] / {os.path.relpath(HERE, checkout).replace(os.sep, '/')!r}",
            adapter_text,
            flags=re.MULTILINE,
        )
        adapter.write_text(adapter_text, encoding="utf-8")


def _install_dino_pipeline(package: Path) -> None:
    """Make CPU DINO failures and checkpoint-sensitive caches safe on fresh and old installs."""
    pipeline = package / "pipeline"
    chair = pipeline / "scene_init" / "ingest" / "references" / "chair_clusters.py"
    reference_fingerprint = pipeline / "scene_init" / "ingest" / "references" / "fingerprint.py"
    opening = pipeline / "scene_init" / "ingest" / "references" / "opening_references.py"
    bbox = pipeline / "scene_init" / "ingest" / "detect" / "bbox_polish.py"
    runner = pipeline / "runner.py"
    ingest = pipeline / "scene_init" / "ingest" / "__init__.py"
    for path in (chair, opening, bbox, runner, ingest, reference_fingerprint):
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
    chair.write_text(text, encoding="utf-8")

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
    opening.write_text(text, encoding="utf-8")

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
