"""Sequential, resumable client for the university TRELLIS.2 API.

This module intentionally has no local inference fallback. Its API key and mode are
read from the experiment-local .env file, independent of the process working directory.
"""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import re
import struct
import tempfile
import time
import uuid
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import requests
from dotenv import dotenv_values

EXPERIMENT_DIR = Path(__file__).resolve().parent
ENV_FILE = EXPERIMENT_DIR / ".env"
ENV_CONFIG = dotenv_values(ENV_FILE)

BASE_URL = "https://trellis.aurilabs.de"
PIPELINE_TYPES = {"fast": "512", "normal": "1024_cascade"}
POLL_INTERVAL_SECONDS = 5
MAX_SUBMIT_ATTEMPTS = 3
BUSY_RETRY_DELAY_SECONDS = 300
MAX_GET_ATTEMPTS = 3
MAX_POLL_SECONDS = 600
MAX_ASSET_SECONDS = 1800
SUBMIT_TIMEOUT_SECONDS = 120
STATUS_TIMEOUT_SECONDS = 30
DOWNLOAD_TIMEOUT_SECONDS = 300
GET_BACKOFF_SECONDS = (2, 4)
FRP_RETRY_SECONDS = 60
FRP_DIAGNOSTIC = "The page you requested was not found."
JOB_STATES = {"queued", "running", "done", "failed"}
ASSET_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
JOB_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,199}$")


class TrellisError(RuntimeError):
    """Sanitized service or configuration failure."""


class UniversityUnavailableError(TrellisError):
    """Typed proof that the university service is unavailable before acceptance."""
    def __init__(self, category: str):
        self.category = category
        super().__init__(f"University TRELLIS unavailable before acceptance ({category}).")


class AmbiguousSubmissionError(TrellisError):
    """The POST may have created work; automatic resubmission is unsafe."""


class LostJobError(TrellisError):
    """The reachable API reports that a previously accepted job no longer exists."""


def configured_mode() -> tuple[str, str]:
    configured = ENV_CONFIG.get("TRELLIS_MODE")
    mode = str(configured if configured is not None else os.environ.get("TRELLIS_MODE", "normal")).strip()
    if mode not in PIPELINE_TYPES:
        raise TrellisError("Invalid TRELLIS_MODE; expected 'fast' or 'normal'.")
    return mode, PIPELINE_TYPES[mode]


def _atomic_json(path: Path, value: dict[str, Any]) -> None:
    handle, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    temporary = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(value, stream, indent=2, sort_keys=True)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _safe_asset_id(asset_id: str) -> str:
    if not isinstance(asset_id, str) or not ASSET_ID_PATTERN.fullmatch(asset_id):
        raise TrellisError(f"Invalid asset ID: {asset_id!r}")
    if asset_id in {".", ".."}:
        raise TrellisError(f"Invalid asset ID: {asset_id!r}")
    return asset_id


def _image_bytes(image: Any) -> tuple[bytes, str, str]:
    """Return validated image bytes, multipart filename and content type."""
    if isinstance(image, (str, os.PathLike)):
        path = Path(image)
        if not path.is_file() or path.suffix.lower() not in {".jpg", ".jpeg", ".png"}:
            raise TrellisError("Image input must be an existing JPG or PNG file.")
        payload = path.read_bytes()
        filename = path.name
    elif isinstance(image, bytes):
        payload = image
        filename = "reference.png"
    elif hasattr(image, "save"):
        stream = io.BytesIO()
        try:
            image.save(stream, format="PNG")
        except Exception as exc:
            raise TrellisError("Could not encode the supplied image.") from exc
        payload = stream.getvalue()
        filename = "reference.png"
    else:
        raise TrellisError("Image input must be a path, bytes, or a PIL image.")

    if payload.startswith(b"\x89PNG\r\n\x1a\n"):
        return payload, filename if filename.lower().endswith(".png") else "reference.png", "image/png"
    if payload.startswith(b"\xff\xd8\xff"):
        return payload, filename if filename.lower().endswith((".jpg", ".jpeg")) else "reference.jpg", "image/jpeg"
    raise TrellisError("Image content is not a valid PNG or JPEG file.")


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _validate_glb(path: Path) -> None:
    size = path.stat().st_size
    if size < 20:
        raise TrellisError("Downloaded GLB is empty or truncated.")
    with path.open("rb") as stream:
        header = stream.read(12)
        if len(header) != 12:
            raise TrellisError("Downloaded GLB has a truncated header.")
        magic, version, declared_length = struct.unpack("<4sII", header)
        if magic != b"glTF" or version != 2 or declared_length != size:
            raise TrellisError("Downloaded GLB has an invalid header or declared length.")
        offset = 12
        first_chunk = True
        while offset < size:
            chunk_header = stream.read(8)
            if len(chunk_header) != 8:
                raise TrellisError("Downloaded GLB has a truncated chunk header.")
            chunk_length, chunk_type = struct.unpack("<II", chunk_header)
            offset += 8
            if chunk_length == 0 or chunk_length % 4 or offset + chunk_length > size:
                raise TrellisError("Downloaded GLB has an invalid chunk length.")
            if first_chunk and chunk_type != 0x4E4F534A:
                raise TrellisError("Downloaded GLB does not begin with a JSON chunk.")
            stream.seek(chunk_length, os.SEEK_CUR)
            offset += chunk_length
            first_chunk = False
        if offset != size or first_chunk:
            raise TrellisError("Downloaded GLB has an invalid chunk structure.")


