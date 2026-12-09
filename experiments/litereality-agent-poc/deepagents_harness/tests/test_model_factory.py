from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from lr_deepagents.model_factory import CODING_MODEL, effective_model, make_model
from lr_deepagents.text_safety import text_only


def test_model_factory_uses_role_and_ignores_legacy_model(tmp_path, monkeypatch):
    client_env = tmp_path / ".env.client"
    client_env.write_text("LITELLM_BASE_URL=http://127.0.0.1:4999\nLITELLM_VIRTUAL_KEY=sk-scoped-test\n")
    monkeypatch.setenv("LITELLM_CLIENT_ENV", str(client_env))
    monkeypatch.delenv("LITELLM_VIRTUAL_KEY", raising=False)
    monkeypatch.setenv("LR_GATEWAY_TIMEOUT_SECONDS", "31")
    model = make_model(SimpleNamespace(model="claude-opus-5", timeout_seconds=10), role="author")

    assert model.model_name == "coding"
    assert model.openai_api_base == "http://127.0.0.1:4999/v1"
    assert model.request_timeout == 31
    assert model.max_retries == 0
    assert model.streaming is True and model.stream_usage is True
    assert effective_model("quality") == CODING_MODEL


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
