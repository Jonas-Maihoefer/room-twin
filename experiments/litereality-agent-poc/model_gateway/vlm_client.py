"""Provider-neutral vision-language calls through the LiteLLM gateway (issue #29). Stdlib only.

Replaces the direct Claude SDK/CLI calls in upstream's non-agentic VLM paths (classify,
chair-judge, completeness). The caller passes text and image paths in order; the request goes to
the gateway's OpenAI-compatible `/v1/chat/completions` with the scoped virtual key, under the role
alias (`classify`, `chair-judge`, `completeness`, `critic`). Model choice, gateway retries and
fallbacks live in `litellm_config.yaml`; this client sends each call once and records it.

Configuration (environment first, then the gateway folder's `.env.client`):
    LITELLM_BASE_URL       default http://127.0.0.1:4000
    LITELLM_VIRTUAL_KEY    scoped virtual key (gateway_admin.py create-key)
    LR_REQUEST_RECORDS     JSONL file for request records (default ~/litereality-out/request_records.jsonl)
    LR_RUN_ID / LR_SESSION_ID   correlate records with a pipeline run (default: one id per process)

Errors raise `VLMError` with a redacted message, so upstream's own retry/fallback logic around
the call keeps working unchanged. The text returned is the model's reply, nothing parsed here.
"""

from __future__ import annotations

import base64
import datetime as dt
import email.utils
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable, Iterable

from records import RecordLog, RequestRecord, RunContext, SCHEMA, new_id, redact, utc_now

HERE = Path(__file__).resolve().parent
ENDPOINT = "/v1/chat/completions"
MODEL_BY_ROLE = {
    "coding": "gwdg/deepseek-v4-flash-0731",
    "author": "gwdg/deepseek-v4-flash-0731",
    "materials": "gwdg/deepseek-v4-flash-0731",
    "refine": "gwdg/deepseek-v4-flash-0731",
    "procedural": "gwdg/deepseek-v4-flash-0731",
    "critic": "hessian.ai/Qwen3.8-27B",
    "classify": "hessian.ai/Qwen3.8-27B",
    "chair-judge": "hessian.ai/Qwen3.8-27B",
    "completeness": "hessian.ai/Qwen3.8-27B",
    "vision": "hessian.ai/Qwen3.8-27B",
    "vision-multi": "hessian.ai/Qwen3.8-27B",
}
_TEXT_ROLES = {"critic", "classify", "chair-judge", "completeness", "vision"}
_REQUEST_SLOTS = threading.BoundedSemaphore(3)
_PACE_LOCK = threading.Lock()
_LAST_REQUEST_STARTED = 0.0
_PROCESS_RUN_ID = new_id("run")

# transport(url, body, key, timeout) -> (http_status, headers_lowercase, json_or_text)
Transport = Callable[[str, dict, str, float], tuple[int, dict, object]]


class VLMError(RuntimeError):
    pass


def _read_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def settings() -> tuple[str, str]:
    file_vals = _read_env_file(HERE / ".env.client")
    base = os.environ.get("LITELLM_BASE_URL") or file_vals.get("LITELLM_BASE_URL") or "http://127.0.0.1:4000"
    key = os.environ.get("LITELLM_VIRTUAL_KEY") or file_vals.get("LITELLM_VIRTUAL_KEY") or ""
    if not key:
        raise VLMError("LITELLM_VIRTUAL_KEY is not set (environment or model_gateway/.env.client); "
                       "create one with `python gateway_admin.py create-key`")
    return base.rstrip("/"), key


def default_log() -> RecordLog:
    path = os.environ.get("LR_REQUEST_RECORDS") or str(Path.home() / "litereality-out" / "request_records.jsonl")
    return RecordLog(path)


def default_context(stage: str = "vlm", object_name: str | None = None) -> RunContext:
    run_id = os.environ.get("LR_RUN_ID") or _PROCESS_RUN_ID
    return RunContext(run_id=run_id, session_id=os.environ.get("LR_SESSION_ID") or run_id, stage=stage,
                      scan_id=os.environ.get("LR_SCAN_ID"), object_name=object_name)


def image_part(path: Path) -> dict:
    path = Path(path)
    try:
        from PIL import Image
        with Image.open(path) as image:
            mime = Image.MIME.get(image.format)
            image.verify()
    except Exception as exc:
        raise ValueError(f"invalid image input {path.name}: {type(exc).__name__}") from None
    if mime not in {"image/png", "image/jpeg", "image/webp"}:
        raise ValueError(f"unsupported image format for {path.name}: {mime or 'unknown'}")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"}}