def _response_kind(response: requests.Response) -> str:
    """Classify JSON API responses, FRP pages and generic temporary failures."""
    content_type = response.headers.get("Content-Type", "").lower()
    if "json" in content_type and response.content:
        try:
            payload = response.json()
        except (ValueError, json.JSONDecodeError):
            return "malformed"
        return "json" if isinstance(payload, dict) else "malformed"
    if response.status_code == 404 and "text/html" in content_type:
        body = response.content[:4096].decode("utf-8", errors="replace").lower()
        if re.search(r"powered by\s*<a\b[^>]*>\s*frp\s*</a\s*>", body) and FRP_DIAGNOSTIC.lower() in body:
            return "frp"
    return "malformed"


def _close_response(response: Any) -> None:
    close = getattr(response, "close", None)
    if callable(close):
        close()


def _safe_detail(response: requests.Response) -> str:
    kind = _response_kind(response)
    content_type = response.headers.get("Content-Type", "unknown")[:80]
    if kind == "frp":
        return f"HTTP {response.status_code}, FRP reverse proxy HTML ({content_type})"
    return f"HTTP {response.status_code}, {content_type}; response was not valid TRELLIS JSON"


def _explicit_busy(response: requests.Response) -> bool:
    """Only retry a 503 when the service positively identifies queue pressure."""
    try:
        payload = response.json()
    except (ValueError, json.JSONDecodeError):
        payload = response.content[:512].decode("utf-8", errors="replace")
    if isinstance(payload, dict):
        detail = " ".join(str(payload.get(key, "")) for key in ("status", "error", "detail", "message"))
    else:
        detail = str(payload)
    documented_busy = detail.strip().casefold() == "this device is currently in use"
    return documented_busy or bool(re.search(r"\b(busy|queue(?:d|ue)?|overloaded|capacity)\b", detail, re.I))


def _retry_after(response: requests.Response, default: float) -> float:
    value = response.headers.get("Retry-After", "").strip()
    try:
        seconds = float(value)
    except ValueError:
        try:
            retry_at = parsedate_to_datetime(value)
            if retry_at.tzinfo is None:
                retry_at = retry_at.replace(tzinfo=timezone.utc)
            seconds = (retry_at - datetime.now(timezone.utc)).total_seconds()
        except (TypeError, ValueError, OverflowError):
            return default
    return max(0.0, seconds)


def _display_count(payload: dict[str, Any], key: str) -> int | None:
    value = payload.get(key)
    return value if type(value) is int and value >= 0 else None


def _validate_timings(timings: Any) -> None:
    if timings is None:
        return
    if not isinstance(timings, dict) or any(
        not isinstance(key, str)
        or isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        or value < 0
        for key, value in timings.items()
    ):
        raise TrellisError("Malformed timings in completed job response.")


