"""TUDA GPT2 credential validation and one-model-per-run agent selection.

Credential secrets stay in the gateway process. Only aliases, provider error scopes, and model
probe summaries are persisted. A user or organization quota is shared and is never bypassed by
switching API keys.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Awaitable, Callable

MODELS = [
    "gwdg/deepseek-v4.1-flash-1017",
    "gwdg/glm-5.3",
    "gwdg/mistral-large-4-1t-a52b",
    "gwdg/deepseek-v4-flash-0731",
    "gwdg/glm-5.3-flash",
    "hessian.ai/GLM-5.2-AWQ-INT4",
    "gwdg/qwen3.8-27b",
    "hessian.ai/Qwen3.8-27B",
    "hessian.ai/Mistral-Medium-3.5-128B",
    "gwdg/qwen3.6-35b-a3b",
    "gwdg/qwen3-coder-next",
    "gwdg/qwen3.5-397b-a17b",
    "gwdg/gemma-4-31b-it",
    "hessian.ai/gemma-4-31B-it",
]


def configured_credentials(environ=None) -> list[tuple[str, str]]:
    """Return unique nonempty credentials in numbered order, falling back to the legacy key."""
    env = os.environ if environ is None else environ
    found: list[tuple[str, str]] = []
    seen: set[str] = set()
    numbered_present = False
    for index in range(1, 4):
        alias = f"TUDAGPT2_API_KEY_{index}"
        value = (env.get(alias) or "").strip()
        numbered_present = numbered_present or bool(value)
        if value and value not in seen:
            found.append((alias, value))
            seen.add(value)
    legacy = (env.get("TUDAGPT2_API_KEY") or "").strip()
    if not numbered_present and legacy:
        found.append(("TUDAGPT2_API_KEY", legacy))
    return found


def validate_credentials(environ=None) -> list[str]:
    """Validate key presence and duplicates without returning secret values."""
    env = os.environ if environ is None else environ
    aliases = [alias for alias, _ in configured_credentials(env)]
    duplicates = []
    seen: dict[str, str] = {}
    for index in range(1, 4):
        alias = f"TUDAGPT2_API_KEY_{index}"
        value = (env.get(alias) or "").strip()
        if value and value in seen:
            duplicates.append(f"{alias} duplicates {seen[value]}")
        elif value:
            seen[value] = alias
    for duplicate in duplicates:
        print(f"[TUDA configuration] Duplicate credential ignored: {duplicate}", flush=True)
    if not aliases:
        raise ValueError("Configure at least one nonempty TUDAGPT2_API_KEY_1..3 value.")
    return aliases


def classify_rate_limit(status: int, headers: dict, message: object) -> str:
    """Classify rate limits conservatively; only provider key scope is eligible for key failover."""
    text = str(message).lower()
    h = {str(k).lower(): str(v).lower() for k, v in (headers or {}).items()}
    if status != 429:
        return "not_rate_limited"
    if "litellm" in text and any(x in text for x in ("virtual key", "key rpm", "key limit")):
        return "local_litellm_limit"
    if "no eligible tuda gpt2 credential" in text or "credential_pool_exhausted" in text:
        return "credential_pool_exhausted"
    scope = h.get("x-ratelimit-scope", "").replace("-", " ").replace("_", " ")
    if scope in {"user", "user account", "account", "organization", "organisation", "org"}:
        return "shared_quota"
    if any(marker in text for marker in ("user hourly", "user account", "organization hourly", "organisation hourly")):
        return "shared_quota"
    if any(x in text for x in ("10-second", "10 seconds", "per 10s", "requests per minute", "rpm", "too many requests")):
        return "short_term_rate_limit"
    if scope in {"api key", "apikey", "key"} and any(x in text for x in ("hour", "quota")):
        return "credential_hourly_quota"
    if "hourly request limit reached" in text:
        # Without the provider's scope header this is not evidence that the credential is the
        # limiting level. The GWDG user/org limits are cumulative across keys.
        return "unknown_hourly_quota_scope"
    return "unknown_rate_limit"


ProbeTransport = Callable[[str, dict, float], Awaitable[tuple[int, dict, object]]]


class FatalProbeError(RuntimeError):
    """A shared gateway/provider limit or credential failure blocks all candidate models."""


async def _gateway_probe(model: str, body: dict, timeout_s: float) -> tuple[int, dict, object]:
    import httpx
    client_env = Path(os.environ.get("LITELLM_CLIENT_ENV", Path(__file__).with_name(".env.client")))
    client_values = {}
    if client_env.is_file():
        for line in client_env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                client_values[key.strip()] = value.strip().strip('"').strip("'")
    base = (os.environ.get("LITELLM_BASE_URL") or client_values.get("LITELLM_BASE_URL") or "http://127.0.0.1:4000")
    virtual_key = (os.environ.get("LITELLM_VIRTUAL_KEY") or client_values.get("LITELLM_VIRTUAL_KEY") or "").strip()
    if not virtual_key:
        raise RuntimeError("LITELLM_VIRTUAL_KEY is missing; provision the scoped local gateway key first.")
    async with httpx.AsyncClient(timeout=None) as client:
        response = await client.post(
            base.rstrip("/") + "/v1/chat/completions", json=body,
            headers={"Authorization": f"Bearer {virtual_key}"},
        )
    try:
        data = response.json()
    except ValueError:
        data = response.text
    return response.status_code, {k.lower(): v for k, v in response.headers.items()}, data


async def select_model(*, mode: str = "auto", explicit_model: str = "", timeout_s: float = 100,
                       transport: ProbeTransport | None = None) -> tuple[str, dict]:
    """Probe sequentially under a strict wall-clock deadline, stopping at first usable `4`."""
    mode = mode.strip().lower()
    if mode == "auto":
        candidates = MODELS
    else:
        if not explicit_model.strip() or explicit_model.strip() == "auto":
            raise ValueError("Explicit model selection requires a non-auto model identifier.")
        candidates = [explicit_model.strip()]
        mode = "explicit"
    call = transport or _gateway_probe
    results = []
    for model in candidates:
        print(f"[Model selection] Testing {model}", flush=True)
        started = time.monotonic()
        body = {"model": model, "messages": [{"role": "user", "content": "What is 2+2? Quick answer."}],
                "max_tokens": 256, "stream": False,
                "metadata": {"purpose": "availability_probe", "probe": True}}
        # DeepSeek V4's reasoning_effort is verified in this gateway. Other providers keep
        # their native defaults instead of receiving an unsupported cross-provider parameter.
        if model.startswith("gwdg/deepseek-"):
            body["reasoning_effort"] = "low"
        try:
            status, headers, data = await asyncio.wait_for(call(model, body, timeout_s), timeout=timeout_s)
            elapsed = round(time.monotonic() - started, 3)
            raw_error = data.get("error", data) if isinstance(data, dict) else data
            message = raw_error
            if isinstance(message, dict):
                message = message.get("message", message)
            choices = data.get("choices") if isinstance(data, dict) and status == 200 else None
            content = None
            finish = None
            if isinstance(choices, list) and choices and isinstance(choices[0], dict):
                result_message = choices[0].get("message") or {}
                content = result_message.get("content") if isinstance(result_message, dict) else None
                finish = choices[0].get("finish_reason")
            usable = isinstance(content, str) and bool(content.strip()) and re.search(r"\b4\b", content) and finish != "length"
            scope = classify_rate_limit(status, headers, message)
            error_type = (raw_error.get("type") or "") if status != 200 and isinstance(raw_error, dict) else ""
            if status == 401 or error_type == "credential_pool_exhausted" or scope in {
                    "shared_quota", "short_term_rate_limit", "local_litellm_limit",
                    "unknown_hourly_quota_scope", "unknown_rate_limit", "credential_pool_exhausted"}:
                raise FatalProbeError(f"Model probing stopped safely: HTTP {status}, category={scope}, "
                                      f"provider_error_type={error_type or 'unknown'}.")
            outcome = {"model": model, "status": "available" if usable else f"unavailable: HTTP {status}" if status != 200 else "unavailable: unusable response",
                       "response_time_s": elapsed, "http_status": status, "rate_limit_category": scope,
                       "finish_reason": finish, "input_tokens": ((data.get("usage") or {}).get("prompt_tokens") if isinstance(data, dict) else None),
                       "output_tokens": ((data.get("usage") or {}).get("completion_tokens") if isinstance(data, dict) else None)}
            results.append(outcome)
            if usable:
                print(f"[Model selection] Selected {model}", flush=True)
                return model, {"mode": mode, "selected_model": model, "models_tested": results}
            print(f"[Model selection] {outcome['status']}", flush=True)
        except FatalProbeError:
            raise
        except asyncio.TimeoutError:
            elapsed = round(time.monotonic() - started, 3)
            results.append({"model": model, "status": f"timed out after {timeout_s:g} seconds",
                            "response_time_s": elapsed})
            print(f"[Model selection] Timed out after {timeout_s:g} seconds", flush=True)
        except Exception as exc:  # provider and transport failures are summarized, never secret values
            elapsed = round(time.monotonic() - started, 3)
            category = type(exc).__name__
            results.append({"model": model, "status": f"unavailable: {category}", "response_time_s": elapsed})
            print(f"[Model selection] Unavailable: {category}", flush=True)
    details = "; ".join(f"{r['model']}: {r['status']}" for r in results)
    raise RuntimeError(f"No configured TUDA GPT2 agent model passed its availability probe. {details}")


def write_run_metadata(path: Path, payload: dict) -> None:
    """Atomically store model selection data without credential material."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def load_experiment_env() -> dict[str, str]:
    """Read the local experiment dotenv without modifying process environment or echoing secrets."""
    env_file = Path(__file__).resolve().parents[1] / ".env"
    values = {}
    if env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def ensure_explicit_model_registered(model: str) -> None:
    """Register a valid, non-preference-list TUDA model in LiteLLM's model database on demand."""
    if model in MODELS:
        return
    if not re.fullmatch(r"(?:gwdg|hessian\.ai)/[A-Za-z0-9._-]+", model):
        raise ValueError("Explicit TUDA model IDs must use the gwdg/ or hessian.ai/ provider namespace.")
    configured = load_experiment_env()
    client_env = Path(os.environ.get("LITELLM_CLIENT_ENV", Path(__file__).with_name(".env.client")))
    if client_env.is_file():
        for line in client_env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                configured.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    base = (configured.get("LITELLM_BASE_URL") or "http://127.0.0.1:4000").rstrip("/")
    virtual = configured.get("LITELLM_VIRTUAL_KEY", "")
    master = configured.get("LITELLM_MASTER_KEY", "")
    if not virtual or not master:
        raise RuntimeError("Dynamic explicit models require the scoped LiteLLM key and master key configuration.")

    def request(method: str, path: str, key: str, payload=None):
        req = urllib.request.Request(base + path,
            data=json.dumps(payload).encode() if payload is not None else None,
            method=method, headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=15) as response:
                data = response.read()
                return response.status, json.loads(data) if data else {}
        except urllib.error.HTTPError as error:
            data = error.read()
            try:
                body = json.loads(data)
            except ValueError:
                body = {"error": "unparseable gateway error"}
            return error.code, body

    status, info = request("GET", "/key/info", virtual)
    key_info = info.get("info", {}) if isinstance(info, dict) else {}
    if status != 200 or not isinstance(key_info.get("models"), list):
        raise RuntimeError(f"Could not inspect scoped LiteLLM model permissions (HTTP {status}).")
    visible = key_info["models"]
    if model not in visible:
        status, available = request("GET", "/v1/models", master)
        available_models = {entry.get("id") for entry in available.get("data", [])} if isinstance(available, dict) else set()
        if status != 200:
            raise RuntimeError(f"Could not inspect LiteLLM model registry (HTTP {status}).")
        if model not in available_models:
            status, _result = request("POST", "/model/new", master, {"model_name": model,
                "litellm_params": {"model": "openai/" + model, "api_base": "http://tuda-router:8001/v1",
                                   "api_key": "os.environ/LITELLM_MASTER_KEY", "timeout": 180, "max_retries": 0}})
            if status != 200:
                raise RuntimeError(f"Could not register explicit TUDA model {model} in LiteLLM (HTTP {status}).")
        status, _ = request("POST", "/key/update", master,
                            {"key": virtual, "models": [*visible, model]})
        if status != 200:
            raise RuntimeError(f"Could not grant the scoped LiteLLM key access to explicit model {model} (HTTP {status}).")


