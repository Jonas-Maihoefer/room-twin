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
    runner = package / "pipeline" / "runner.py"
    chair_repair = package / "pipeline" / "scene_init" / "reconstruct" / "mesh_qc" / "chair_repair.py"
    for path in (registry, reconstruction, reconstruction_service, reconstruction_stage, runner, chair_repair):
        if not path.is_file():
            raise RuntimeError(f"Pinned upstream file is missing: {path}")

    if (
        "trellis_mode" in runner.read_text(encoding="utf-8")
        and "Only the university RemoteTrellisService" in reconstruction_service.read_text(encoding="utf-8")
        and "decimation=decimation" in chair_repair.read_text(encoding="utf-8")
        and "chair_repair=True" in chair_repair.read_text(encoding="utf-8")
        and "context.environment" in reconstruction_stage.read_text(encoding="utf-8")
        and "local TRELLIS fallback is disabled" in reconstruction.read_text(encoding="utf-8")
    ):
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
        '    """Reuse only when TRELLIS assets and reconstruction outputs are complete."""',
        "    import os",
        "    import json",
        "    from litereality_agent.models.trellis.remote_service import RemoteTrellisService, _image_bytes, _sha256",
        "    from unittest.mock import patch",
        "    from litereality_agent.pipeline.scene_init import paths as config",
        "    from litereality_agent.pipeline.scene_init.reconstruct.flow import collect_references, _trellis_route",
        "",
        '    root = context.object_root / "reconstructed_objs"',
        "    with patch.dict(os.environ, context.environment, clear=True):",
        "        config.set_scan(context.scan)",
        "        refs = collect_references(context.scan)",
        "        route = _trellis_route(context.scan)",
        "        if route is not None and route - {asset_id for asset_id, _ in refs}:",
        "            return False",
        "        if route is None:",
        "            obj_root = config.object_refs_root() / context.scan",
        "            if obj_root.is_dir() and any(not (path / 'reference_1024.png').is_file() for path in obj_root.iterdir() if path.is_dir()):",
        "                return False",
        "            chair_root = config.chair_clusters_root() / context.scan",
        "            cluster_file = chair_root / 'chair_clusters.json'",
        "            if cluster_file.is_file():",
        "                chair_refs = chair_root / 'references'",
        "                if not chair_refs.is_dir():",
        "                    chair_refs = chair_root / 'nano_banana_normalized_1024'",
        "                if any(not (chair_refs / f\"{cluster['cluster_id']}.png\").is_file() for cluster in json.loads(cluster_file.read_text(encoding='utf-8')).get('clusters', [])):",
        "                    return False",
        "            opening_root = config.opening_refs_root() / context.scan",
        "            if opening_root.is_dir() and any(not (path / 'reference_1024.png').is_file() for path in opening_root.iterdir() if path.is_dir()):",
        "                return False",
        "        if not refs:",
        "            return root.is_dir() and bool(list(root.glob('*.glb')) + list(root.glob('*/*.glb')))",
        "    service = RemoteTrellisService()",
        "    for asset_id, reference in refs:",
        "        try:",
        "            data, _, _ = _image_bytes(reference)",
        '            output = root / f"{asset_id}.glb"',
        '            metadata = service._read_metadata(root / f"{asset_id}.trellis.json")',
        '            seed = metadata.get("seed") if metadata else None',
        "            if type(seed) is not int or not service._cache_matches(metadata, output, _sha256(data), seed):",
        "                return False",
        "        except (OSError, ValueError, RuntimeError):",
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
        chair_repair=True,
    )
    return 0 if generated and Path(generated).is_file() else 1'''
    repair_text = repair_text[:begin] + repaired_call + repair_text[finish:]
    marker = '        shutil.copy2(glb, glb.with_suffix(".glb.orig"))  # back up the bad one\n        passed = False\n        for attempt in range(1, max_attempts + 1):\n            # 1. Regenerate the reference (force → a fresh, different image).\n'
    recovery = '''        original = glb.with_suffix(".glb.orig")
        shutil.copy2(glb, original)  # back up the bad one
        metadata_path = glb.with_suffix(".trellis.json")
        original_metadata = metadata_path.with_suffix(metadata_path.suffix + ".orig")
        if metadata_path.is_file():
            shutil.copy2(metadata_path, original_metadata)
        else:
            original_metadata.unlink(missing_ok=True)
        passed = False
        start_attempt = 1

        # A previous invocation may have generated its repair image and accepted the
        # incremented-seed job before polling was interrupted. Resume that exact request
        # before asking the image provider for another reference.
        from litereality_agent.models.trellis.remote_service import RemoteTrellisService, _image_bytes, _sha256

        pending = RemoteTrellisService._read_metadata(metadata_path)
        ref = _normalized_ref(scan, cid)
        pending_states = {"queued", "running", "downloading", "interrupted"}
        if pending and ref.is_file() and pending.get("status") in pending_states:
            probe = RemoteTrellisService()
            if pending.get("mode") in {"fast", "normal"} and pending.get("pipeline_type") == {"fast": "512", "normal": "1024_cascade"}[pending["mode"]]:
                probe.mode = pending["mode"]
                probe.pipeline_type = pending["pipeline_type"]
            try:
                ref_data, _, _ = _image_bytes(ref)
                pending_seed = pending.get("seed")
                if (
                    type(pending_seed) is int
                    and pending_seed > seed
                    and probe._same_request(pending, cid, _sha256(ref_data), pending_seed)
                ):
                    repair_attempt = pending_seed - seed
                    rc = _trellis_one(
                        scan, ref, glb, python=python, seed=pending_seed, decimation=decimation
                    )
                    qa2 = (
                        _qa(glb, scan, cid)
                        if rc == 0 and glb.is_file()
                        else {"status": "fail", "flags": ["trellis_failed"]}
                    )
                    rec["attempts"].append(
                        {"attempt": repair_attempt, "status": qa2["status"], "flags": qa2["flags"]}
                    )
                    if qa2["status"] != "fail":
                        passed = True
                        rec["final"] = qa2["status"]
                    start_attempt = repair_attempt + 1
            except (OSError, ValueError, RuntimeError):
                pass

        for attempt in range(start_attempt, max_attempts + 1) if not passed else ():
            # 1. Regenerate the reference (force → a fresh, different image).
