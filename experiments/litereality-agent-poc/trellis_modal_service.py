"""Durable, validated adapter for the deployed Modal TRELLIS.2 function.

This intentionally keeps calls sequential: the deployed app is capped at one L4
container and benefits from a warm model. Modal FunctionCall IDs are persisted
before waiting so a later process can recover a spawned invocation.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import json
import os
import tempfile
import time
import tomllib
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from dotenv import dotenv_values

try:
    from .remote_service import (
        TrellisError, _atomic_json, _image_bytes, _safe_asset_id, _sha256,
        _sha256_file, _validate_glb,
    )
except ImportError:  # standalone tests import the experiment adapter directly
    from trellis_service import (
        TrellisError, _atomic_json, _image_bytes, _safe_asset_id, _sha256,
        _sha256_file, _validate_glb,
    )

EXPERIMENT_DIR = Path(__file__).resolve().parent
ENV_CONFIG = dotenv_values(EXPERIMENT_DIR / ".env")
PROVIDER = "modal"
GPU_USD_PER_SECOND = 0.000206


def _config(key: str, default: str = "") -> str:
    value = ENV_CONFIG.get(key)
    if value is None:
        value = os.environ.get(key, default)
    return str(value or "").strip()


def _stamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _persist_cache_usage(*, backend: str, configured_backend: str, asset_id: str,
                         image_hash: str, seed: int, pipeline_type: str) -> None:
    target_raw = _config("TRELLIS_USAGE_LOG")
    if not target_raw:
        return
    target = Path(target_raw).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    record_id = f"cache:{backend}:{asset_id}:{image_hash}:{seed}:{pipeline_type}"
    record = {"schema_version": 1, "record_id": record_id,
        "configured_backend": configured_backend, "actual_backend": backend,
        "provider": "modal" if backend == "modal" else "trellis-remote",
        "asset_id": asset_id, "mode": "fast" if pipeline_type == "512" else "normal",
        "pipeline_type": pipeline_type, "status": "done", "cache_reused": True,
        "actual_cost_usd": None, "estimated_gpu_cost_usd": 0.0,
        "pricing_basis": "cache_reuse_no_new_generation_charge", "started_at": _stamp(), "completed_at": _stamp(),
        "run_id": _config("LR_RUN_ID"), "scan_id": _config("LITEREALITY_SCAN"),
        "stage_id": _config("LR_STAGE_ID", "reconstruct")}
    if target.is_file():
        for line in target.read_text(encoding="utf-8").splitlines():
            try:
                if json.loads(line).get("record_id") == record_id:
                    return
            except (ValueError, AttributeError):
                continue
    with target.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(record, sort_keys=True) + "\n")


class ModalTrellisError(TrellisError):
    """Modal configuration, invocation, or result validation failure."""


class ModalTrellisService:
    name = "trellis-modal"

    def __init__(self, *, client: Any = None) -> None:
        self.mode, self.pipeline_type = _quality()
        self.app = _config("MODAL_TRELLIS_APP", "litereality-trellis-l4")
        self.function = _config("MODAL_TRELLIS_FUNCTION", "trellis")
        self.environment = _config("MODAL_ENVIRONMENT", "main")
        self.deployment_identity = configured_deployment_identity()
        self.profile = _config("MODAL_PROFILE")
        self.token_id = _config("MODAL_TOKEN_ID")
        self.token_secret = _config("MODAL_TOKEN_SECRET")
        self.rate = _rate()
        self.client = client
        self.last_report: dict[str, Any] = {"provider": self.name, "assets": []}

    def _function(self):
        if self.client is not None:
            return self.client
        if bool(self.token_id) != bool(self.token_secret):
            raise ModalTrellisError("Both MODAL_TOKEN_ID and MODAL_TOKEN_SECRET must be configured.")
        if not (self.profile or self.token_id):
            raise ModalTrellisError("Configure a Modal token pair or MODAL_PROFILE before dispatch.")
        try:
            import modal
        except ImportError as exc:
            raise ModalTrellisError("Modal SDK is unavailable; install the pinned optional Modal client.") from exc
        try:
            from modal.client import Client
            if self.token_id:
                client = Client.from_credentials(self.token_id, self.token_secret)
            else:
                profile_path = Path.home() / ".modal.toml"
                try:
                    profiles = tomllib.loads(profile_path.read_text(encoding="utf-8"))
                    profile = profiles.get(self.profile, {})
                    token_id, token_secret = profile.get("token_id"), profile.get("token_secret")
                except (OSError, ValueError) as exc:
                    raise ModalTrellisError("Could not read the configured Modal profile.") from exc
                if not token_id or not token_secret:
                    raise ModalTrellisError("Configured MODAL_PROFILE is missing a complete token pair in ~/.modal.toml.")
                client = Client.from_credentials(token_id, token_secret)
        except (ImportError, AttributeError, TypeError) as exc:
            raise ModalTrellisError("Installed Modal SDK lacks the supported credential client API.") from exc
        return modal.Function.from_name(
            self.app, self.function, environment_name=self.environment, client=client
        )

    def reconstruct(self, images: Any, *, out_dir: str, asset_id: str = "asset", **opts: Any) -> str:
        image = images[0] if isinstance(images, (list, tuple)) else images
        return self.reconstruct_many({asset_id: image}, out_dir=out_dir, **opts)[asset_id]

    def reconstruct_many(
        self, items: dict[str, Any], *, out_dir: str, seed: int = 42,
        simplify: float = 0.95, decimation: int = 50000, texture_size: int = 1024,
        pipeline_type: str | None = None, chair_repair: bool = False, **opts: Any,
    ) -> dict[str, str]:
        if opts:
            raise ModalTrellisError(f"Unsupported TRELLIS options: {', '.join(sorted(opts))}")
        if type(seed) is not int or simplify != 0.95 or decimation != 50000 or texture_size != 1024:
            raise ModalTrellisError("Modal TRELLIS requires seed=int and default export settings (simplify=.95, decimation=50000, texture_size=1024).")
        if chair_repair:
            raise ModalTrellisError("Chair repair is temporarily unsupported in this PoC.")
        if pipeline_type is not None and pipeline_type != self.pipeline_type:
            raise ModalTrellisError("pipeline_type conflicts with TRELLIS_MODE configuration.")
        prepared = [(_safe_asset_id(aid), *_image_bytes(image)) for aid, image in items.items()]
        root = Path(out_dir).resolve()
        root.mkdir(parents=True, exist_ok=True)
        self.last_report = {"provider": self.name, "mode": self.mode, "pipeline_type": self.pipeline_type,
            "seed": seed, "configured_backend": _backend(), "assets": []}
        results: dict[str, str] = {}
        for asset_id, image, _filename, _content_type in prepared:
            start = time.monotonic(); started_at = _stamp()
            image_hash = _sha256(image)
            output = root / f"{asset_id}.glb"
            meta_path = root / f"{asset_id}.trellis.json"
            meta = _read_metadata(meta_path)
            report: dict[str, Any] = {"asset_id": asset_id, "provider": PROVIDER,
                "configured_backend": _backend(), "mode": self.mode, "pipeline_type": self.pipeline_type,
                "seed": seed, "attempt_id": uuid.uuid4().hex, "retry_counts": {"submit": 0},
                "cache_reused": False, "resumed": False, "started_at": started_at,
                "fallback_reason": getattr(self, "fallback_reason", None),
                "actual_cost_usd": None, "actual_cost_status": "unknown",
                "estimated_gpu_cost_usd": None, "pricing_basis": None}
            self.last_report["assets"].append(report)
            try:
                if _cache_matches(meta, output, asset_id, image_hash, seed, self.mode, self.pipeline_type):
                    report.update(status="done", cache_reused=True, function_call_id=meta.get("function_call_id"),
                                  completed_at=_stamp(), elapsed_s=round(time.monotonic()-start, 3),
                                  record_id=f"cache:modal:{asset_id}:{image_hash}:{seed}:{self.pipeline_type}")
                    results[asset_id] = str(output)
                    continue
                if meta and meta.get("provider") != PROVIDER and meta.get("status") in {
                    "submitting", "outcome_unknown", "queued", "running", "interrupted"}:
                    raise ModalTrellisError("A different provider has unresolved work for this asset; recover it before switching backends.")
                if meta and meta.get("status") in {"submitting", "outcome_unknown"}:
                    raise ModalTrellisError("Modal submission outcome is ambiguous; refusing duplicate paid dispatch.")
                if meta and meta.get("status") in {"queued", "running", "interrupted"}:
                    if not _same(meta, asset_id, image_hash, seed, self.mode, self.pipeline_type):
                        raise ModalTrellisError("A different Modal request is pending for this asset.")
                    call_id = meta.get("function_call_id")
                    if not call_id:
                        raise ModalTrellisError("Persisted Modal call ID is missing; manual recovery is required.")
                    report.update(resumed=True, function_call_id=call_id)
                    report["attempt_id"] = meta.get("attempt_id", report["attempt_id"])
                    call = self._function_call(call_id)
                elif meta and meta.get("status") == "failed":
                    raise ModalTrellisError("Previous Modal call failed; deliberate manual recovery is required.")
                else:
                    request = {"image_b64": base64.b64encode(image).decode("ascii"), "seed": seed,
                        "pipeline_type": self.pipeline_type, "texture_size": texture_size, "simplify": simplify}
                    function = self._function()  # validate auth/SDK before writing an uncertain dispatch marker
                    meta = {"provider": PROVIDER, "asset_id": asset_id, "image_sha256": image_hash,
                        "seed": seed, "mode": self.mode, "pipeline_type": self.pipeline_type,
                        "deployment": self.deployment_identity,
                        "status": "submitting", "function_call_id": None, "started_at": started_at,
                        "attempt_id": report["attempt_id"], "run_id": _config("LR_RUN_ID"),
                        "scan_id": _config("LITEREALITY_SCAN"), "stage_id": _config("LR_STAGE_ID", "reconstruct"),
                        "fallback_reason": getattr(self, "fallback_reason", None),
                        "cost": {"actual_usd": None, "estimated_gpu_usd": None}}
                    _atomic_json(meta_path, meta)
                    try:
                        call = function.spawn(request)
                    except Exception as exc:
                        # The spawn outcome is not always knowable after transport loss.
                        meta["status"] = "outcome_unknown"; _atomic_json(meta_path, meta)
                        raise ModalTrellisError("Modal submission outcome is ambiguous; inspect the deployment before retrying.") from exc
                    call_id = getattr(call, "object_id", None)
                    if not isinstance(call_id, str) or not call_id:
                        meta["status"] = "outcome_unknown"; _atomic_json(meta_path, meta)
                        raise ModalTrellisError("Modal accepted a call without a persistable identifier; manual recovery is required.")
                    meta.update(status="queued", function_call_id=call_id)
                    _atomic_json(meta_path, meta)
                    report["function_call_id"] = call_id
                raw = call.get(timeout=1200)
                if not isinstance(raw, dict) or not isinstance(raw.get("glb_b64"), str):
                    raise ModalTrellisError("Modal returned a malformed TRELLIS response.")
                try:
                    glb = base64.b64decode(raw["glb_b64"], validate=True)
                except (binascii.Error, ValueError) as exc:
                    raise ModalTrellisError("Modal returned invalid base64 GLB data.") from exc
                temp_name = None
                try:
                    fd, temp_name = tempfile.mkstemp(prefix=output.name+".", suffix=".tmp", dir=root)
                    with os.fdopen(fd, "wb") as stream:
                        stream.write(glb); stream.flush(); os.fsync(stream.fileno())
                    temp = Path(temp_name); _validate_modal_glb(temp)
                    digest = _sha256_file(temp); size = temp.stat().st_size
                    os.replace(temp, output)
                finally:
                    if temp_name:
                        Path(temp_name).unlink(missing_ok=True)
                elapsed = round(time.monotonic()-start, 3)
                completed_at = _stamp()
                # This is explicitly a GPU-equivalent estimate based on client wait time;
                # it is not Modal's billed GPU duration or an invoiced charge.
                estimate = round(elapsed * self.rate, 8)
                meta.update(status="done", glb_sha256=digest, glb_bytes=size, completed_at=completed_at,
                    client_elapsed_s=elapsed, remote_execution_s=raw.get("execution_seconds"),
                    cost={"actual_usd": None, "estimated_gpu_usd": estimate,
                          "pricing_basis": "client_elapsed_gpu_equivalent_estimate; not billed GPU time",
                          "gpu_usd_per_second": self.rate})
                _atomic_json(meta_path, meta)
                report.update(status="done", completed_at=completed_at, elapsed_s=elapsed,
                    glb_sha256=digest, glb_bytes=size, estimated_gpu_cost_usd=estimate,
                    pricing_basis=meta["cost"]["pricing_basis"], remote_execution_s=meta.get("remote_execution_s"))
                results[asset_id] = str(output)
            except Exception as exc:
                elapsed = round(time.monotonic()-start, 3)
                report.update(status="ambiguous" if meta and meta.get("status") in {"submitting", "outcome_unknown"} else "failed",
                              error=exc.__class__.__name__, completed_at=_stamp(), elapsed_s=elapsed)
                if meta and meta.get("provider") == PROVIDER and meta.get("status") not in {"done", "outcome_unknown"}:
                    meta.update(status="interrupted" if meta.get("function_call_id") else "outcome_unknown",
                                updated_at=_stamp(), client_elapsed_s=elapsed)
                    _atomic_json(meta_path, meta)
                raise
            finally:
                report.setdefault("completed_at", _stamp())
                report.setdefault("elapsed_s", round(time.monotonic()-start, 3))
                self._persist_usage(report)
        return results

    def _function_call(self, call_id: str):
        if self.client is not None and hasattr(self.client, "from_id"):
            return self.client.from_id(call_id)
        if self.client is not None and hasattr(self.client, "get_call"):
            return self.client.get_call(call_id)
        try:
            import modal
            from modal.client import Client
            if self.token_id:
                client = Client.from_credentials(self.token_id, self.token_secret)
            else:
                profile_path = Path.home() / ".modal.toml"
                profiles = tomllib.loads(profile_path.read_text(encoding="utf-8"))
                profile = profiles.get(self.profile, {})
                token_id, token_secret = profile.get("token_id"), profile.get("token_secret")
                if not token_id or not token_secret:
                    raise ModalTrellisError("Configured MODAL_PROFILE is missing a complete token pair in ~/.modal.toml.")
                client = Client.from_credentials(token_id, token_secret)
            return modal.FunctionCall.from_id(call_id, client=client)
        except Exception as exc:
            raise ModalTrellisError("Unable to reconnect to persisted Modal call; no new call was submitted.") from exc

    @staticmethod
    def _persist_usage(record: dict[str, Any]) -> None:
        target_raw = _config("TRELLIS_USAGE_LOG")
        if not target_raw:
            return
        target = Path(target_raw).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        # Stable provider ID ensures repeated recovery does not double-count the attempt.
        record_id = (record.get("record_id") or record.get("function_call_id") or record.get("attempt_id") or (
            f"{record.get('asset_id')}:{record.get('started_at')}:{record.get('status')}")
        )
        value = {**record, "record_id": record_id,
            "run_id": _config("LR_RUN_ID"), "scan_id": _config("LITEREALITY_SCAN"),
            "stage_id": _config("LR_STAGE_ID", "reconstruct"),
            "configured_backend": _backend(), "actual_backend": "modal",
            "fallback_reason": record.get("fallback_reason"),
            "actual_cost_usd": None, "actual_cost_status": "unknown"}
        # JSONL is append-only; aggregation deduplicates stable IDs across repeated resumes.
        existing_ids = set()
        if target.is_file():
            for line in target.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    try: existing_ids.add(json.loads(line).get("record_id"))
                    except (ValueError, AttributeError): continue
        if record_id in existing_ids and record.get("cache_reused"):
            return
        # Repeated records for one call ID describe lifecycle transitions; aggregation
        # keeps the last state as one attempt instead of counting each resume separately.
        with target.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(value, sort_keys=True) + "\n")


def _quality() -> tuple[str, str]:
    mode = _config("TRELLIS_MODE", "normal")
    modes = {"fast": "512", "normal": "1024_cascade"}
    if mode not in modes:
        raise TrellisError("Invalid TRELLIS_MODE; expected 'fast' or 'normal'.")
    return mode, modes[mode]


def _backend() -> str:
    value = _config("TRELLIS_BACKEND", "university").lower()
    if value not in {"university", "modal", "auto"}:
        raise TrellisError("Invalid TRELLIS_BACKEND; expected university, modal, or auto.")
    return value


def configured_backend() -> str:
    return _backend()


def configured_deployment_identity() -> dict[str, str]:
    return {"app": _config("MODAL_TRELLIS_APP", "litereality-trellis-l4"),
            "function": _config("MODAL_TRELLIS_FUNCTION", "trellis"),
            "environment": _config("MODAL_ENVIRONMENT", "main")}


def _rate() -> float:
    value = _config("MODAL_GPU_USD_PER_SECOND", str(GPU_USD_PER_SECOND))
    try: rate = float(value)
    except ValueError as exc: raise TrellisError("MODAL_GPU_USD_PER_SECOND must be numeric.") from exc
    if rate < 0: raise TrellisError("MODAL_GPU_USD_PER_SECOND must be non-negative.")
    return rate


def _read_metadata(path: Path) -> dict[str, Any] | None:
    if path.is_symlink(): raise TrellisError("Refusing symbolic-link metadata file.")
    if not path.exists(): return None
    try: value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc: raise TrellisError("TRELLIS metadata is corrupt; refusing regeneration.") from exc
    if not isinstance(value, dict): raise TrellisError("TRELLIS metadata has an invalid structure.")
    return value


def _same(meta: dict[str, Any], asset: str, image_hash: str, seed: int, mode: str, pipeline: str) -> bool:
    return (meta.get("provider") == PROVIDER and meta.get("asset_id") == asset and
        meta.get("image_sha256") == image_hash and meta.get("seed") == seed and
        meta.get("mode") == mode and meta.get("pipeline_type") == pipeline and
        meta.get("deployment") == {"app": _config("MODAL_TRELLIS_APP", "litereality-trellis-l4"),
                                    "function": _config("MODAL_TRELLIS_FUNCTION", "trellis"),
                                    "environment": _config("MODAL_ENVIRONMENT", "main")})


def _cache_matches(meta: dict[str, Any] | None, output: Path, asset: str, image_hash: str,
                   seed: int, mode: str, pipeline: str) -> bool:
    if not meta or meta.get("status") != "done" or not _same(meta, asset, image_hash, seed, mode, pipeline): return False
    if output.is_symlink() or not output.is_file(): return False
    try:
        _validate_modal_glb(output)
        return _sha256_file(output) == meta.get("glb_sha256")
    except (OSError, TrellisError): return False


def _validate_modal_glb(path: Path) -> None:
    """Validate the GLB container and its required glTF 2.0 JSON asset declaration."""
    _validate_glb(path)
    with path.open("rb") as stream:
        stream.seek(12)
        chunk_length = int.from_bytes(stream.read(4), "little")
        chunk_type = int.from_bytes(stream.read(4), "little")
        if chunk_type != 0x4E4F534A or chunk_length <= 0:
            raise ModalTrellisError("Modal output GLB has no JSON document.")
        try:
            document = json.loads(stream.read(chunk_length).decode("utf-8").rstrip(" \x00"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ModalTrellisError("Modal output GLB contains malformed JSON.") from exc
    if not isinstance(document, dict) or not isinstance(document.get("asset"), dict) or document["asset"].get("version") != "2.0":
        raise ModalTrellisError("Modal output GLB does not declare a glTF 2.0 asset.")


class TrellisRouterService:
    """Provider selection with per-asset, safe university-first failover."""
    name = "trellis-router"
    def __init__(self) -> None:
        self.backend = _backend(); self.mode, self.pipeline_type = _quality(); self.last_report = {"assets": []}
        self._university = None; self._modal = None

    def _service(self, provider: str):
        if provider == "university":
            if self._university is None:
                try:
                    from .remote_service import RemoteTrellisService
                except ImportError:
                    from trellis_service import RemoteTrellisService
                self._university = RemoteTrellisService()
            return self._university
        if self._modal is None: self._modal = ModalTrellisService()
        return self._modal

    def reconstruct(self, images: Any, *, out_dir: str, asset_id: str = "asset", **opts: Any) -> str:
        image = images[0] if isinstance(images, (list, tuple)) else images
        return self.reconstruct_many({asset_id: image}, out_dir=out_dir, **opts)[asset_id]

    def reconstruct_many(self, items: dict[str, Any], *, out_dir: str, seed: int = 42,
                         simplify: float = .95, decimation: int = 50000, texture_size: int = 1024,
                         pipeline_type: str | None = None, chair_repair: bool = False, **opts: Any):
        if opts:
            raise TrellisError(f"Unsupported TRELLIS options: {', '.join(sorted(opts))}")
        if chair_repair:
            raise TrellisError("Chair repair is temporarily unsupported in this PoC.")
        if type(seed) is not int:
            raise TrellisError("Seed must be an integer.")
        if pipeline_type is not None and pipeline_type != self.pipeline_type:
            raise TrellisError("pipeline_type conflicts with TRELLIS_MODE configuration.")
        prepared = [(_safe_asset_id(aid), *_image_bytes(image)) for aid, image in items.items()]
        self.last_report = {"configured_backend": self.backend, "mode": self.mode,
                            "pipeline_type": self.pipeline_type, "assets": []}
        results = {}
        root = Path(out_dir).resolve(); root.mkdir(parents=True, exist_ok=True)
        for aid, payload, _filename, _ctype in prepared:
            # Resume pending jobs only with their original provider; backend switching cannot
            # discard or duplicate them.
            prior = _read_metadata(root / f"{aid}.trellis.json")
            image_hash = _sha256(payload)
            if self.cache_matches(prior, root / f"{aid}.glb", image_hash, seed):
                actual = "modal" if prior.get("provider") == "modal" else "university"
                _persist_cache_usage(backend=actual, configured_backend=self.backend, asset_id=aid,
                                     image_hash=image_hash, seed=seed, pipeline_type=self.pipeline_type)
                report = {"asset_id": aid, "configured_backend": self.backend,
                          "actual_backend": actual, "fallback_reason": None,
                          "resumed": False, "status": "done", "cache_reused": True}
                self.last_report["assets"].append(report)
                results[aid] = str(root / f"{aid}.glb")
                continue
            pending = prior and prior.get("status") in {"submitting", "outcome_unknown", "queued", "running", "downloading", "interrupted"}
            if pending:
                actual = "modal" if prior.get("provider") == "modal" else "university"
                reason = None
            elif self.backend == "university": actual, reason = "university", None
            elif self.backend == "modal": actual, reason = "modal", None
            else:
                available, reason = university_readiness()
                actual = "university" if available else "modal"
            service = self._service(actual)
            if actual == "modal":
                service.fallback_reason = reason
            report = {"asset_id": aid, "configured_backend": self.backend, "actual_backend": actual,
                      "fallback_reason": reason, "resumed": bool(pending)}
            self.last_report["assets"].append(report)
            try:
                results[aid] = service.reconstruct_many({aid: payload}, out_dir=str(root), seed=seed,
                    simplify=simplify, decimation=decimation, texture_size=texture_size,
                    pipeline_type=pipeline_type, chair_repair=chair_repair, **opts)[aid]
                report.update(status="done", provider_call=service.last_report.get("assets", [{}])[-1])
            except Exception as exc:
                report.update(status="failed", error=type(exc).__name__)
                # Only fail over when the preflight established unavailability before POST.
                if self.backend == "auto" and not pending and actual == "university" and isinstance(exc, UniversityUnavailableError):
                    report.update(actual_backend="modal", fallback_reason=exc.category)
                    modal = self._service("modal")
                    modal.fallback_reason = exc.category
                    results[aid] = modal.reconstruct_many({aid: payload}, out_dir=str(root), seed=seed,
                        simplify=simplify, decimation=decimation, texture_size=texture_size,
                        pipeline_type=pipeline_type, chair_repair=chair_repair, **opts)[aid]
                    report.update(status="done", provider_call=modal.last_report.get("assets", [{}])[-1])
                else:
                    raise
        return results

    def cache_matches(self, metadata: dict[str, Any] | None, output: Path, image_hash: str, seed: int) -> bool:
        providers = {"university": {"trellis-remote"}, "modal": {"modal"}, "auto": {"trellis-remote", "modal"}}[self.backend]
        if not metadata or metadata.get("provider") not in providers: return False
        if metadata.get("provider") == "trellis-remote" and metadata.get("service_url", "https://trellis.aurilabs.de") != "https://trellis.aurilabs.de": return False
        if metadata.get("mode") != self.mode: return False
        if metadata.get("image_sha256") != image_hash or metadata.get("seed") != seed or metadata.get("pipeline_type") != self.pipeline_type: return False
        if metadata.get("provider") == "modal" and metadata.get("deployment") != {
                **configured_deployment_identity()}:
            return False
        if output.is_symlink() or not output.is_file(): return False
        try:
            _validate_glb(output)
            return _sha256_file(output) == metadata.get("glb_sha256")
        except (OSError, TrellisError): return False

    @staticmethod
    def _read_metadata(path: Path):
        return _read_metadata(path)


class UniversityUnavailableError(TrellisError):
    """Read-only preflight proved the university API unavailable before submission."""
    def __init__(self, category: str): self.category = category; super().__init__(f"University TRELLIS unavailable ({category}).")


def university_readiness() -> tuple[bool, str | None]:
    """Probe a documented GET route with a sentinel ID; never creates a generation job."""
    try:
        from .remote_service import BASE_URL, ENV_CONFIG as UNI_ENV, _response_kind
    except ImportError:
        from trellis_service import BASE_URL, ENV_CONFIG as UNI_ENV, _response_kind
    import requests
    key = str(UNI_ENV.get("TRELLIS_API_KEY") or os.environ.get("TRELLIS_API_KEY", "")).strip()
    if not key: raise TrellisError("TRELLIS_API_KEY is required for TRELLIS_BACKEND=auto.")
    try:
        response = requests.get(f"{BASE_URL}/v1/jobs/room-twin-readiness-probe", headers={"X-API-Key": key},
                                timeout=(2, 3), allow_redirects=False)
    except requests.exceptions.ConnectTimeout:
        return False, "connect_timeout_before_submission"
    except requests.exceptions.ReadTimeout:
        return False, "bounded_read_timeout_on_non_mutating_preflight"
    except requests.exceptions.SSLError as exc:
        raise TrellisError("University TRELLIS TLS verification failed during preflight; no fallback attempted.") from exc
    except requests.exceptions.ConnectionError:
        return False, "dns_or_connection_failure_before_submission"
    try:
        kind = _response_kind(response)
        if kind == "frp": return False, "verified_frp_reverse_proxy_outage"
        # A structured API response (including a normal JSON not-found response) proves
        # reachability. Auth, contention and server failures are not fallback conditions.
        if kind == "json":
            if response.status_code in {401, 403}: raise TrellisError("University TRELLIS authentication failed during preflight.")
            return True, None
        raise TrellisError(f"University TRELLIS preflight was inconclusive (HTTP {response.status_code}); no fallback attempted.")
    finally:
        response.close()