async def tool_call_smoke(model: str, transport: ProbeTransport | None = None) -> dict:
    """Verify the selected provider model returns a well-formed tool call through LiteLLM."""
    call = transport or _gateway_probe
    body = {
        "model": model,
        "messages": [{"role": "user", "content": "Call the report_sum tool with a=2 and b=2."}],
        "tools": [{"type": "function", "function": {"name": "report_sum",
                   "description": "Report the sum of two numbers.", "parameters": {
                       "type": "object", "properties": {"a": {"type": "integer"}, "b": {"type": "integer"}},
                       "required": ["a", "b"], "additionalProperties": False}}}],
        "tool_choice": "required", "max_tokens": 256, "reasoning_effort": "low", "stream": False,
        "metadata": {"purpose": "availability_tool_smoke", "probe": True},
    }
    status, _headers, data = await asyncio.wait_for(call(model, body, 100), timeout=100)
    choices = data.get("choices") if isinstance(data, dict) else None
    message = choices[0].get("message", {}) if choices else {}
    tools = message.get("tool_calls", []) if isinstance(message, dict) else []
    ok = status == 200 and bool(tools) and tools[0].get("function", {}).get("name") == "report_sum"
    if not ok:
        raise RuntimeError(f"Selected model {model} failed the Deep Agents/LiteLLM tool-calling smoke test (HTTP {status}).")
    usage = (data.get("usage") or {}) if isinstance(data, dict) else {}
    return {"status": "passed", "model": model, "input_tokens": usage.get("prompt_tokens"),
            "output_tokens": usage.get("completion_tokens")}


