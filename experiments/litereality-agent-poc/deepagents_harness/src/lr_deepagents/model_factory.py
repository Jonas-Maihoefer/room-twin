"""LangChain client factory for the local LiteLLM gateway.

SessionSpec.model is intentionally ignored: upstream's Claude/Codex identifiers are not routing
instructions for this PoC. Provider registration supplies the semantic LiteReality role explicitly.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

CODING_MODEL = "gwdg/deepseek-v4-flash-0731"
ROLE_TO_ALIAS = {
    "author": "coding",
    "materials": "coding",
    "quality": "coding",
    "critic": "coding",
    "refine": "coding",
    "procedural": "coding",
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
            self.log = RecordLog(os.environ.get(
                "LR_REQUEST_RECORDS", str(Path.home() / "litereality-out" / "request_records.jsonl")))

        def on_llm_start(self, serialized, prompts, *, run_id, **kwargs):
            self.started[str(run_id)] = (utc_now(), time.monotonic())

        def on_llm_end(self, response, *, run_id, **kwargs):
            start, tick = self.started.pop(str(run_id), (utc_now(), time.monotonic()))
            generations = response.generations or []
            candidates = generations[0] if generations else []
            generation = candidates[0] if candidates else None
            message = getattr(generation, "message", None)
            usage = getattr(message, "usage_metadata", None) or {}
            metadata = getattr(message, "response_metadata", None) or {}
            self._write(start, tick, "ok", None, usage, metadata)

        def on_llm_error(self, error, *, run_id, **kwargs):
            start, tick = self.started.pop(str(run_id), (utc_now(), time.monotonic()))
            self._write(start, tick, "error", redact(error), {}, {})

        def _write(self, start, tick, status, error, usage, metadata):
            model = metadata.get("model_name") or metadata.get("model") or CODING_MODEL
            if str(model).lower() in {"coding", "author", "materials", "critic", "refine", "procedural"}:
                model = CODING_MODEL
            self.log.append(RequestRecord(
                schema=SCHEMA, run_id=os.environ.get("LR_RUN_ID", "unknown"),
                session_id=os.environ.get("LR_SESSION_ID"), stage=os.environ.get("LR_STAGE", "agent"),
                role=role, scan_id=os.environ.get("LR_SCAN_ID"), object_name=None,
                request_id=new_id("req"), attempt_id=new_id("att"), attempt=1, is_fallback=False,
                alias="coding", provider="tudagpt2", model=model,
                endpoint="gateway:/v1/chat/completions", started_utc=start, finished_utc=utc_now(),
                duration_s=round(time.monotonic() - tick, 3), status=status, http_status=None,
                input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"),
                cached_tokens=None, image_tokens=None, images_generated=0, cost_usd=0.0,
                cost_kind="none", cost_status="known",
                pricing_source="TUDA GPT student-access policy (user-configured)", pricing_date=utc_now()[:10],
                error=redact(error),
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
    return CODING_MODEL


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
    default_token_limit = 16384 if selected_role == "procedural" else 8192
    token_limit = int(os.environ.get("LR_GATEWAY_MAX_TOKENS", str(default_token_limit)))
    return ChatOpenAI(
        model="coding",
        base_url=f"{base}/v1",
        api_key=key,
        timeout=timeout,
        # LiteLLM retries are disabled; the OpenAI-compatible client owns the only bounded
        # retry layer for DeepSeek coding calls and honors provider Retry-After headers.
        max_retries=2,
        max_tokens=token_limit,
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
