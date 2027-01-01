"""Run the production evaluated-mesh exporter in a disposable Blender process."""

import json
import os
import subprocess
import tempfile
from pathlib import Path


def extract(path, kind, reference, manifest=None, blender=None):
    binary = blender or os.getenv("LR_BLENDER_BIN") or "blender"
    with tempfile.TemporaryDirectory(prefix="spatial-") as tmp:
        root = Path(tmp)
        spec = {
            "source": str(Path(path).resolve(strict=True)),
            "format": kind,
            "reference": reference,
        }
        (root / "request.json").write_text(json.dumps(spec), encoding="utf8")
        (root / "manifest.json").write_bytes(
            Path(manifest).read_bytes() if manifest else b"{}"
        )
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("BLENDER_", "PYTHON"))
        }
        env.update(
            BLENDER_USER_CONFIG=tmp, TEMP=tmp, TMP=tmp, CUDA_VISIBLE_DEVICES="-1"
        )
        proc = subprocess.run(
            [
                str(binary),
                "--background",
                "--factory-startup",
                "--disable-autoexec",
                "--python-exit-code",
                "1",
                "--python",
                str(Path(__file__).with_name("worker.py").resolve()),
                "--",
                tmp,
            ],
            check=False,
            cwd=tmp,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=600,
        )
        if proc.returncode or not (root / "result.json").exists():
            raise RuntimeError(
                "Scene evidence unavailable: "
                + proc.stdout.decode(errors="replace")[-2000:]
            )
        return json.loads((root / "result.json").read_text(encoding="utf8"))
