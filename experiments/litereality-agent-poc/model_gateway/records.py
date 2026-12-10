"""Request-level usage and cost records (issue #29). Standard library only.

One record per ATTEMPT (a retry or a fallback is its own record), appended as one JSON line to a
`.jsonl` file. Fields follow issue #29: run/session/stage/role, request and attempt id, alias,
actual provider and model, UTC timing, token kinds, image count, pricing source and date, cost
(billed vs estimated), retries/fallbacks and errors.

Rules:
  * Unknown usage or cost is `None` and `cost_status: "unknown"`, never 0. Totals report how many
    records had unknown cost, and are marked incomplete when any had.
  * Nothing secret or bulky is stored: error texts are redacted (API keys, bearer tokens,
    base64 payloads) and image data is never written.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
import threading
import uuid
from pathlib import Path
from typing import Any, Iterable

SCHEMA = "room-twin.request-record.v1"

_SECRET_PATTERNS = [
    re.compile(r"sk-or-v1-[0-9A-Za-z]{8,}"),     # OpenRouter keys
    re.compile(r"sk-[0-9A-Za-z_\-]{16,}"),        # LiteLLM master/virtual keys, other sk- keys
    re.compile(r"(?i)bearer\s+[0-9A-Za-z._\-]{8,}"),
    re.compile(r"data:[a-z]+/[a-z0-9.+\-]+;base64,[0-9A-Za-z+/=]{16,}"),
]


def redact(text: Any, limit: int = 600) -> str | None:
    """Remove keys, bearer tokens and base64 payloads; cap the length."""
    if text is None:
        return None
    s = str(text)
    for pat in _SECRET_PATTERNS:
        s = pat.sub("[redacted]", s)
    return s[:limit]


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:16]}"


@dataclasses.dataclass
class RunContext:
    """Who a request belongs to. `stage` is e.g. 'reference_image' or 'vlm'; `role` the alias."""

    run_id: str
    session_id: str | None = None
    stage: str = "unknown"
    scan_id: str | None = None
    object_name: str | None = None


@dataclasses.dataclass
class RequestRecord:
    schema: str
    run_id: str
    session_id: str | None
    stage: str
    role: str | None
    scan_id: str | None
    object_name: str | None
    request_id: str                 # one logical request (all its attempts share it)
    attempt_id: str
    attempt: int                    # 1-based within the request
    is_fallback: bool               # attempt runs on a different model than the first one
    alias: str | None
    provider: str | None            # actual provider as reported, None if unknown
    model: str                      # model id actually requested for this attempt
    endpoint: str
    started_utc: str
    finished_utc: str
    duration_s: float
    status: str                     # "ok" | "error" | "skipped_budget" | "cancelled"
    http_status: int | None
    input_tokens: int | None
    output_tokens: int | None
    cached_tokens: int | None
    image_tokens: int | None
    images_generated: int
    cost_usd: float | None
    cost_kind: str                  # "billed" (provider usage.cost) | "estimated" | "none"
    cost_status: str                # "known" | "unknown" | "not_billed"
    pricing_source: str | None
    pricing_date: str | None
    error: str | None
    # Id the provider assigned to this request (OpenRouter generation id `gen-...`, which the gateway
    # spend log stores as `request_id`; gateway call id if no body). Used by reconcile_gateway.py.
    provider_request_id: str | None = None
    # Concrete model behind an alias, filled by reconciliation from the gateway spend log.
    resolved_model: str | None = None
    # Bounded response-shape metadata for failed VLM calls; never contains prompt/image/reasoning text.
    diagnostics: dict[str, Any] | None = None
    # Deep Agents coding-call diagnostics. These contain counts/status only, never prompts or
    # chain-of-thought text, and remain optional for existing VLM/image records.
    model_turn: int | None = None
    requested_output_tokens: int | None = None
    reasoning_tokens: int | None = None
    finish_reason: str | None = None
    valid_tool_calls: int | None = None
    invalid_tool_calls: int | None = None
    last_successful_tool: str | None = None

    def to_json(self) -> str:
        return json.dumps(dataclasses.asdict(self), ensure_ascii=False)


class RecordLog:
    """Thread-safe append-only JSONL log of request records."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def append(self, record: RequestRecord) -> None:
        line = record.to_json()
        with self._lock, self.path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    def read(self) -> list[dict]:
        if not self.path.is_file():
            return []
        return [json.loads(line) for line in self.path.read_text(encoding="utf-8").splitlines() if line.strip()]


def summarize(records: Iterable[dict], by: tuple[str, ...] = ("stage", "model")) -> dict:
    """Totals per group. Unknown costs are counted, never added as 0."""
    groups: dict[tuple, dict] = {}
    total = {"requests": set(), "attempts": 0, "ok": 0, "errors": 0, "images": 0,
             "cost_known_usd": 0.0, "cost_unknown_attempts": 0}
    for r in records:
        key = tuple(r.get(k) for k in by)
        g = groups.setdefault(key, {"requests": set(), "attempts": 0, "ok": 0, "errors": 0, "images": 0,
                                    "cost_known_usd": 0.0, "cost_unknown_attempts": 0,
                                    "input_tokens": 0, "output_tokens": 0})
        for agg in (g, total):
            agg["requests"].add(r.get("request_id"))
            agg["attempts"] += 1
            agg["ok"] += r.get("status") == "ok"
            agg["errors"] += r.get("status") == "error"
            agg["images"] += int(r.get("images_generated") or 0)
            if r.get("cost_status") == "known":
                agg["cost_known_usd"] += float(r.get("cost_usd") or 0.0)
            elif r.get("cost_status") == "unknown":
                agg["cost_unknown_attempts"] += 1
        g["input_tokens"] += int(r.get("input_tokens") or 0)
        g["output_tokens"] += int(r.get("output_tokens") or 0)

    def finish(agg: dict) -> dict:
        out = dict(agg)
        out["requests"] = len(agg["requests"])
        out["cost_known_usd"] = round(agg["cost_known_usd"], 6)
        out["cost_complete"] = agg["cost_unknown_attempts"] == 0
        return out

    return {"by": list(by),
            "groups": [{**dict(zip(by, k)), **finish(v)} for k, v in sorted(groups.items(), key=lambda kv: str(kv[0]))],
            "total": finish(total)}