class RemoteTrellisService:
    """Generation3DService-compatible adapter for the university hosted API."""

    name = "trellis-remote"

    def __init__(self) -> None:
        self.mode, self.pipeline_type = configured_mode()
        self.api_key = str(ENV_CONFIG.get("TRELLIS_API_KEY") or os.environ.get("TRELLIS_API_KEY", "")).strip()
        self.last_report: dict[str, Any] = {"provider": self.name, "assets": []}
        self._session = requests.Session()

    def reconstruct(self, images: Any, *, out_dir: str, asset_id: str = "asset", **opts: Any) -> str:
        image = images[0] if isinstance(images, (list, tuple)) else images
        return self.reconstruct_many({asset_id: image}, out_dir=out_dir, **opts)[asset_id]

    def reconstruct_many(
        self,
        items: dict[str, Any],
        *,
        out_dir: str,
        seed: int = 42,
        simplify: float = 0.95,
        decimation: int = 50000,
        texture_size: int = 1024,
        pipeline_type: str | None = None,
        chair_repair: bool = False,
        **opts: Any,
    ) -> dict[str, str]:
        if opts:
            raise TrellisError(f"Unsupported TRELLIS options: {', '.join(sorted(opts))}")
        if simplify != 0.95 or decimation != 50000 or texture_size != 1024:
            raise TrellisError("Remote export settings are controlled by the university service.")
        if pipeline_type is not None and pipeline_type != self.pipeline_type:
            raise TrellisError("pipeline_type conflicts with TRELLIS_MODE configuration.")
        if type(chair_repair) is not bool:
            raise TrellisError("chair_repair must be a boolean.")
        if chair_repair:
            raise TrellisError("Chair repair is temporarily unsupported in this PoC.")
        if type(seed) is not int:
            raise TrellisError("Seed must be an integer.")
        # Validate all inputs before any job can be submitted.
        prepared = [(_safe_asset_id(aid), *_image_bytes(image)) for aid, image in items.items()]
        out = Path(out_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        self.last_report = {
            "provider": self.name,
            "service_url": BASE_URL,
            "mode": self.mode,
            "pipeline_type": self.pipeline_type,
            "seed": seed,
            "wall_s": 0.0,
            "client_elapsed_s": 0.0,
            "cost_usd": None,
            "total_cost_usd": None,
            "assets": [],
        }
        batch_started = time.monotonic()
        print(f"[TRELLIS] Mode: {self.mode} ({self.pipeline_type})")
        results: dict[str, str] = {}
        for asset_id, image_data, filename, content_type in prepared:
            started = time.monotonic()
            configured_mode, configured_pipeline = self.mode, self.pipeline_type
            asset_seed = seed
            report: dict[str, Any] = {
                "asset_id": asset_id,
                "mode": self.mode,
                "pipeline_type": self.pipeline_type,
                "seed": asset_seed,
                "retry_counts": {"submit": 0, "status": 0, "download": 0},
                "cache_reused": False,
                "resumed": False,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "attempt_id": uuid.uuid4().hex,
                "configured_backend": str(ENV_CONFIG.get("TRELLIS_BACKEND") or os.environ.get("TRELLIS_BACKEND", "university")),
                "actual_backend": "university",
                "actual_cost_usd": None,
                "estimated_gpu_cost_usd": None,
                "pricing_basis": "unknown_university_pricing",
            }
            self.last_report["assets"].append(report)
            metadata: dict[str, Any] | None = None
            attempt_touched = False
            try:
                output = out / f"{asset_id}.glb"
                metadata_path = out / f"{asset_id}.trellis.json"
                image_hash = _sha256(image_data)
                metadata = self._read_metadata(metadata_path)
                if metadata and metadata.get("attempt_id") and metadata.get("status") in {
                    "submitting", "outcome_unknown", "queued", "running", "downloading", "interrupted"
                }:
                    report["attempt_id"] = metadata["attempt_id"]
                    report["started_at"] = metadata.get("started_at", report["started_at"])
                    report["run_id"] = metadata.get("run_id")
                    report["scan_id"] = metadata.get("scan_id")
                    report["stage_id"] = metadata.get("stage_id")
                if metadata and metadata.get("status") in {"lost", "failed", "submitting", "outcome_unknown"}:
                    state = metadata["status"]
                    reason = ("deliberate manual recovery is required" if state in {"lost", "failed"}
                              else "submission outcome is unknown; inspect the server before clearing metadata")
                    error_type = AmbiguousSubmissionError if state in {"submitting", "outcome_unknown"} else TrellisError
                    raise error_type(f"{asset_id}: previous job is {state}; {reason}.")
                if (
                    metadata
                    and metadata.get("chair_repair") is True
                    and metadata.get("status") in {"queued", "running", "downloading", "interrupted"}
                    and type(metadata.get("seed")) is int
                    and metadata["seed"] > asset_seed
                ):
                    raise TrellisError(
                        f"{asset_id}: legacy chair-repair job is pending; preserve {metadata_path.name} "
                        "and recover it deliberately before ordinary reconstruction."
                    )
                if self._cache_matches(metadata, output, image_hash, asset_seed):
                    report.update(
                        status="done",
                        cache_reused=True,
                        job_id=metadata.get("job_id"),
                        elapsed_s=round(time.monotonic() - started, 2),
                    )
                    report["record_id"] = f"cache:{asset_id}:{image_hash}:{asset_seed}:{self.mode}"
                    print(f"[TRELLIS] {asset_id}: matching existing result, skipped")
                    results[asset_id] = str(output)
                    self._update_elapsed(batch_started)
                    continue
                if not self.api_key:
                    raise TrellisError("TRELLIS_API_KEY is missing; configure it in the experiment .env file.")
                if metadata and metadata.get("status") in {"submitting", "outcome_unknown"}:
                    raise AmbiguousSubmissionError(
                        f"{asset_id}: previous submission outcome is unknown; inspect the server before clearing {metadata_path.name}."
                    )
                if metadata and metadata.get("status") == "lost":
                    raise TrellisError(
                        f"{asset_id}: previous job is lost; confirm it is unavailable before clearing {metadata_path.name}."
                    )
                if metadata and metadata.get("job_id") and metadata.get("status") in {"queued", "running", "downloading", "interrupted"} and not self._same_request(metadata, asset_id, image_hash, asset_seed):
                    raise TrellisError(
                        f"{asset_id}: a different request already has a pending job; resolve {metadata_path.name} before starting another job."
                    )
                if metadata and self._same_request(metadata, asset_id, image_hash, asset_seed) and metadata.get("status") in {
                    "submitting", "outcome_unknown", "queued", "running", "downloading", "interrupted", "lost", "failed"
                }:
                    if metadata.get("status") in {"lost", "failed"}:
                        raise TrellisError(
                            f"{asset_id}: previous job is {metadata['status']}; deliberate manual recovery is required."
                        )
                    job_id = metadata.get("job_id")
                    if not isinstance(job_id, str) or not JOB_ID_PATTERN.fullmatch(job_id):
                        raise TrellisError(f"{asset_id}: saved job metadata is invalid; refusing resubmission.")
                    report["resumed"] = True
                    attempt_touched = True
                    report["job_id"] = job_id
                    print(f"[TRELLIS] {asset_id}: resuming job {job_id}")
                else:
                    metadata = self._base_metadata(asset_id, image_hash, asset_seed)
                    attempt_touched = True
                    report["attempt_id"] = metadata["attempt_id"]
                    metadata.update(status="submitting", job_id=None)
                    _atomic_json(metadata_path, metadata)
                    print(f"[TRELLIS] {asset_id}: submitting reference image")
                    try:
                        job_id, submission = self._submit_job(
                            image_data, filename, content_type, asset_seed, report, started
                        )
                    except AmbiguousSubmissionError:
                        metadata["status"] = "outcome_unknown"
                        _atomic_json(metadata_path, metadata)
                        raise
                    metadata.update(submission, status="queued", job_id=job_id)
                    report["job_id"] = job_id
                    _atomic_json(metadata_path, metadata)
                    print(f"[TRELLIS] {asset_id}: job accepted")

                job_state = self._wait_for_job(job_id, report, started, metadata_path, metadata)
                if job_state.get("status") == "failed":
                    metadata.update(job_state, status="failed")
                    _atomic_json(metadata_path, metadata)
                    report["server_error"] = metadata.get("server_error")
                    raise TrellisError(f"{asset_id}: university TRELLIS job failed.")
                metadata.update(job_state, status="downloading")
                _atomic_json(metadata_path, metadata)
                print(f"[TRELLIS] {asset_id}: downloading result")
                glb_hash, byte_count = self._download_result(
                    job_id, output, report, started
                )
                metadata.update(
                    status="done",
                    glb_sha256=glb_hash,
                    glb_bytes=byte_count,
                    completed_at=time.time(),
                    elapsed_s=round(time.monotonic() - started, 2),
                    retry_counts=report["retry_counts"],
                )
                _atomic_json(metadata_path, metadata)
                report.update(status="done", elapsed_s=metadata["elapsed_s"], server_timings=metadata.get("timings"))
                results[asset_id] = str(output)
                timings = metadata.get("timings") or {}
                if timings:
                    print(
                        f"[TRELLIS] {asset_id}: generation={timings.get('generate_s', 'n/a')}s, "
                        f"export={timings.get('export_s', 'n/a')}s"
                    )
                print(f"[TRELLIS] {asset_id}: completed ({byte_count / (1024 * 1024):.1f} MiB)")
            except Exception as exc:
                report.update(status="failed", error=self._sanitized_error(exc), elapsed_s=round(time.monotonic() - started, 2))
                if isinstance(exc, UniversityUnavailableError):
                    report.update(status="rejected", charge_risk="none",
                                  preacceptance_failure=exc.category,
                                  actual_cost_status="not_submitted")
                self._update_elapsed(batch_started)
                legacy_repair_is_pending = (
                    metadata
                    and metadata.get("chair_repair") is True
                    and metadata.get("status") in {"queued", "running", "downloading", "interrupted"}
                    and type(metadata.get("seed")) is int
                    and metadata["seed"] > asset_seed
                )
                if attempt_touched and not legacy_repair_is_pending:
                    self._mark_failure(out / f"{asset_id}.trellis.json", report, exc)
                raise
            finally:
                report.setdefault("completed_at", datetime.now(timezone.utc).isoformat())
                report.setdefault("elapsed_s", round(time.monotonic() - started, 2))
                self._persist_usage(report)
                self.mode, self.pipeline_type = configured_mode, configured_pipeline
            self._update_elapsed(batch_started)
        return results

    def _update_elapsed(self, batch_started: float) -> None:
        elapsed = round(time.monotonic() - batch_started, 2)
        self.last_report["wall_s"] = elapsed
        self.last_report["client_elapsed_s"] = elapsed

    def _base_metadata(self, asset_id: str, image_hash: str, seed: int) -> dict[str, Any]:
        return {
            "provider": self.name,
            "service_url": BASE_URL,
            "asset_id": asset_id,
            "image_sha256": image_hash,
            "mode": self.mode,
            "pipeline_type": self.pipeline_type,
            "seed": seed,
            "timings": None,
            "cost_usd": None,
            "attempt_id": uuid.uuid4().hex,
            "run_id": os.environ.get("LR_RUN_ID"),
            "scan_id": os.environ.get("LITEREALITY_SCAN"),
            "stage_id": os.environ.get("LR_STAGE_ID", "reconstruct"),
        }

    @staticmethod
    def _persist_usage(report: dict[str, Any]) -> None:
        configured = ENV_CONFIG.get("TRELLIS_USAGE_LOG")
        path = str(configured if configured is not None else os.environ.get("TRELLIS_USAGE_LOG", "")).strip()
        if not path:
            return
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = EXPERIMENT_DIR / target
        target = target.resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        value = {
            "schema_version": 1,
            "record_id": report.get("record_id") or report.get("job_id") or report.get("attempt_id"),
            "attempt_id": report.get("attempt_id"),
            "run_id": report.get("run_id", os.environ.get("LR_RUN_ID")),
            "scan_id": report.get("scan_id", os.environ.get("LITEREALITY_SCAN")),
            "stage_id": report.get("stage_id", os.environ.get("LR_STAGE_ID", "reconstruct")),
            "asset_id": report.get("asset_id"),
            "configured_backend": report.get("configured_backend", "university"),
            "actual_backend": "university",
            "provider": "trellis-remote",
            "mode": report.get("mode"),
            "pipeline_type": report.get("pipeline_type"),
            "provider_job_id": report.get("job_id"),
            "started_at": report.get("started_at"),
            "completed_at": report.get("completed_at"),
            "client_elapsed_s": report.get("elapsed_s"),
            "remote_execution_s": report.get("server_timings"),
            "retry_counts": report.get("retry_counts"),
            "cache_reused": bool(report.get("cache_reused")),
            "resumed": bool(report.get("resumed")),
            "fallback_reason": report.get("fallback_reason"),
            "status": report.get("status", "failed"),
            "actual_cost_usd": None,
            "actual_cost_status": report.get("actual_cost_status", "unknown"),
            "charge_risk": report.get("charge_risk", "unknown"),
            "estimated_gpu_cost_usd": None,
            "pricing_basis": "not_submitted" if report.get("charge_risk") == "none" else "unknown_university_pricing",
            "error": report.get("error"),
        }
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            # Append one self-contained lifecycle snapshot. Readers collapse repeated
            # stable job IDs, avoiding read/replace races between concurrent processes.
            with target.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps(value, sort_keys=True) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
        except (OSError, ValueError) as exc:
            import warnings
            warnings.warn(f"TRELLIS usage record could not be persisted at {target}: {exc}", RuntimeWarning)

    @staticmethod
    def _read_metadata(path: Path) -> dict[str, Any] | None:
        if path.is_symlink():
            raise TrellisError(f"Refusing symbolic-link metadata file: {path.name}.")
        if not path.exists():
            return None
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise TrellisError(f"Metadata file {path.name} is unreadable; inspect or clear it deliberately.") from exc
        if not isinstance(value, dict):
            raise TrellisError(f"Metadata file {path.name} has an invalid structure; inspect or clear it deliberately.")
        return value

    def _same_request(self, metadata: dict[str, Any], asset_id: str, image_hash: str, seed: int) -> bool:
        return (
            metadata.get("provider") == self.name
            and metadata.get("service_url", BASE_URL) == BASE_URL
            and metadata.get("asset_id") == asset_id
            and metadata.get("image_sha256") == image_hash
            and metadata.get("seed") == seed
            and metadata.get("mode") == self.mode
            and metadata.get("pipeline_type") == self.pipeline_type
        )

    def _cache_matches(self, metadata: dict[str, Any] | None, output: Path, image_hash: str, seed: int) -> bool:
        if not metadata or metadata.get("status") != "done" or metadata.get("mode") != self.mode:
            return False
        if not self._same_request(metadata, output.stem, image_hash, seed) or output.is_symlink() or not output.is_file():
            return False
        try:
            _validate_glb(output)
            return _sha256_file(output) == metadata.get("glb_sha256")
        except (OSError, TrellisError):
            return False

    def _session_request(self, method: str, url: str, *, timeout: float, **kwargs: Any) -> requests.Response:
        try:
            response = self._session.request(
                method,
                url,
                headers={"X-API-Key": self.api_key},
                timeout=timeout,
                allow_redirects=False,
                **kwargs,
            )
        except requests.RequestException:
            raise
        return response

    def _submit_job(self, image: bytes, filename: str, content_type: str, seed: int, report: dict[str, Any], started: float) -> tuple[str, dict[str, Any]]:
        if not self.api_key:
            raise TrellisError("TRELLIS_API_KEY is missing; configure it in the experiment .env file.")
        deadline = started + MAX_ASSET_SECONDS
        for attempt in range(1, MAX_SUBMIT_ATTEMPTS + 1):
            report["retry_counts"]["submit"] = attempt - 1
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TrellisError("Asset deadline expired before job submission.")
            try:
                response = self._session_request(
                    "POST",
                    f"{BASE_URL}/v1/jobs",
                    timeout=min(SUBMIT_TIMEOUT_SECONDS, remaining),
                    files={"image": (filename, image, content_type)},
                    data={"pipeline_type": self.pipeline_type, "seed": str(seed)},
                )
            except requests.RequestException as exc:
                raise AmbiguousSubmissionError("Submission outcome is unknown after a network failure.") from exc
            kind = _response_kind(response)
            _close_response(response)
            if kind == "frp":
                # This verified reverse-proxy 404 means the API never received the job.
                # Preserve university-only retry behavior; auto can safely fall back.
                configured_backend = str(ENV_CONFIG.get("TRELLIS_BACKEND") or os.environ.get("TRELLIS_BACKEND", "university")).strip().lower()
                if configured_backend == "auto":
                    raise UniversityUnavailableError("verified_frp_reverse_proxy_outage")
                if attempt < MAX_SUBMIT_ATTEMPTS:
                    delay = min(_retry_after(response, BUSY_RETRY_DELAY_SECONDS), deadline - time.monotonic())
                    time.sleep(max(0, delay))
                    continue
                raise AmbiguousSubmissionError("Submission outcome is unknown; university TRELLIS reverse proxy remained unavailable.")
            if response.status_code == 429 or (response.status_code == 503 and _explicit_busy(response)):
                if attempt < MAX_SUBMIT_ATTEMPTS:
                    delay = min(_retry_after(response, BUSY_RETRY_DELAY_SECONDS), deadline - time.monotonic())
                    print(f"[TRELLIS] {report['asset_id']}: service busy (HTTP {response.status_code}); retrying in {delay:.0f}s")
                    time.sleep(max(0, delay))
                    continue
                raise TrellisError(f"University TRELLIS remained busy after {MAX_SUBMIT_ATTEMPTS} submission attempts (HTTP {response.status_code}).")
            if response.status_code in {401, 403}:
                raise TrellisError(f"University TRELLIS rejected authentication (HTTP {response.status_code}).")
            if response.status_code == 404 and kind == "malformed":
                raise AmbiguousSubmissionError(_safe_detail(response))
            if response.status_code == 202 and kind != "json":
                raise AmbiguousSubmissionError(
                    f"Malformed accepted-job response; submission outcome is unknown. {_safe_detail(response)}"
                )
            if 400 <= response.status_code < 500:
                raise TrellisError(_safe_detail(response))
            if response.status_code >= 500 or response.status_code >= 300 or kind != "json":
                raise AmbiguousSubmissionError(_safe_detail(response))
            if response.status_code != 202:
                raise AmbiguousSubmissionError(f"Unexpected successful submission status HTTP {response.status_code}; outcome is unknown.")
            payload = response.json()
            job_id = payload.get("id")
            if not isinstance(job_id, str) or not JOB_ID_PATTERN.fullmatch(job_id):
                raise AmbiguousSubmissionError("Malformed accepted-job response; submission outcome is unknown.")
            # The accepted ID is the recovery anchor. Optional display fields never
            # prevent the caller from persisting it before polling begins.
            status = payload.get("status")
            return job_id, {
                "submission_status": status if isinstance(status, str) and status in JOB_STATES else "queued",
                "position": _display_count(payload, "position"),
                "waiting": _display_count(payload, "waiting"),
            }
        raise TrellisError("Submission attempt limit reached.")

    def _get_json(self, url: str, *, operation: str, report: dict[str, Any], deadline: float) -> tuple[dict[str, Any] | None, requests.Response | None, str | None]:
        delay_index = 0
        attempt = 0
        saw_proxy_outage = False
        while True:
            attempt += 1
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TrellisError(f"Asset deadline expired during {operation}.")
            try:
                response = self._session_request("GET", url, timeout=min(STATUS_TIMEOUT_SECONDS, remaining))
            except requests.RequestException:
                response = None
                kind = "network"
            else:
                kind = _response_kind(response)
                _close_response(response)
                if response.status_code in {401, 403}:
                    raise TrellisError(f"University TRELLIS rejected authentication during {operation} (HTTP {response.status_code}).")
                if response.status_code == 404 and kind == "json":
                    payload = response.json()
                    return payload, response, "application_404"
                if response.status_code == 404 and kind == "malformed":
                    kind = "temporary"
                if response.status_code == 429 or response.status_code >= 500:
                    kind = "temporary"
                elif response.status_code >= 400 and kind != "frp" and not (response.status_code == 404 and kind == "temporary"):
                    raise TrellisError(_safe_detail(response))
                elif response.status_code == 200 and kind != "json":
                    kind = "malformed"
                elif kind == "json" and response.status_code < 300:
                    if saw_proxy_outage:
                        print(f"[TRELLIS] {report['asset_id']}: service reachable again")
                    return response.json(), response, None
            if attempt >= MAX_GET_ATTEMPTS and kind != "frp":
                report["retry_counts"][operation] = attempt - 1
                raise TrellisError(f"{operation} failed after {MAX_GET_ATTEMPTS} GET attempts.")
            report["retry_counts"][operation] = attempt
            if kind == "frp":
                saw_proxy_outage = True
                delay = _retry_after(response, FRP_RETRY_SECONDS) if response is not None else FRP_RETRY_SECONDS
            elif response is not None and (response.status_code == 429 or response.status_code >= 500):
                delay = _retry_after(response, GET_BACKOFF_SECONDS[min(delay_index, 1)])
            else:
                delay = GET_BACKOFF_SECONDS[min(delay_index, 1)]
            delay_index += 1
            delay = min(delay, max(0, deadline - time.monotonic()))
            if kind == "frp":
                print(f"[TRELLIS] {report['asset_id']}: FRP proxy unavailable (HTTP 404)")
                print(f"[TRELLIS] {report['asset_id']}: retaining existing job ID")
            print(f"[TRELLIS] {report['asset_id']}: retrying {operation} request in {delay:.0f}s")
            time.sleep(delay)
        raise TrellisError(f"{operation} failed.")

    def _wait_for_job(self, job_id: str, report: dict[str, Any], started: float, metadata_path: Path, metadata: dict[str, Any]) -> dict[str, Any]:
        deadline = min(started + MAX_ASSET_SECONDS, time.monotonic() + MAX_POLL_SECONDS)
        while True:
            payload, response, problem = self._get_json(
                f"{BASE_URL}/v1/jobs/{job_id}", operation="status", report=report, deadline=deadline
            )
            if problem == "application_404":
                metadata.update(status="lost", lost_reason="API reports job not found")
                _atomic_json(metadata_path, metadata)
                raise LostJobError(f"Job {job_id} is missing or expired; manual recovery is required.")
            if payload is None or not isinstance(payload.get("status"), str) or payload["status"] not in JOB_STATES:
                raise TrellisError("Malformed job status response; expected queued, running, done or failed.")
            state = payload["status"]
            if state == "failed":
                return {"status": "failed", "server_error": self._redact(payload.get("error", "inference failed"))[:240]}
            if state == "done":
                timings = payload.get("timings")
                try:
                    _validate_timings(timings)
                except TrellisError:
                    timings = None
                print(f"[TRELLIS] {metadata['asset_id']}: done")
                return {"status": "done", "timings": timings, "position": _display_count(payload, "position")}
            position = _display_count(payload, "position")
            waiting = _display_count(payload, "waiting")
            metadata.update(status=state, position=position, waiting=waiting)
            _atomic_json(metadata_path, metadata)
            print(f"[TRELLIS] {metadata['asset_id']}: {state}" + (f" (position {position})" if position is not None else ""))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TrellisError(f"Job {job_id} exceeded the bounded polling deadline; it can be resumed later.")
            time.sleep(min(POLL_INTERVAL_SECONDS, remaining))

    def _download_result(self, job_id: str, output: Path, report: dict[str, Any], started: float) -> tuple[str, int]:
        deadline = started + MAX_ASSET_SECONDS
        url = f"{BASE_URL}/v1/jobs/{job_id}/result.glb"
        attempt = 0
        saw_proxy_outage = False
        while True:
            attempt += 1
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TrellisError("Asset deadline expired during result download.")
            part = output.with_name(output.name + ".part")
            response = None
            try:
                response = self._session_request(
                    "GET", url, timeout=min(DOWNLOAD_TIMEOUT_SECONDS, remaining), stream=True
                )
                kind = _response_kind(response) if response.status_code != 200 else "binary"
                if response.status_code == 404 and kind == "json":
                    raise LostJobError(f"Job {job_id} is missing or expired during download.")
                if response.status_code == 404 and kind == "malformed":
                    kind = "temporary"
                if response.status_code in {401, 403}:
                    raise TrellisError(f"University TRELLIS rejected authentication during download (HTTP {response.status_code}).")
                if response.status_code >= 400 and kind != "frp" and not (response.status_code == 404 and kind == "temporary"):
                    if response.status_code != 429 and response.status_code < 500:
                        raise TrellisError(_safe_detail(response))
                    kind = "temporary"
                if response.status_code == 200:
                    # A predictable part filename is part of the on-disk recovery contract;
                    # remove stale symlinks before opening it for writing.
                    part.unlink(missing_ok=True)
                    with part.open("wb") as stream:
                        for chunk in response.iter_content(chunk_size=1024 * 1024):
                            if time.monotonic() >= deadline:
                                raise TrellisError("Asset deadline expired during result download.")
                            if chunk:
                                stream.write(chunk)
                        if time.monotonic() >= deadline:
                            raise TrellisError("Asset deadline expired during result download.")
                    _validate_glb(part)
                    digest = _sha256_file(part)
                    byte_count = part.stat().st_size
                    os.replace(part, output)
                    if saw_proxy_outage:
                        print(f"[TRELLIS] {report['asset_id']}: service reachable again")
                    report["retry_counts"]["download"] = attempt - 1
                    return digest, byte_count
                kind = "frp" if kind == "frp" else "temporary"
            except LostJobError:
                raise
            except TrellisError as exc:
                part.unlink(missing_ok=True)
                if str(exc).startswith("Downloaded GLB"):
                    kind = "invalid_glb"
                else:
                    raise
            except requests.RequestException:
                kind = "network"
            except OSError:
                kind = "temporary"
            finally:
                if response is not None:
                    _close_response(response)
                if part.exists():
                    part.unlink(missing_ok=True)
            if attempt >= MAX_GET_ATTEMPTS and kind != "frp":
                report["retry_counts"]["download"] = attempt - 1
                raise TrellisError(f"Result download failed after {MAX_GET_ATTEMPTS} GET attempts.")
            report["retry_counts"]["download"] = attempt
            if kind == "frp":
                saw_proxy_outage = True
                print(f"[TRELLIS] {report['asset_id']}: FRP proxy unavailable (HTTP 404)")
                print(f"[TRELLIS] {report['asset_id']}: retaining existing job ID {job_id}")
            delay = (
                _retry_after(response, FRP_RETRY_SECONDS)
                if kind == "frp" and response is not None
                else (
                    _retry_after(response, GET_BACKOFF_SECONDS[min(attempt - 1, 1)])
                    if response is not None
                    and (response.status_code == 429 or response.status_code >= 500)
                    else (FRP_RETRY_SECONDS if kind == "frp" else GET_BACKOFF_SECONDS[min(attempt - 1, 1)])
                )
            )
            delay = min(delay, max(0, deadline - time.monotonic()))
            print(f"[TRELLIS] {report['asset_id']}: retrying download of job {job_id} in {delay:.0f}s")
            time.sleep(delay)

    def _redact(self, value: Any) -> str:
        message = str(value)
        if self.api_key:
            message = message.replace(self.api_key, "[REDACTED]")
        message = re.sub(r"(?i)\b(Bearer|Basic)\s+[^\s,;\"']+", r"\1 [REDACTED]", message)
        message = re.sub(
            r"(?i)(x-api-key|api[\s_-]?key|token|password|secret|credential)(\s*[=:]\s*)[^\s,;\"']+",
            r"\1\2[REDACTED]",
            message,
        )
        return message

    def _sanitized_error(self, exc: Exception) -> str:
        return self._redact(exc)[:400]

    def _mark_failure(self, metadata_path: Path, report: dict[str, Any], exc: Exception) -> None:
        try:
            metadata = self._read_metadata(metadata_path)
        except TrellisError:
            return
        if metadata is None:
            return
        if isinstance(exc, AmbiguousSubmissionError):
            metadata["status"] = "outcome_unknown"
        elif isinstance(exc, LostJobError):
            metadata["status"] = "lost"
        elif metadata.get("status") == "submitting" and not metadata.get("job_id"):
            # The request failed explicitly before a job ID was issued (for example 429,
            # 503, or authentication rejection), so a later run may safely try again.
            metadata["status"] = "rejected"
        elif metadata.get("status") not in {"failed", "lost", "outcome_unknown"}:
            metadata["status"] = "interrupted" if metadata.get("job_id") else "failed"
        metadata["last_error"] = report["error"]
        metadata["last_attempt"] = time.time()
        metadata["retry_counts"] = report.get("retry_counts")
        _atomic_json(metadata_path, metadata)
