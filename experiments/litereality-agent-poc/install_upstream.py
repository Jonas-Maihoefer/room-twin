"""Apply this PoC's TRELLIS adapter to the pinned LiteReality-Agent checkout.

Usage: python install_upstream.py PATH_TO_LITEREALITY_AGENT_CHECKOUT
"""

from __future__ import annotations

import argparse
import subprocess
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
    head = subprocess.run(
        ["git", "-C", str(checkout), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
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
    for path in (
        registry,
        reconstruction,
        reconstruction_service,
        reconstruction_stage,
        scene_init_flow,
        runner,
        cli,
        chair_repair,
    ):
        if not path.is_file():
            raise RuntimeError(f"Pinned upstream file is missing: {path}")

    integration_installed = (
        "trellis_mode" in runner.read_text(encoding="utf-8")
        and "Only the university RemoteTrellisService" in reconstruction_service.read_text(encoding="utf-8")
        and "Chair repair is temporarily unsupported in this PoC." in chair_repair.read_text(encoding="utf-8")
        and "gen3d_from_settings" in chair_repair.read_text(encoding="utf-8")
        and "chair_repair=True" not in chair_repair.read_text(encoding="utf-8")
        and "args.chair_qc or full" not in scene_init_flow.read_text(encoding="utf-8")
        and "chair repair is temporarily unsupported in this PoC" in scene_init_flow.read_text(encoding="utf-8")
        and "context.environment" in reconstruction_stage.read_text(encoding="utf-8")
        and "local TRELLIS fallback is disabled" in reconstruction.read_text(encoding="utf-8")
    )
    cli_text = cli.read_text(encoding="utf-8")
    cli_defaults_patched = (
        'getattr(args, "chair_qc", False)' in cli_text
        and '"--chair-qc", dest="chair_qc", action="store_true", default=False,' in cli_text
        and "requesting automatic chair repair fails clearly" in cli_text
    )
    if integration_installed and not cli_defaults_patched:
        # Older installs already have all adapter changes, but their public CLI still enables
        # chair repair by default. Correct that file in place instead of reapplying every patch.
        cli_text = _patch_cli_defaults(cli_text, cli.name)
        cli.write_text(cli_text, encoding="utf-8")
        print(f"Updated LiteReality-Agent CLI defaults in {checkout}")
        return
    if integration_installed and cli_defaults_patched:
        print(f"University TRELLIS integration is already installed in {checkout}")
        return

    adapter = package / "models" / "trellis" / "remote_service.py"
    adapter.parent.mkdir(parents=True, exist_ok=True)
    source = (HERE / "trellis_service.py").read_text(encoding="utf-8")
    old_dir = "EXPERIMENT_DIR = Path(__file__).resolve().parent"
    if old_dir not in source:
        raise RuntimeError("Adapter dotenv path anchor changed; refusing a partial install.")
    source = source.replace(old_dir, f"EXPERIMENT_DIR = Path({str(HERE)!r})", 1)
    registry_text = registry.read_text(encoding="utf-8")
    start = registry_text.index("def gen3d_from_settings(")
    end = registry_text.index("\ndef detection_from_settings(", start)
    replacement = '''def gen3d_from_settings(settings: LiteRealitySettings | None = None):
    """TRELLIS.2 is exclusively provided by the university API in this PoC."""
    from litereality_agent.models.trellis.remote_service import RemoteTrellisService

    return RemoteTrellisService()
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
        '''    from litereality_agent.models.trellis.remote_service import RemoteTrellisService

    if not isinstance(service, RemoteTrellisService):
        raise TypeError("Only the university RemoteTrellisService is supported.")
    _SERVICE = service''',
    )

    reconstruction_stage_text = reconstruction_stage.read_text(encoding="utf-8")
    complete_start = reconstruction_stage_text.index("def complete(context: RunContext) -> bool:")
    complete_end = reconstruction_stage_text.index("\n\ndef run(", complete_start)
    complete_code = "\n".join([
        "def complete(context: RunContext) -> bool:",
        '    """Reuse only when every routed reconstruction asset is complete."""',
        "    import os",
        "    from litereality_agent.models.trellis.remote_service import RemoteTrellisService, _image_bytes, _sha256",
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
        "    service = RemoteTrellisService()",
        "    for asset_id in trellis_expected:",
        "        try:",
        "            reference = refs[asset_id]",
        "            data, _, _ = _image_bytes(reference)",
        '            output = root / f"{asset_id}.glb"',
        '            metadata = service._read_metadata(root / f"{asset_id}.trellis.json")',
        '            seed = metadata.get("seed") if metadata else None',
        "            if type(seed) is not int or not service._cache_matches(metadata, output, _sha256(data), seed):",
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
            '            if stage.name == "reconstruct":',
            '                from litereality_agent.models.trellis.remote_service import configured_mode',
            '',
            '                cache_options["trellis_mode"] = configured_mode()[0]',
        ]),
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

    # Validate every pinned replacement before changing the checkout.
    adapter.write_text(source, encoding="utf-8")
    registry.write_text(registry_text, encoding="utf-8")
    reconstruction.write_text(reconstruction_text, encoding="utf-8")
    reconstruction_service.write_text(reconstruction_service_text, encoding="utf-8")
    reconstruction_stage.write_text(reconstruction_stage_text, encoding="utf-8")
    scene_init_flow.write_text(scene_init_flow_text, encoding="utf-8")
    runner.write_text(runner_text, encoding="utf-8")
    cli.write_text(cli_text, encoding="utf-8")
    chair_repair.write_text(repair_text, encoding="utf-8")
    print(f"Installed university TRELLIS adapter into {checkout}")
    print("The original upstream checkout now has local PoC integration edits.")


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
