"""Reference-image client for the separate image stage (issue #29). Standard library only.

Calls OpenRouter's Images API (`POST /api/v1/images`) with the existing OpenRouter key
(`OPENROUTER_API_KEY`). Every attempt is
written as a request record (`records.py`).

Bounded behaviour:
  * retries: at most `max_retries` per model, only for 429/5xx/timeouts, with backoff that honours
    `Retry-After`; 4xx errors other than 429 are not retried
  * model selection: only the configured FLUX model is accepted; no model fallbacks are allowed
  * budget: before each attempt, `spent + estimate > budget_usd` refuses the attempt
    (status "skipped_budget"); a success without a provider cost is returned, but the client then
    refuses every further request (`blocked`), because the budget can no longer be enforced
  * cancellation: `cancel` (threading.Event) is checked before every attempt and every backoff

The HTTP call goes through `transport`, so tests can inject a fake without network access.
"""

from __future__ import annotations

import base64
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from contextlib import closing
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Callable

from records import RecordLog, RequestRecord, RunContext, SCHEMA, new_id, redact, utc_now

IMAGES_URL = "https://openrouter.ai/api/v1/images"
PRICING_SOURCE = "OpenRouter usage.cost in the Images API response"
KEY_ENV = "OPENROUTER_API_KEY"

# Upper estimate per request (USD) for the pre-attempt budget check, measured 2026-12-01.
EST_USD = {
    "black-forest-labs/flux-3-image-klein": 0.009,
}
FLUX_MODEL = "black-forest-labs/flux-3-image-klein"
DEFAULT_EST_USD = 0.05
RETRY_STATUSES = {429, 500, 502, 503, 504, 524, 529}

# transport(url, body, key, timeout) -> (http_status, headers_lowercase, json_or_text)
Transport = Callable[[str, dict, str, float], tuple[int, dict, object]]


class ImageStageError(RuntimeError):
    pass


class MissingCredentials(ImageStageError):
    pass


class BudgetExceeded(ImageStageError):
    pass


class Cancelled(ImageStageError):
    pass