async def deep_agents_tool_call_smoke(model: str) -> dict:
    """Run one pure in-memory tool through the same Deep Agents model factory as pipeline agents."""
    import sys
    from pathlib import Path
    harness_src = Path(__file__).resolve().parents[1] / "deepagents_harness" / "src"
    if str(harness_src) not in sys.path:
        sys.path.insert(0, str(harness_src))
    from deepagents import create_deep_agent
    from langchain_core.tools import tool
    from lr_deepagents.model_factory import make_model
    from types import SimpleNamespace

    called = []

    @tool
    def report_sum(a: int, b: int) -> str:
        """Return the sum of two integers."""
        called.append((a, b))
        return str(a + b)

    agent = create_deep_agent(model=make_model(SimpleNamespace(timeout_seconds=45), role="author"),
                              tools=[report_sum])
    async def run_agent():
        async for update in agent.astream(
                {"messages": [{"role": "user", "content": "Use report_sum with a=2 and b=2."}]},
                config={"recursion_limit": 12}, stream_mode="updates"):
            if isinstance(update, dict):
                for node in update.values():
                    if isinstance(node, dict):
                        # The pure local tool is the definitive compatibility assertion.
                        _ = node.get("messages", [])
    await asyncio.wait_for(run_agent(), timeout=100)
    if called != [(2, 2)]:
        raise RuntimeError(f"Deep Agents tool-calling smoke test failed for {model}; tool was not called exactly once.")
    return {"status": "passed", "model": model, "tool_name": "report_sum", "tool_calls": len(called)}


