from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lr_deepagents.model_factory import (
    CODING_MODEL, _last_successful_tool, effective_model, make_model, mark_successful_tool,
)
from lr_deepagents.text_safety import text_only


def test_model_factory_uses_role_and_ignores_legacy_model(tmp_path, monkeypatch):
    client_env = tmp_path / ".env.client"
    client_env.write_text("LITELLM_BASE_URL=http://127.0.0.1:4999\nLITELLM_VIRTUAL_KEY=sk-scoped-test\n")
    monkeypatch.setenv("LITELLM_CLIENT_ENV", str(client_env))
    monkeypatch.delenv("LITELLM_VIRTUAL_KEY", raising=False)
    monkeypatch.delenv("LR_SELECTED_AGENT_MODEL", raising=False)
    monkeypatch.delenv("LR_DEEPSEEK_REASONING_EFFORT", raising=False)
    monkeypatch.setenv("LR_GATEWAY_TIMEOUT_SECONDS", "31")
    model = make_model(SimpleNamespace(model="claude-opus-5", timeout_seconds=10), role="author")

    assert model.model_name == CODING_MODEL
    assert model.openai_api_base == "http://127.0.0.1:4999/v1"
    assert model.request_timeout == 31
    assert model.max_retries == 0
    assert model.max_tokens == 8192
    assert model.reasoning_effort == "high"
    assert model.streaming is True and model.stream_usage is True
    assert effective_model("quality") == CODING_MODEL


def test_model_factory_routes_the_run_locked_provider_model(tmp_path, monkeypatch):
    client_env = tmp_path / ".env.client"
    client_env.write_text("LITELLM_BASE_URL=http://127.0.0.1:4999\nLITELLM_VIRTUAL_KEY=sk-scoped-test\n")
    monkeypatch.setenv("LITELLM_CLIENT_ENV", str(client_env))
    monkeypatch.setenv("LR_SELECTED_AGENT_MODEL", "gwdg/glm-5.3")
    model = make_model(SimpleNamespace(timeout_seconds=10), role="author")
    assert model.model_name == "gwdg/glm-5.3"
    assert effective_model("author") == "gwdg/glm-5.3"
    assert model.reasoning_effort is None


