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
    chair_repair = package / "pipeline" / "scene_init" / "reconstruct" / "mesh_qc" / "chair_repair.py"
    for path in (registry, reconstruction, reconstruction_service, chair_repair):
        if not path.is_file():
            raise RuntimeError(f"Pinned upstream file is missing: {path}")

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
    reconstruction_text = _replace_once(
        reconstruction_text,
        reconstruction.name,
        "            if not dst.exists() or dst.stat().st_mtime < ref.stat().st_mtime:\n                shutil.copy(ref, dst)\n",
        "            shutil.copy2(ref, dst)\n",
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
    )
    return 0 if generated and Path(generated).is_file() else 1'''
    repair_text = repair_text[:begin] + repaired_call + repair_text[finish:]

    # Validate every pinned replacement before changing the checkout.
    adapter.write_text(source, encoding="utf-8")
    registry.write_text(registry_text, encoding="utf-8")
    reconstruction.write_text(reconstruction_text, encoding="utf-8")
    reconstruction_service.write_text(reconstruction_service_text, encoding="utf-8")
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
