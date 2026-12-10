# Reproducing the deployed Modal TRELLIS.2 L4 service

The existing service is already deployed as Modal app `litereality-trellis-l4`, function
`trellis`, environment `main`, using persistent volume `litereality-trellis-models`. This
document records the reviewed deployment configuration; normal pipeline use does **not** require
redeployment.

## Verified runtime

- Build and runtime GPU: NVIDIA L4; one maximum container, zero minimum containers, 10 second
  scaledown window, 1,200 second timeout, zero retries.
- `TORCH_CUDA_ARCH_LIST=8.9`, CUDA 12.4.1, PyTorch 2.6.0+cu124, remote Python 3.10,
  Transformers 4.57.5, Modal SDK 1.6.4 and Modal image builder 2025.06.
- Existing DINOv3 encoder: `camenduru/dinov3-vitl16-pretrain-lvd1689m`, revision
  `3c276edd87d6f6e569ff0c4400e086807d0f3881`, SHA-256
  `dcb2e45127cccbf1601e5f42fef165eea275c8e5213197e8dcf3f48822718179`.
- Persistent model volume: `litereality-trellis-models`.
- Source: LiteReality-Agent `28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1`; do not move the pin.

## Pinned source and Windows compatibility patch

Start from the upstream recipe at `deploy/modal/trellis/app.py` in the pinned checkout. On Windows,
make only these path-constant changes before deploy; use `Path` for actual filesystem I/O:

```diff
-from pathlib import Path
+from pathlib import Path, PurePosixPath
-APP_NAME = "litereality-trellis"
+APP_NAME = "litereality-trellis-l4"
-REMOTE_REPO_ROOT = Path("/root")
-WEIGHTS_ROOT = Path("/models")
+REMOTE_REPO_ROOT = PurePosixPath("/root")
+WEIGHTS_ROOT = PurePosixPath("/models")
-DINOV3_DIR = Path("/opt/dinov3")
+DINOV3_DIR = PurePosixPath("/opt/dinov3")
@@
     .run_commands(
@@
-        gpu="H100",
+        gpu="L4",
@@
-    gpu="H100",
+    gpu="L4",
```

Set the pinned image builder to 2025.06 and SDK to exactly `modal==1.6.4`; SDK 1.7.0 and newer
reject deployment images using Python 3.10. Preserve remote Python 3.10. Keep the existing image,
native extension layer, DINOv3 revision/digest, xFormers sparse attention and SDPA dense attention.
Use L4 for both the extension build GPU and function GPU. Keep `min_containers=0`, `max_containers=1`,
`scaledown_window=10`, `timeout=1200`, and `retries=0`. Do not deploy a second container or add a
keepalive. Confirm the deployment remains under app `litereality-trellis-l4` with function `trellis`
and the persistent volume above.

The function contract stays unchanged:

```python
{"image_b64": "...", "seed": 42, "pipeline_type": "512",
 "texture_size": 1024, "simplify": 0.95}
# -> {"glb_b64": "..."}
```

## Commands

In a Python 3.10 deployment environment with the deployment source and Modal credentials/profile:

```powershell
python -m pip install modal==1.6.4
modal profile activate <profile>
modal deploy <patched-deployment-entrypoint.py> --env main
```

These commands are for an intentional future redeployment only. The integration issue does not
require a deploy. For client use, select the existing app/function/environment in the PoC `.env`;
authenticate with `MODAL_TOKEN_ID` and `MODAL_TOKEN_SECRET`, or with `MODAL_PROFILE` pointing to a
named `~/.modal.toml` profile. Credentials are never written to asset metadata or usage records.

The recorded sequential warm benchmark loaded the model once (133.2 seconds) and reused one
container across six generations. Client elapsed times are not confirmed billed GPU time.