def build_content(parts: Iterable[str | Path]) -> list[dict]:
    """Text and images in the given order, as OpenAI chat content blocks."""
    parts = list(parts)
    content: list[dict] = []
    for p in parts:
        if isinstance(p, Path):
            content.append(image_part(p))
        else:
            content.append({"type": "text", "text": str(p)})
    return content


def route_alias(role: str, image_count: int) -> str:
    if image_count == 0:
        return "coding" if role in _TEXT_ROLES else role
    return "vision" if image_count == 1 else "vision-multi"


def _retry_delay(headers: dict, retry_index: int, message: object = None) -> float:
    value = (headers or {}).get("retry-after")
    if value:
        try:
            delay = max(0.0, float(value))
        except (TypeError, ValueError):
            try:
                retry_at = email.utils.parsedate_to_datetime(value)
                if retry_at.tzinfo is None:
                    retry_at = retry_at.replace(tzinfo=dt.timezone.utc)
                delay = max(0.0, (retry_at - dt.datetime.now(dt.timezone.utc)).total_seconds())
            except (TypeError, ValueError, OverflowError):
                delay = 0.5 * (2 ** retry_index)
    else:
        delay = 0.5 * (2 ** retry_index)
    if not value and message is not None:
        match = re.search(r"retry\s+after\s+(\d+(?:\.\d+)?)\s*(?:seconds?|s)\b", str(message), re.IGNORECASE)
        if match:
            delay = max(delay, float(match.group(1)))
    return delay if delay <= 120 else -1.0


def _explicit_quota_exhaustion(status: int, message: object) -> bool:
    """Do not retry provider responses that explicitly identify a depleted quota window."""
    if status != 429:
        return False
    value = str(message).lower()
    return any(marker in value for marker in (
        "hourly request limit reached",
        "daily request limit reached",
        "quota exhausted",
        "quota exceeded",
    ))


def _send_paced(transport: Transport, url: str, body: dict, key: str, timeout: float,
                interval_s: float, sleep: Callable[[float], None]) -> tuple[int, dict, object]:
    global _LAST_REQUEST_STARTED
    with _REQUEST_SLOTS:
        with _PACE_LOCK:
            now = time.monotonic()
            delay = max(0.0, interval_s - (now - _LAST_REQUEST_STARTED))
            if delay:
                sleep(delay)
            _LAST_REQUEST_STARTED = time.monotonic()
        return transport(url, body, key, timeout)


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


