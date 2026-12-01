import subprocess
from pathlib import Path

from install_upstream import PIN, install


def test_pinned_upstream_installer_routes_each_reconstruction_path(tmp_path, monkeypatch):
    checkout = tmp_path / "upstream"
    package = checkout / "src" / "litereality_agent"
    registry = package / "models" / "registry.py"
    reconstruction = package / "pipeline" / "scene_init" / "reconstruct" / "flow.py"
    reconstruction_service = package / "pipeline" / "scene_init" / "reconstruct" / "service.py"
    chair_repair = package / "pipeline" / "scene_init" / "reconstruct" / "mesh_qc" / "chair_repair.py"
    for path in (registry, reconstruction, reconstruction_service, chair_repair):
        path.parent.mkdir(parents=True, exist_ok=True)
    registry.write_text(
        """def gen3d_from_settings(settings=None):
    if settings.modal_configured():
        return ModalTrellisService()
    return LocalTrellisService()

def detection_from_settings(settings=None):
    return GroundingDinoService()
""",
        encoding="utf-8",
    )
    reconstruction.write_text(
        """def run():
    if not reconstructor.using_service() and python is None:
        svc = gen3d_from_settings()
        reconstructor.set_service(svc)
        for asset_id, ref in refs:
            if not dst.exists() or dst.stat().st_mtime < ref.stat().st_mtime:
                shutil.copy(ref, dst)
    results = reconstructor.reconstruct_refs(
        staged, recon_dir, seed=seed
    )
""",
        encoding="utf-8",
    )
    reconstruction_service.write_text(
        """def reconstruct_refs(
    refs,
    out_dir,
    *,
    seed=42,
    simplify=0.95,
    texture_size: int = 1024,
):
    return _SERVICE.reconstruct_many(
        items, out_dir=str(out_dir), seed=seed, simplify=simplify, texture_size=texture_size
    )
""",
        encoding="utf-8",
    )
    chair_repair.write_text(
        """def _trellis_one(scan, ref_png, out_glb, *, python, seed, decimation):
    from litereality_agent.settings import load_settings
    settings = load_settings()
    if settings.modal_trellis_app or settings.trellis_python:
        service = gen3d_from_settings(settings)
        generated = service.reconstruct([ref_png], out_dir=str(out_glb.parent), asset_id=out_glb.stem, seed=seed)
        return 0 if generated else 1
    return subprocess.run([]).returncode

def repair_scan():
    pass
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        "install_upstream.subprocess.run",
        lambda *_args, **_kwargs: subprocess.CompletedProcess([], 0, stdout=PIN + "\n"),
    )

    install(checkout)

    patched_registry = registry.read_text(encoding="utf-8")
    patched_reconstruction = reconstruction.read_text(encoding="utf-8")
    patched_service = reconstruction_service.read_text(encoding="utf-8")
    patched_chair = chair_repair.read_text(encoding="utf-8")
    assert "RemoteTrellisService()" in patched_registry
    assert "ModalTrellisService" not in patched_registry
    assert "GroundingDinoService" in patched_registry
    assert "python is None" not in patched_reconstruction
    assert "decimation=decimation" in patched_reconstruction
    assert "if not dst.exists()" not in patched_reconstruction
    assert "shutil.copy2(ref, dst)" in patched_reconstruction
    assert "decimation: int = 50000" in patched_service
    assert "decimation=decimation" in patched_service
    assert "gen3d_from_settings()" in patched_chair
    assert "ModalTrellisService" not in patched_chair