'''
    if repair_text.count(marker) != 1:
        raise RuntimeError("Expected one pinned chair-repair recovery anchor.")
    repair_text = repair_text.replace(marker, recovery, 1)
    repair_text = repair_text.replace(
        '            shutil.copy2(glb.with_suffix(".glb.orig"), glb)\n            rec["final"] = "still_failing_restored_original"',
        '            shutil.copy2(original, glb)\n'
        '            if original_metadata.is_file():\n'
        '                shutil.copy2(original_metadata, metadata_path)\n'
        '            else:\n'
        '                metadata_path.unlink(missing_ok=True)\n'
        '            rec["final"] = "still_failing_restored_original"',
    )
    if 'shutil.copy2(original, glb)' not in repair_text or 'shutil.copy2(original_metadata, metadata_path)' not in repair_text:
        raise RuntimeError("Failed to patch chair-repair sidecar restoration.")

    # Validate every pinned replacement before changing the checkout.
    adapter.write_text(source, encoding="utf-8")
    registry.write_text(registry_text, encoding="utf-8")
    reconstruction.write_text(reconstruction_text, encoding="utf-8")
    reconstruction_service.write_text(reconstruction_service_text, encoding="utf-8")
    reconstruction_stage.write_text(reconstruction_stage_text, encoding="utf-8")
    runner.write_text(runner_text, encoding="utf-8")
    chair_repair.write_text(repair_text, encoding="utf-8")
    print(f"Installed university TRELLIS adapter into {checkout}")
    print("The original upstream checkout now has local PoC integration edits.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    args = parser.parse_args()
    install(args.checkout)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