def ask(role: str, parts: Iterable[str | Path], *, system: str | None = None, timeout: float = 180.0,
        max_tokens: int | None = None, temperature: float | None = None, json_object: bool = False,
        ctx: RunContext | None = None, log: RecordLog | None = None,
        transport: Transport = urllib_transport, max_retries: int = 2,
        sleep: Callable[[float], None] = time.sleep, min_request_interval_s: float = 2.1) -> str:
    """Send one multimodal message to the gateway alias `role`; return the reply text."""
    if not isinstance(role, str) or not role.strip():
        raise VLMError("model role is empty; request was not sent")
    role = role.strip()
    parts = list(parts)
    alias = route_alias(role, sum(isinstance(value, Path) for value in parts))
    model_id = MODEL_BY_ROLE.get(alias)
    if not isinstance(model_id, str) or not model_id.strip():
        raise VLMError(f"unsupported or empty model identifier for role {role!r}; request was not sent")
    base, key = settings()
    ctx = ctx or default_context()
    log = log or default_log()
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": build_content(parts)})
    body: dict = {"model": alias, "messages": messages,
                  "metadata": {"run_id": ctx.run_id, "session_id": ctx.session_id, "stage": ctx.stage}}
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if temperature is not None:
        body["temperature"] = temperature
    if json_object:
        body["response_format"] = {"type": "json_object"}
    # Qwen3.5 enables its reasoning mode by default. Keep that default for
    # visual inspection instead of forcing the provider into non-thinking mode.
    thinking_disabled = False
    image_metadata = _image_metadata(parts)

    request_id = new_id("req")
    retryable_statuses = {429, 502, 503, 504}
    for attempt in range(1, max_retries + 2):
        started, t0 = utc_now(), time.monotonic()
        headers: dict = {}
        try:
            status, headers, data = _send_paced(transport, base + ENDPOINT, body, key, timeout,
                                                min_request_interval_s, sleep)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            message = f"{type(exc).__name__}: {exc}"
            _log(log, ctx, request_id, role, alias, None, started, t0, "error", None, {}, None,
                 message, {}, attempt=attempt)
            if attempt <= max_retries:
                sleep(0.5 * (2 ** (attempt - 1)))
                continue
            raise VLMError(redact(f"gateway request failed after {attempt} attempt(s): {message}")) from None
        except Exception as exc:  # noqa: BLE001 - malformed transport failures are explicit
            message = f"{type(exc).__name__}: {exc}"
            _log(log, ctx, request_id, role, alias, None, started, t0, "error", None, {}, None,
                 message, {}, attempt=attempt)
            raise VLMError(redact(f"gateway request failed: {message}")) from None

        if status != 200 or not isinstance(data, dict):
            err = data.get("error", data) if isinstance(data, dict) else data
            msg = err.get("message", err) if isinstance(err, dict) else err
            _log(log, ctx, request_id, role, alias, None, started, t0, "error", status, {}, None,
                 f"HTTP {status}: {msg}", headers, attempt=attempt)
            if (status in retryable_statuses and attempt <= max_retries
                    and not _explicit_quota_exhaustion(status, msg)):
                delay = _retry_delay(headers, attempt - 1, msg)
                if delay >= 0:
                    sleep(delay)
                    continue
            raise VLMError(redact(f"gateway HTTP {status}: {msg}"))

        diagnostics = _response_diagnostics(data, role, alias, ctx, image_metadata, thinking_disabled)
        choices = data.get("choices")
        if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
            reason = (f"malformed gateway response: missing choices[0] "
                      f"(finish_reason={diagnostics['finish_reason']}, "
                      f"input_tokens={diagnostics['input_tokens']}, "
                      f"completion_tokens={diagnostics['completion_tokens']}, "
                      f"reasoning_tokens={diagnostics['reasoning_tokens']})")
            _log(log, ctx, request_id, role, alias, data.get("model"), started, t0, "error", status,
                 data.get("usage"), data.get("provider"), reason, headers, attempt=attempt,
                 response_id=data.get("id"), diagnostics=diagnostics)
            raise VLMError(reason)
        choice = choices[0]
        message = choice.get("message")
        text = _response_text(message.get("content")) if isinstance(message, dict) else None
        usage = data.get("usage") or {}
        finish = choice.get("finish_reason")
        if finish == "length":
            reason = (f"truncated visual reply (finish_reason=length; "
                      f"input_tokens={diagnostics['input_tokens']}, "
                      f"completion_tokens={diagnostics['completion_tokens']}, "
                      f"reasoning_tokens={diagnostics['reasoning_tokens']})")
            _log(log, ctx, request_id, role, alias, data.get("model"), started, t0, "error", status, usage,
                 data.get("provider"), reason, headers, attempt=attempt, response_id=data.get("id"),
                 diagnostics=diagnostics)
            raise VLMError(reason)
        if text is None or not text.strip():
            reasoning_only = diagnostics["reasoning_present"] and not text
            reason = ("visual response contained reasoning but no final content" if reasoning_only else
                      f"malformed gateway response: choices[0].message.content must contain text "
                      f"(finish_reason={finish}; input_tokens={diagnostics['input_tokens']}, "
                      f"completion_tokens={diagnostics['completion_tokens']}, "
                      f"reasoning_tokens={diagnostics['reasoning_tokens']})")
            _log(log, ctx, request_id, role, alias, data.get("model"), started, t0, "error", status, usage,
                 data.get("provider"), reason, headers, attempt=attempt, response_id=data.get("id"),
                 diagnostics=diagnostics)
            raise VLMError(reason)
        _log(log, ctx, request_id, role, alias, data.get("model"), started, t0, "ok", status, usage,
             data.get("provider"), None, headers, attempt=attempt, response_id=data.get("id"),
             diagnostics=diagnostics)
        return text
    raise AssertionError("unreachable retry loop")


def _response_text(content: object) -> str | None:
    """Normalize text-only or structured text completions from vision models."""
    if isinstance(content, str):
        return content
    if isinstance(content, dict):
        return _response_text(content.get("text"))
    if not isinstance(content, list):
        return None
    parts = [part for item in content if (part := _response_text(item))]
    return "\n".join(parts) if parts else None


def _image_metadata(parts: list[str | Path]) -> list[dict]:
    images = []
    for path in parts:
        if not isinstance(path, Path):
            continue
        try:
            from PIL import Image
            with Image.open(path) as image:
                images.append({"format": image.format, "width": image.width, "height": image.height})
        except Exception:
            # image_part performs the authoritative validation before any request is sent.
            images.append({"format": None, "width": None, "height": None})
    return images