@dataclass(frozen=True)
class ImageBudgetLedger:
    """Keep ambiguous attempts at their reserved cost, even after process exit."""

    path: Path

    def reserve(self, request_id, attempt, ctx, model, estimate, limit):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS image_attempts (
                request_id TEXT, attempt INTEGER, run_id TEXT, asset TEXT, model TEXT,
                estimate_usd REAL NOT NULL, actual_usd REAL,
                PRIMARY KEY (request_id, attempt))""")
            spent = db.execute(
                "SELECT COALESCE(SUM(COALESCE(actual_usd, estimate_usd)), 0) FROM image_attempts"
            ).fetchone()[0]
            if spent + estimate > limit:
                raise BudgetExceeded(f"{request_id}: shared image budget of {limit} USD exhausted")
            db.execute("INSERT INTO image_attempts VALUES (?, ?, ?, ?, ?, ?, NULL)",
                       (request_id, attempt, ctx.run_id, ctx.object_name, model, estimate))

    def settle(self, request_id, attempt, actual):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE image_attempts SET actual_usd = ? WHERE request_id = ? AND attempt = ?",
                       (actual, request_id, attempt))


def urllib_transport(url: str, body: dict, key: str, timeout: float) -> tuple[int, dict, object]:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST")
    req.add_header("Authorization", f"Bearer {key}")
    req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, headers, raw = resp.status, resp.headers, resp.read().decode()
    except urllib.error.HTTPError as e:
        status, headers, raw = e.code, e.headers, e.read().decode(errors="replace")
    hdrs = {k.lower(): v for k, v in (headers.items() if headers else [])}
    try:
        return status, hdrs, json.loads(raw)
    except json.JSONDecodeError:
        return status, hdrs, raw


def load_key(env_file: str | Path | None = None) -> str:
    """Read the existing experiment key without requiring a second key or env file."""
    key = os.environ.get(KEY_ENV, "").strip()
    if env_file is None:
        env_file = Path(__file__).resolve().parents[1] / ".env"
    if not key and env_file and Path(env_file).is_file():
        for line in Path(env_file).read_text(encoding="utf-8").splitlines():
            if line.startswith(KEY_ENV + "="):
                key = line.split("=", 1)[1].strip()
    if not key:
        raise MissingCredentials(f"{KEY_ENV} is not set (environment or {env_file})")
    return key


def as_png(image_bytes: bytes) -> bytes:
    """Decode an evidence image and return actual PNG bytes for the Images API contract."""
    from PIL import Image

    with Image.open(BytesIO(image_bytes)) as image:
        image.load()
        out = BytesIO()
        image.convert("RGBA" if "A" in image.getbands() else "RGB").save(out, format="PNG")
        return out.getvalue()


@dataclass
class ImageResult:
    request_id: str
    png: bytes | None
    model: str | None
    media_type: str | None
    attempts: int
    cost_usd: float | None
    records: list[RequestRecord] = field(default_factory=list)
    cost_unknown: bool = False


@dataclass
class ImageClient:
    key: str
    log: RecordLog
    budget_usd: float
    transport: Transport = urllib_transport
    max_retries: int = 1
    timeout_s: float = 300.0
    backoff_s: float = 2.0
    sleep: Callable[[float], None] = time.sleep
    spent_usd: float = 0.0
    _reserved_usd: float = 0.0
    blocked: str | None = None  # set once a cost is unknown; every later request is refused
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _requests: threading.BoundedSemaphore = field(default_factory=lambda: threading.BoundedSemaphore(2), repr=False)

    def generate(self, ctx: RunContext, prompt: str, reference_png: bytes, models: list[str], *,
                 role: str = "reference-image", resolution: str = "1K", aspect_ratio: str = "1:1",
                 cancel: threading.Event | None = None) -> ImageResult:
        """One logical request: try each model (with bounded retries) until one returns an image."""
        with self._requests:
            return self._generate(ctx, prompt, reference_png, models, role=role, resolution=resolution,
                                  aspect_ratio=aspect_ratio, cancel=cancel)

    def _generate(self, ctx: RunContext, prompt: str, reference_png: bytes, models: list[str], *,
                  role: str, resolution: str, aspect_ratio: str, cancel: threading.Event | None):
        if not models:
            raise ValueError("models must not be empty")
        if models != [FLUX_MODEL]:
            raise ValueError(f"reference generation is pinned to {FLUX_MODEL}; alternatives are disabled")
        request_id = new_id("req")
        body_base = {"prompt": prompt, "n": 1, "resolution": resolution, "aspect_ratio": aspect_ratio,
                     "response_format": "b64_json", "session_id": ctx.session_id or ctx.run_id,
                     "input_references": [{"type": "image_url", "image_url": {
                         "url": "data:image/png;base64," + base64.b64encode(reference_png).decode()}}]}
        result = ImageResult(request_id, None, None, None, 0, None)
        attempt = 0
        last_error = None
        ledger_path = os.environ.get("LR_IMAGE_BUDGET_LEDGER")
        ledger = ImageBudgetLedger(Path(ledger_path)) if ledger_path else None
        for m_index, model in enumerate(models):
            for try_no in range(self.max_retries + 1):
                if cancel is not None and cancel.is_set():
                    self._skip(ctx, result, request_id, attempt + 1, m_index > 0, role, model, "cancelled", "cancelled before attempt")
                    raise Cancelled(f"{request_id} cancelled")
                estimate = EST_USD.get(model, DEFAULT_EST_USD)
                if self.blocked:
                    self._skip(ctx, result, request_id, attempt + 1, m_index > 0, role, model, "skipped_budget", self.blocked)
                    raise BudgetExceeded(f"{request_id}: {self.blocked}")
                with self._lock:
                    over = self.spent_usd + self._reserved_usd + estimate > self.budget_usd
                    if not over:
                        self._reserved_usd += estimate
                if over:
                    self._skip(ctx, result, request_id, attempt + 1, m_index > 0, role, model, "skipped_budget",
                               "shared image budget exhausted or reserved by an in-flight request")
                    raise BudgetExceeded(f"{request_id}: budget {self.budget_usd} USD would be exceeded")
                attempt += 1
                try:
                    if ledger:
                        # Published flat image pricing reaches $0.036 at 4K.
                        # Reserve $0.05 for any resolution until actual cost is known.
                        ledger.reserve(request_id, attempt, ctx, model, DEFAULT_EST_USD, self.budget_usd)
                    rec, png, media, retry_after, retryable = self._attempt(
                        ctx, request_id, attempt, m_index > 0, role, model, {**body_base, "model": model})
                    if ledger and rec.cost_status == "known":
                        ledger.settle(request_id, attempt, rec.cost_usd)
                        if rec.cost_usd > DEFAULT_EST_USD:
                            self.blocked = f"charge for {request_id} exceeded the configured reservation"
                except BudgetExceeded as exc:
                    with self._lock:
                        self._reserved_usd -= estimate
                    self._skip(ctx, result, request_id, attempt, m_index > 0, role, model, "skipped_budget", str(exc))
                    raise
                except BaseException:
                    with self._lock:
                        self._reserved_usd -= estimate
                    raise
                with self._lock:
                    self._reserved_usd -= estimate
                    if rec.cost_status == "known":
                        self.spent_usd += rec.cost_usd or 0.0
                result.records.append(rec)
                result.attempts = attempt
                self.log.append(rec)
                if rec.cost_status == "known":
                    result.cost_usd = (result.cost_usd or 0.0) + (rec.cost_usd or 0.0)
                if rec.status == "ok":
                    result.png, result.model, result.media_type = png, model, media
                    if rec.cost_status == "unknown":
                        result.cost_unknown = True
                        self.blocked = f"provider returned no cost for {request_id}; budget cannot be enforced"
                    return result
                last_error = rec.error
                if not retryable or try_no == self.max_retries:
                    break
                wait = retry_after if retry_after is not None else self.backoff_s * (2 ** try_no)
                if cancel is not None and cancel.wait(wait):
                    raise Cancelled(f"{request_id} cancelled during backoff")
                if cancel is None:
                    self.sleep(wait)
        raise ImageStageError(f"{request_id}: all models failed; last error: {last_error}")

    # -- internals -----------------------------------------------------------------------------

    def _attempt(self, ctx, request_id, attempt, is_fallback, role, model, body):
        started, t0 = utc_now(), time.monotonic()
        try:
            status, headers, data = self.transport(IMAGES_URL, body, self.key, self.timeout_s)
        except Exception as e:  # noqa: BLE001 - network error / timeout -> retryable attempt
            rec = self._record(ctx, request_id, attempt, is_fallback, role, model, started, t0, "error", None,
                               {}, None, 0, f"{type(e).__name__}: {e}")
            return rec, None, None, None, True
        retry_after = None
        ra = headers.get("retry-after") if isinstance(headers, dict) else None
        if ra:
            try:
                retry_after = float(ra)
            except ValueError:
                retry_after = None
        if status != 200 or not isinstance(data, dict):
            err = data.get("error", data) if isinstance(data, dict) else data
            msg = err.get("message", err) if isinstance(err, dict) else err
            rec = self._record(ctx, request_id, attempt, is_fallback, role, model, started, t0, "error", status,
                               {}, None, 0, f"HTTP {status}: {msg}")
            return rec, None, None, retry_after, status in RETRY_STATUSES
        items = data.get("data") or []
        first = items[0] if items else {}
        b64 = first.get("b64_json") if isinstance(first, dict) else None
        usage = data.get("usage") or {}
        if not b64:
            rec = self._record(ctx, request_id, attempt, is_fallback, role, model, started, t0, "error", status,
                               usage, data.get("provider"), 0, "HTTP 200 without image data")
            return rec, None, None, None, False
        rec = self._record(ctx, request_id, attempt, is_fallback, role, model, started, t0, "ok", status,
                           usage, data.get("provider"), len(items), None)
        try:
            raw = base64.b64decode(b64, validate=True)
            from io import BytesIO
            from PIL import Image
            with Image.open(BytesIO(raw)) as image:
                image.verify()
            with Image.open(BytesIO(raw)) as image:
                image = image.convert("RGBA" if "A" in image.getbands() else "RGB")
                out = BytesIO()
                image.save(out, format="PNG")
                png = out.getvalue()
        except Exception as e:  # noqa: BLE001 - malformed/unsupported image data is an API error
            rec = self._record(ctx, request_id, attempt, is_fallback, role, model, started, t0, "error", status,
                               usage, data.get("provider"), 0, f"invalid generated image: {type(e).__name__}")
            return rec, None, None, None, False
        return rec, png, "image/png", None, False

    def _record(self, ctx, request_id, attempt, is_fallback, role, model, started, t0, status, http_status,
                usage, provider, images, error) -> RequestRecord:
        cost = usage.get("cost") if isinstance(usage, dict) else None
        if isinstance(cost, (int, float)):
            cost_status, cost_kind = "known", "billed"
        elif status == "error" and http_status is not None and http_status != 200:
            # OpenRouter: failed generations are not billed (docs, Images API). Recorded as such,
            # not as a known 0.
            cost_status, cost_kind, cost = "not_billed", "none", None
        else:
            cost_status, cost_kind, cost = "unknown", "none", None
        details_in = (usage.get("prompt_tokens_details") or {}) if isinstance(usage, dict) else {}
        details_out = (usage.get("completion_tokens_details") or {}) if isinstance(usage, dict) else {}
        return RequestRecord(
            schema=SCHEMA, run_id=ctx.run_id, session_id=ctx.session_id, stage=ctx.stage, role=role,
            scan_id=ctx.scan_id, object_name=ctx.object_name, request_id=request_id,
            attempt_id=new_id("att"), attempt=attempt, is_fallback=is_fallback, alias=role,
            provider=provider, model=model, endpoint="openrouter:/api/v1/images",
            started_utc=started, finished_utc=utc_now(), duration_s=round(time.monotonic() - t0, 3),
            status=status, http_status=http_status,
            input_tokens=usage.get("prompt_tokens") if isinstance(usage, dict) else None,
            output_tokens=usage.get("completion_tokens") if isinstance(usage, dict) else None,
            cached_tokens=details_in.get("cached_tokens"), image_tokens=details_out.get("image_tokens"),
            images_generated=images, cost_usd=cost, cost_kind=cost_kind, cost_status=cost_status,
            pricing_source=PRICING_SOURCE if cost_status == "known" else None,
            pricing_date=utc_now()[:10] if cost_status == "known" else None,
            error=redact(error))

    def _skip(self, ctx, result, request_id, attempt, is_fallback, role, model, status, reason):
        now = utc_now()
        rec = RequestRecord(
            schema=SCHEMA, run_id=ctx.run_id, session_id=ctx.session_id, stage=ctx.stage, role=role,
            scan_id=ctx.scan_id, object_name=ctx.object_name, request_id=request_id, attempt_id=new_id("att"),
            attempt=attempt, is_fallback=is_fallback, alias=role, provider=None, model=model,
            endpoint="openrouter:/api/v1/images", started_utc=now, finished_utc=now, duration_s=0.0,
            status=status, http_status=None, input_tokens=None, output_tokens=None, cached_tokens=None,
            image_tokens=None, images_generated=0, cost_usd=None, cost_kind="none", cost_status="not_billed",
            pricing_source=None, pricing_date=None, error=redact(reason))
        result.records.append(rec)
        self.log.append(rec)