def select_for_pipeline_run(state: dict, state_path: Path) -> str:
    """Resolve once for a persisted run, preserving the model on every resume."""
    model_key = "selected_agent_model"
    configured = load_experiment_env()
    env = dict(os.environ)
    env.update(configured)
    aliases = validate_credentials(env)
    mode_value = (os.environ.get("TUDAGPT2_AGENT_MODEL") or configured.get("TUDAGPT2_AGENT_MODEL") or "auto").strip()
    timeout_s = float(env.get("TUDAGPT2_MODEL_PROBE_TIMEOUT_SECONDS") or "100")
    if not (1 <= timeout_s <= 100):
        raise ValueError("TUDAGPT2_MODEL_PROBE_TIMEOUT_SECONDS must be between 1 and 100 seconds.")
    prior_model = state.get(model_key)
    explicit_change = prior_model and mode_value.lower() != "auto" and mode_value != prior_model
    if prior_model and not explicit_change:
        return prior_model
    if mode_value.lower() != "auto":
        ensure_explicit_model_registered(mode_value)
    model, metadata = asyncio.run(select_model(mode="auto" if mode_value.lower() == "auto" else "explicit",
                                               explicit_model=mode_value, timeout_s=timeout_s))
    keys = ("LR_RUN_ID", "LR_STAGE", "LR_SELECTED_AGENT_MODEL")
    previous = {key: os.environ.get(key) for key in keys}
    os.environ.setdefault("LR_RUN_ID", str(state.get("run_id") or "model-selection"))
    os.environ["LR_STAGE"] = "model_selection"
    os.environ["LR_SELECTED_AGENT_MODEL"] = model
    try:
        smoke = asyncio.run(deep_agents_tool_call_smoke(model))
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    metadata.update({"active_credential_alias": aliases[0], "tool_call_smoke": smoke,
                     "probe_kind": "availability and tool smoke probes", "locked_for_run": True,
                     "explicit_checkpoint_model_change": bool(explicit_change),
                     "previous_selected_model": prior_model if explicit_change else None})
    state[model_key] = model
    state_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_state = state_path.with_suffix(state_path.suffix + ".tmp")
    tmp_state.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    tmp_state.replace(state_path)
    write_run_metadata(state_path.parent / "model-selection.json", metadata)
    return model