def _response_diagnostics(data: dict, role: str, alias: str, ctx: RunContext,
                          images: list[dict], thinking_disabled: bool) -> dict:
    choices = data.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
    message = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    content = message.get("content")
    reasoning = message.get("reasoning_content", message.get("reasoning"))
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    details = usage.get("completion_tokens_details") if isinstance(usage.get("completion_tokens_details"), dict) else {}
    model = data.get("model")
    if model is None or (isinstance(model, str) and model.lower() in MODEL_BY_ROLE):
        model = MODEL_BY_ROLE.get((model or alias).lower(), model or alias)
    return {
        "response_id": data.get("id"), "provider_model": model, "alias": alias,
        "role": role, "run_id": ctx.run_id, "session_id": ctx.session_id, "stage": ctx.stage,
        "scan_id": ctx.scan_id, "object_name": ctx.object_name,
        "finish_reason": choice.get("finish_reason"), "input_tokens": usage.get("prompt_tokens"),
        "completion_tokens": usage.get("completion_tokens"),
        "reasoning_tokens": details.get("reasoning_tokens"),
        "message_fields": sorted(message.keys()), "final_content_type": type(content).__name__,
        "final_content_length": len(content) if isinstance(content, (str, list, dict)) else None,
        "reasoning_present": reasoning is not None,
        "reasoning_length": len(reasoning) if isinstance(reasoning, (str, list, dict)) else None,
        "image_count": len(images), "images": images, "thinking_disabled": thinking_disabled,
    }


def _log(log, ctx, request_id, role, alias, model, started, t0, status, http_status, usage, provider, error, headers,
         response_id=None, attempt=1, diagnostics=None):
    # LiteLLM may report the configured alias as `model`; resolve that fixed, no-fallback alias
    # to the selected provider model for request-level identity reporting.
    if model is None or model.lower() in MODEL_BY_ROLE:
        model = MODEL_BY_ROLE.get((model or alias).lower(), model or alias)
    cost = usage.get("cost") if isinstance(usage, dict) else None
    is_tuda = (provider or "").lower() == "tudagpt2" or model in MODEL_BY_ROLE.values()
    if is_tuda:
        # TUDA GPT is free under the explicitly configured student-access policy for this PoC.
        cost, cost_status, cost_kind = 0.0, "known", "none"
        pricing_source = "TUDA GPT student-access policy (user-configured)"
    elif isinstance(cost, (int, float)):
        cost_status, cost_kind = "known", "billed"
        pricing_source = "OpenRouter usage.cost passed through the gateway"
    else:
        cost_status, cost_kind, cost = "unknown", "none", None
        pricing_source = None
    usage = usage if isinstance(usage, dict) else {}
    details_in = usage.get("prompt_tokens_details") or {}
    details_out = usage.get("completion_tokens_details") or {}
    fallbacks = (headers or {}).get("x-litellm-attempted-fallbacks")
    retries = (headers or {}).get("x-litellm-attempted-retries")
    note = None
    if fallbacks not in (None, "0") or retries not in (None, "0"):
        # The gateway retried or fell back inside this request; its spend log does not show the
        # failed inner attempts (README, finding 6), so record what the gateway reports.
        note = f"gateway attempted_retries={retries} attempted_fallbacks={fallbacks}"
    log.append(RequestRecord(
        schema=SCHEMA, run_id=ctx.run_id, session_id=ctx.session_id, stage=ctx.stage, role=role,
        scan_id=ctx.scan_id, object_name=ctx.object_name, request_id=request_id, attempt_id=new_id("att"),
        attempt=attempt, is_fallback=fallbacks not in (None, "0"), alias=alias, provider=provider,
        model=model or role, endpoint="gateway:" + ENDPOINT, started_utc=started, finished_utc=utc_now(),
        duration_s=round(time.monotonic() - t0, 3), status=status, http_status=http_status,
        input_tokens=usage.get("prompt_tokens") if isinstance(usage, dict) else None,
        output_tokens=usage.get("completion_tokens") if isinstance(usage, dict) else None,
        cached_tokens=details_in.get("cached_tokens"), image_tokens=details_in.get("image_tokens"),
        images_generated=0, cost_usd=cost, cost_kind=cost_kind, cost_status=cost_status,
        pricing_source=pricing_source,
        pricing_date=utc_now()[:10] if cost_status == "known" else None,
        error=redact(" | ".join(x for x in (error, note) if x)) if (error or note) else None,
        # The provider's generation id (OpenRouter `gen-...`) is what the gateway spend log stores
        # as `request_id`; fall back to the gateway call id when there is no response body.
        provider_request_id=response_id or (headers or {}).get("x-litellm-call-id"), diagnostics=diagnostics))
