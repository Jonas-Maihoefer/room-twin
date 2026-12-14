"""LangChain client factory for the local LiteLLM gateway.

SessionSpec.model is intentionally ignored: upstream's Claude/Codex identifiers are not routing
instructions for this PoC. Provider registration supplies the semantic LiteReality role explicitly.
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

CODING_MODEL = "gwdg/deepseek-v4-flash-0731"
_TOOL_PROGRESS_LOCK = threading.Lock()
_LAST_SUCCESSFUL_TOOL: dict[str, str] = {}


def mark_successful_tool(session_id: str | None, tool_name: str) -> None:
    """Remember only the most recent successful tool name for request diagnostics."""
    if not session_id or not tool_name:
        return
    with _TOOL_PROGRESS_LOCK:
        if session_id not in _LAST_SUCCESSFUL_TOOL and len(_LAST_SUCCESSFUL_TOOL) >= 512:
            _LAST_SUCCESSFUL_TOOL.pop(next(iter(_LAST_SUCCESSFUL_TOOL)))
        _LAST_SUCCESSFUL_TOOL[session_id] = tool_name[:80]


def _last_successful_tool(session_id: str | None) -> str | None:
    if not session_id:
        return None
    with _TOOL_PROGRESS_LOCK:
        return _LAST_SUCCESSFUL_TOOL.get(session_id)


def _token_limit(role: str) -> int:
    default = "16384" if role == "procedural" else "8192"
    configured = int(os.environ.get("LR_GATEWAY_MAX_TOKENS") or default)
    if role == "layout":
        # Layout proposals are short JSON decisions. Keep that role bounded even when the
        # established global allowance is larger; the global setting remains an upper ceiling.
        return min(configured, int(os.environ.get("LR_LAYOUT_GATEWAY_MAX_TOKENS") or "2048"))
    return configured
ROLE_TO_ALIAS = {
    "author": "coding",
    "materials": "coding",
    "quality": "coding",
    "critic": "coding",
    "refine": "coding",
    "procedural": "coding",
    "layout": "coding",
}
HERE = Path(__file__).resolve()
GATEWAY_DIR = HERE.parents[3] / "model_gateway"
if str(GATEWAY_DIR) not in sys.path:
    sys.path.insert(0, str(GATEWAY_DIR))


def _usage_recorder(role: str):
    from langchain_core.callbacks import BaseCallbackHandler
    from records import RecordLog, RequestRecord, SCHEMA, new_id, redact, utc_now

    class UsageRecorder(BaseCallbackHandler):
        def __init__(self):
            self.started = {}
            self.model_turn = 0
            self.log = RecordLog(os.environ.get(
                "LR_REQUEST_RECORDS", str(Path.home() / "litereality-out" / "request_records.jsonl")))

        def on_llm_start(self, serialized, prompts, *, run_id, **kwargs):
            self.started[str(run_id)] = (utc_now(), time.monotonic())

        def on_llm_end(self, response, *, run_id, **kwargs):
            start, tick = self.started.pop(str(run_id), (utc_now(), time.monotonic()))
            self.model_turn += 1
            generations = response.generations or []
            candidates = generations[0] if generations else []
            generation = candidates[0] if candidates else None
            message = getattr(generation, "message", None)
            usage = getattr(message, "usage_metadata", None) or {}
            metadata = getattr(message, "response_metadata", None) or {}
            output_details = usage.get("output_token_details") or {}
            input_details = usage.get("input_token_details") or {}
            tool_calls = getattr(message, "tool_calls", None) or []
            invalid_tool_calls = getattr(message, "invalid_tool_calls", None) or []
            requested_limit = _token_limit(role)
            diagnostics = {
                "gateway_alias": "coding", "effective_model": effective_model(role),
                "semantic_role": role, "session_id": os.environ.get("LR_SESSION_ID"),
                "model_turn": self.model_turn, "requested_output_limit": requested_limit,
                "finish_reason": metadata.get("finish_reason") or metadata.get("stop_reason"),
                "reasoning_tokens": output_details.get("reasoning") or usage.get("reasoning_tokens"),
                "cached_tokens": input_details.get("cache_read") or input_details.get("cached_tokens"),
                "valid_tool_calls": len(tool_calls), "invalid_tool_calls": len(invalid_tool_calls),
                "tool_names": [str(call.get("name", ""))[:80] for call in tool_calls[:20]],
                "last_successful_tool": _last_successful_tool(os.environ.get("LR_SESSION_ID")),
                "has_text": bool(getattr(message, "content", None)),
            }
            self._write(start, tick, "ok", None, usage, metadata, diagnostics)

        def on_llm_error(self, error, *, run_id, **kwargs):
            start, tick = self.started.pop(str(run_id), (utc_now(), time.monotonic()))
            self.model_turn += 1
            response = getattr(error, "response", None)
            headers = getattr(response, "headers", {}) or {}
            retry_after = headers.get("retry-after") or headers.get("Retry-After")
            try:
                retry_after = float(retry_after) if retry_after is not None else None
            except (TypeError, ValueError):
                retry_after = redact(retry_after)
            diagnostics = {
                "gateway_alias": "coding", "effective_model": effective_model(role),
                "semantic_role": role, "session_id": os.environ.get("LR_SESSION_ID"),
                "model_turn": self.model_turn,
                "requested_output_limit": _token_limit(role),
                "http_status": getattr(response, "status_code", None),
                "retry_after": retry_after,
                "rate_limit_headers": {k: redact(v, 120) for k, v in headers.items()
                                       if "rate" in k.lower() or k.lower() == "retry-after"},
            }
            self._write(start, tick, "error", redact(error), {}, {}, diagnostics)

        def _write(self, start, tick, status, error, usage, metadata, diagnostics=None):
            model = metadata.get("model_name") or metadata.get("model") or effective_model(role)
            if str(model).lower() in {"coding", "author", "materials", "critic", "refine", "procedural"}:
                model = effective_model(role)
            self.log.append(RequestRecord(
                schema=SCHEMA, run_id=os.environ.get("LR_RUN_ID", "unknown"),
                session_id=os.environ.get("LR_SESSION_ID"), stage=os.environ.get("LR_STAGE", "agent"),
                role=role, scan_id=os.environ.get("LR_SCAN_ID"), object_name=None,
                request_id=new_id("req"), attempt_id=new_id("att"), attempt=1, is_fallback=False,
                alias="coding", provider="tudagpt2", model=model,
                endpoint="gateway:/v1/chat/completions", started_utc=start, finished_utc=utc_now(),
                duration_s=round(time.monotonic() - tick, 3), status=status,
                http_status=(diagnostics or {}).get("http_status"),
                input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"),
                cached_tokens=((usage.get("input_token_details") or {}).get("cache_read")
                               or (usage.get("input_token_details") or {}).get("cached_tokens")),
                image_tokens=None, images_generated=0, cost_usd=0.0,
                cost_kind="none", cost_status="known",
                pricing_source="TUDA GPT student-access policy (user-configured)", pricing_date=utc_now()[:10],
                error=redact(error), diagnostics=diagnostics,
                model_turn=(diagnostics or {}).get("model_turn"),
                requested_output_tokens=(diagnostics or {}).get("requested_output_limit"),
                reasoning_tokens=(diagnostics or {}).get("reasoning_tokens"),
                finish_reason=(diagnostics or {}).get("finish_reason"),
                valid_tool_calls=(diagnostics or {}).get("valid_tool_calls"),
                invalid_tool_calls=(diagnostics or {}).get("invalid_tool_calls"),
                last_successful_tool=(diagnostics or {}).get("last_successful_tool"),
            ))

    return UsageRecorder()


def _client_settings() -> tuple[str, str]:
    client_env = Path(os.environ.get(
        "LITELLM_CLIENT_ENV", Path(__file__).resolve().parents[3] / "model_gateway" / ".env.client"))
    file_values = {}
    if client_env.is_file():
        for line in client_env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                name, value = line.split("=", 1)
                file_values[name.strip()] = value.strip().strip('"').strip("'")
    base = (os.environ.get("LITELLM_BASE_URL") or file_values.get("LITELLM_BASE_URL")
            or "http://127.0.0.1:4000").rstrip("/")
    key = (os.environ.get("LITELLM_VIRTUAL_KEY") or file_values.get("LITELLM_VIRTUAL_KEY") or "").strip()
    if not key:
        raise RuntimeError("LITELLM_VIRTUAL_KEY is missing; run gateway_admin.py create-key")
    return base, key


def effective_model(role: str) -> str:
    if not role:
        raise ValueError("a LiteReality role is required for explicit gateway routing")
    if role.lower() not in ROLE_TO_ALIAS:
        raise ValueError(f"unsupported Deep Agents role {role!r}; refusing implicit model selection")
    return os.environ.get("LR_SELECTED_AGENT_MODEL", "").strip() or CODING_MODEL


def make_model(spec, *, role: str | None = None):
    """Return a streaming, async-capable ChatOpenAI client bound to DeepSeek through LiteLLM."""
    selected_role = role or getattr(spec, "role", None) or os.environ.get("LR_AGENT_ROLE", "")
    effective_model(selected_role)
    base, key = _client_settings()
    try:
        from langchain_openai import ChatOpenAI
    except ImportError as exc:
        raise RuntimeError("install lr-deepagents with its langchain-openai dependency") from exc

    timeout = float(os.environ.get("LR_GATEWAY_TIMEOUT_SECONDS", getattr(spec, "timeout_seconds", 180) or 180))
    # Full procedural Blender recipes can exceed the standard coding response ceiling. The
    # first pinned-upstream run reached exactly 8,192 completion tokens and produced no build
    # recipe; raise only this role. An explicit operator setting still overrides the defaults.
    token_limit = _token_limit(selected_role)
    # Live issue-44 runs showed the provider default spending most of long procedural turns on
    # hidden reasoning before the first recipe. The tested `low` setting retained tool use and
    # produced the first Blender script/GLB quickly; keep higher settings operator-selectable.
    model_id = effective_model(selected_role)
    supports_deepseek_reasoning = model_id.startswith("gwdg/deepseek-")
    if not supports_deepseek_reasoning:
        reasoning_effort = ""
    elif selected_role == "layout":
        # Live layout requests consumed their full output allowance on hidden reasoning. This
        # narrow role defaults to no hidden reasoning while existing roles keep their setting.
        reasoning_effort = os.environ.get("LR_LAYOUT_DEEPSEEK_REASONING_EFFORT", "none").strip().lower()
    else:
        reasoning_effort = os.environ.get("LR_DEEPSEEK_REASONING_EFFORT", "").strip().lower()
        if not reasoning_effort and selected_role == "procedural":
            reasoning_effort = "low"
    if reasoning_effort and reasoning_effort not in {"none", "low", "high", "max"}:
        raise ValueError("LR_DEEPSEEK_REASONING_EFFORT must be one of: none, low, high, max")
    return ChatOpenAI(
        # LiteLLM exposes the probed provider IDs directly; pass the locked choice unchanged.
        model=model_id,
        base_url=f"{base}/v1",
        api_key=key,
        timeout=timeout,
        # The central TUDA bridge owns the only retry layer. SDK retries could replay a
        # shared-quota rejection or an ambiguous streamed tool call.
        max_retries=0,
        max_tokens=token_limit,
        # DeepSeek V4 supports reasoning_effort. Procedural uses tested low effort by default;
        # operators can choose none, high, or max when a task needs a different tradeoff.
        reasoning_effort=reasoning_effort or None,
        streaming=True,
        stream_usage=True,
        use_responses_api=False,
        callbacks=[_usage_recorder(selected_role)],
    )


def for_role(role: str):
    """Bind role context at provider resolution, keeping the SessionSpec -> model factory shape."""
    effective_model(role)  # fail at registration for roles with no explicit route

    def factory(spec):
        return make_model(spec, role=role)

    factory.effective_model = lambda _spec: effective_model(role)
    return factory
