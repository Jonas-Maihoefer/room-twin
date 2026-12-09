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
import io
import json
import math
import os
import re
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
    "vision": "hessian.ai/Qwen3.8-27B",
    "critic": "hessian.ai/Qwen3.8-27B",
    "classify": "hessian.ai/Qwen3.8-27B",
    "chair-judge": "hessian.ai/Qwen3.8-27B",
    "completeness": "hessian.ai/Qwen3.8-27B",
}
_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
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
    mime = _MIME.get(path.suffix.lower(), "image/png")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(path.read_bytes()).decode()}"}}


def _image_label(parts: list[str | Path], index: int, path: Path, image_number: int) -> str:
    prior = next((str(value) for value in reversed(parts[:index]) if isinstance(value, str)), "")
    match = re.search(r"IMAGE\s+\d+\s*[—:-]\s*([^\n]+)", prior, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    match = re.search(r"Montage\s+([^:\n]+):?", prior, re.IGNORECASE)
    return match.group(1).strip() if match else f"Image {image_number}: {path.name}"


def _labeled_contact_sheet(parts: list[str | Path], indexed_paths: list[tuple[int, Path]]) -> bytes:
    """Pack ordered labeled images into one provider-compatible image attachment."""
    from PIL import Image, ImageDraw

    if len(indexed_paths) > 16:
        raise ValueError("Qwen accepts one image attachment; at most 16 labeled images fit one contact sheet")
    columns = min(3, math.ceil(math.sqrt(len(indexed_paths))))
    rows = math.ceil(len(indexed_paths) / columns)
    tile_width, image_height, label_height = 384, 264, 38
    tile_height = image_height + label_height
    canvas = Image.new("RGB", (columns * tile_width, rows * tile_height), (35, 38, 42))
    draw = ImageDraw.Draw(canvas)
    for number, (part_index, path) in enumerate(indexed_paths, 1):
        x = ((number - 1) % columns) * tile_width
        y = ((number - 1) // columns) * tile_height
        label = _image_label(parts, part_index, path, number)
        safe_label = label.encode("ascii", "replace").decode("ascii")[:54]
        draw.rectangle((x, y, x + tile_width - 1, y + label_height - 1), fill=(235, 238, 242))
        draw.text((x + 8, y + 11), safe_label, fill=(20, 24, 28))
        with Image.open(path) as opened:
            image = opened.convert("RGB")
            image.thumbnail((tile_width - 16, image_height - 16), Image.Resampling.LANCZOS)
            canvas.paste(image, (x + (tile_width - image.width) // 2,
                                 y + label_height + (image_height - image.height) // 2))
    output = io.BytesIO()
    canvas.save(output, format="JPEG", quality=90)
    return output.getvalue()


def build_content(parts: Iterable[str | Path]) -> list[dict]:
    """Text and images in the given order, as OpenAI chat content blocks."""
    parts = list(parts)
    indexed_paths = [(index, Path(value)) for index, value in enumerate(parts) if isinstance(value, Path)]
    if len(indexed_paths) > 1:
        # TUDA's Qwen endpoint rejects more than one image attachment per prompt. Keep every
        # explicit text label and visually preserve order in one contact sheet.
        content = [{"type": "text", "text": str(value)} for value in parts if not isinstance(value, Path)]
        montage = _labeled_contact_sheet(parts, indexed_paths)
        content.append({"type": "image_url", "image_url": {
            "url": "data:image/jpeg;base64," + base64.b64encode(montage).decode()}})
        return content
    content: list[dict] = []
    for p in parts:
        if isinstance(p, Path):
            content.append(image_part(p))
        else:
            content.append({"type": "text", "text": str(p)})
    return content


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
        transport: Transport = urllib_transport) -> str:
    """Send one multimodal message to the gateway alias `role`; return the reply text."""
    base, key = settings()
    ctx = ctx or default_context()
    log = log or default_log()
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": build_content(parts)})
    body: dict = {"model": role, "messages": messages,
                  "metadata": {"run_id": ctx.run_id, "session_id": ctx.session_id, "stage": ctx.stage}}
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    if temperature is not None:
        body["temperature"] = temperature
    if json_object:
        body["response_format"] = {"type": "json_object"}

    started, t0 = utc_now(), time.monotonic()
    request_id = new_id("req")
    try:
        status, headers, data = transport(base + ENDPOINT, body, key, timeout)
    except Exception as e:  # noqa: BLE001 - recorded, then re-raised as VLMError
        _log(log, ctx, request_id, role, None, started, t0, "error", None, {}, None, f"{type(e).__name__}: {e}", {})
        raise VLMError(redact(f"gateway request failed: {type(e).__name__}: {e}")) from None
    if status != 200 or not isinstance(data, dict):
        err = data.get("error", data) if isinstance(data, dict) else data
        msg = err.get("message", err) if isinstance(err, dict) else err
        _log(log, ctx, request_id, role, None, started, t0, "error", status, {}, None, f"HTTP {status}: {msg}", headers)
        raise VLMError(redact(f"gateway HTTP {status}: {msg}"))
    choice = (data.get("choices") or [{}])[0]
    text = ((choice.get("message") or {}).get("content")) or ""
    usage = data.get("usage") or {}
    finish = choice.get("finish_reason")
    if finish == "length" or not text.strip():
        reason = f"empty reply (finish_reason={finish})"
        _log(log, ctx, request_id, role, data.get("model"), started, t0, "error", status, usage,
             data.get("provider"), reason, headers, response_id=data.get("id"))
        raise VLMError(reason)
    _log(log, ctx, request_id, role, data.get("model"), started, t0, "ok", status, usage, data.get("provider"),
         None, headers, response_id=data.get("id"))
    return text


def _log(log, ctx, request_id, role, model, started, t0, status, http_status, usage, provider, error, headers,
         response_id=None):
    # LiteLLM may report the configured alias as `model`; resolve that fixed, no-fallback alias
    # to the selected provider model for request-level identity reporting.
    if model is None or model.lower() in MODEL_BY_ROLE:
        model = MODEL_BY_ROLE.get((model or role).lower(), model or role)
    cost = usage.get("cost") if isinstance(usage, dict) else None
    if isinstance(cost, (int, float)):
        cost_status, cost_kind = "known", "billed"
    else:
        cost_status, cost_kind, cost = "unknown", "none", None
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
        attempt=1, is_fallback=fallbacks not in (None, "0"), alias=role, provider=provider,
        model=model or role, endpoint="gateway:" + ENDPOINT, started_utc=started, finished_utc=utc_now(),
        duration_s=round(time.monotonic() - t0, 3), status=status, http_status=http_status,
        input_tokens=usage.get("prompt_tokens") if isinstance(usage, dict) else None,
        output_tokens=usage.get("completion_tokens") if isinstance(usage, dict) else None,
        cached_tokens=details_in.get("cached_tokens"), image_tokens=details_out.get("image_tokens"),
        images_generated=0, cost_usd=cost, cost_kind=cost_kind, cost_status=cost_status,
        pricing_source="OpenRouter usage.cost passed through the gateway" if cost_status == "known" else None,
        pricing_date=utc_now()[:10] if cost_status == "known" else None,
        error=redact(" | ".join(x for x in (error, note) if x)) if (error or note) else None,
        # The provider's generation id (OpenRouter `gen-...`) is what the gateway spend log stores
        # as `request_id`; fall back to the gateway call id when there is no response body.
        provider_request_id=response_id or (headers or {}).get("x-litellm-call-id")))