def test_procedural_and_layout_models_get_high_reasoning_and_expanded_budget_by_default(tmp_path, monkeypatch):
    client_env = tmp_path / ".env.client"
    client_env.write_text("LITELLM_BASE_URL=http://127.0.0.1:4999\nLITELLM_VIRTUAL_KEY=sk-scoped-test\n")
    monkeypatch.setenv("LITELLM_CLIENT_ENV", str(client_env))
    monkeypatch.delenv("LR_SELECTED_AGENT_MODEL", raising=False)
    monkeypatch.delenv("LR_DEEPSEEK_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("LR_LAYOUT_DEEPSEEK_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("LR_GATEWAY_MAX_TOKENS", raising=False)
    monkeypatch.delenv("LR_LAYOUT_GATEWAY_MAX_TOKENS", raising=False)
    procedural = make_model(SimpleNamespace(model="legacy", timeout_seconds=10), role="procedural")
    layout = make_model(SimpleNamespace(model="legacy", timeout_seconds=10), role="layout")
    author = make_model(SimpleNamespace(model="legacy", timeout_seconds=10), role="author")
    assert procedural.model_name == author.model_name == CODING_MODEL
    assert procedural.max_tokens == 16384
    assert layout.max_tokens == 16384
    assert author.max_tokens == 8192
    assert procedural.reasoning_effort == "high"
    assert layout.reasoning_effort == "high"

    monkeypatch.setenv("LR_GATEWAY_MAX_TOKENS", "9000")
    overridden = make_model(SimpleNamespace(model="legacy", timeout_seconds=10), role="procedural")
    assert overridden.max_tokens == 9000

    monkeypatch.setenv("LR_LAYOUT_GATEWAY_MAX_TOKENS", "1200")
    layout_override = make_model(SimpleNamespace(model="legacy", timeout_seconds=10), role="layout")
    assert layout_override.max_tokens == 1200

    monkeypatch.setenv("LR_LAYOUT_DEEPSEEK_REASONING_EFFORT", "low")
    layout_effort_override = make_model(SimpleNamespace(model="legacy", timeout_seconds=10), role="layout")
    assert layout_effort_override.reasoning_effort == "low"


def test_empty_token_budget_settings_use_role_defaults(tmp_path, monkeypatch):
    client_env = tmp_path / ".env.client"
    client_env.write_text("LITELLM_BASE_URL=http://127.0.0.1:4999\nLITELLM_VIRTUAL_KEY=sk-scoped-test\n")
    monkeypatch.setenv("LITELLM_CLIENT_ENV", str(client_env))
    monkeypatch.delenv("LR_SELECTED_AGENT_MODEL", raising=False)
    monkeypatch.delenv("LR_DEEPSEEK_REASONING_EFFORT", raising=False)
    monkeypatch.setenv("LR_GATEWAY_MAX_TOKENS", "")
    monkeypatch.setenv("LR_LAYOUT_GATEWAY_MAX_TOKENS", "")

    author = make_model(SimpleNamespace(timeout_seconds=10), role="author")
    layout = make_model(SimpleNamespace(timeout_seconds=10), role="layout")
    procedural = make_model(SimpleNamespace(timeout_seconds=10), role="procedural")
    assert author.max_tokens == 8192
    assert layout.max_tokens == 16384
    assert procedural.max_tokens == 16384


def test_deepseek_reasoning_effort_defaults_high_and_remains_configurable(tmp_path, monkeypatch):
    client_env = tmp_path / ".env.client"
    client_env.write_text("LITELLM_BASE_URL=http://127.0.0.1:4999\nLITELLM_VIRTUAL_KEY=sk-scoped-test\n")
    monkeypatch.setenv("LITELLM_CLIENT_ENV", str(client_env))
    monkeypatch.delenv("LR_SELECTED_AGENT_MODEL", raising=False)
    monkeypatch.delenv("LR_DEEPSEEK_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("LR_LAYOUT_DEEPSEEK_REASONING_EFFORT", raising=False)
    assert make_model(SimpleNamespace(timeout_seconds=10), role="procedural").reasoning_effort == "high"
    assert make_model(SimpleNamespace(timeout_seconds=10), role="layout").reasoning_effort == "high"
    assert make_model(SimpleNamespace(timeout_seconds=10), role="author").reasoning_effort == "high"
    monkeypatch.setenv("LR_DEEPSEEK_REASONING_EFFORT", "high")
    assert make_model(SimpleNamespace(timeout_seconds=10), role="procedural").reasoning_effort == "high"
    monkeypatch.setenv("LR_DEEPSEEK_REASONING_EFFORT", "low")
    assert make_model(SimpleNamespace(timeout_seconds=10), role="procedural").reasoning_effort == "low"
    assert make_model(SimpleNamespace(timeout_seconds=10), role="author").reasoning_effort == "low"
    monkeypatch.setenv("LR_DEEPSEEK_REASONING_EFFORT", "unsupported")
    with pytest.raises(ValueError, match="LR_DEEPSEEK_REASONING_EFFORT"):
        make_model(SimpleNamespace(timeout_seconds=10), role="procedural")


def test_last_successful_tool_progress_is_session_scoped_and_bounded():
    mark_successful_tool("diagnostic-session-a", "Bash")
    mark_successful_tool("diagnostic-session-b", "Write")
    mark_successful_tool("diagnostic-session-a", "R" * 100)

    assert _last_successful_tool("diagnostic-session-a") == "R" * 80
    assert _last_successful_tool("diagnostic-session-b") == "Write"
    assert _last_successful_tool("unknown-session") is None


def test_unknown_role_fails_instead_of_using_session_model():
    with pytest.raises(ValueError, match="unsupported Deep Agents role"):
        effective_model("codex")


def test_text_model_input_strips_multimodal_payloads():
    content = [
        {"type": "image", "base64": "AAAA"},
        "Evidence: data:image/png;base64,AAAAAA==",
    ]
    clean = text_only(content)
    assert "AAAA" not in clean
    assert "image payload omitted" in clean


def test_usage_callback_records_grouped_chat_generations(tmp_path, monkeypatch):
    import json
    from uuid import uuid4

    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    from lr_deepagents.model_factory import _usage_recorder

    records_path = tmp_path / "usage.jsonl"
    monkeypatch.setenv("LR_REQUEST_RECORDS", str(records_path))
    message = AIMessage(
        content="ok",
        tool_calls=[{"name": "Write", "args": {"file_path": "object.py"}, "id": "call1"}],
        usage_metadata={"input_tokens": 11, "output_tokens": 7, "total_tokens": 18,
                        "output_token_details": {"reasoning": 3},
                        "input_token_details": {"cache_read": 2}},
        response_metadata={"model_name": "coding", "finish_reason": "tool_calls"},
    )
    result = LLMResult(generations=[[ChatGeneration(message=message)]])
    _usage_recorder("author").on_llm_end(result, run_id=uuid4())

    record = json.loads(records_path.read_text(encoding="utf-8"))
    assert record["model"] == "gwdg/deepseek-v4-flash-0731"
    assert record["input_tokens"] == 11 and record["output_tokens"] == 7
    assert record["cost_status"] == "known" and record["cost_usd"] == 0
    assert record["pricing_source"] == "TUDA GPT student-access policy (user-configured)"
    assert record["model_turn"] == 1 and record["requested_output_tokens"] == 8192
    assert record["reasoning_tokens"] == 3 and record["cached_tokens"] == 2
    assert record["valid_tool_calls"] == 1 and record["invalid_tool_calls"] == 0
    assert record["finish_reason"] == "tool_calls"
