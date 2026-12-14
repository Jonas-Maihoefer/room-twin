from __future__ import annotations

import asyncio
import concurrent.futures
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import resilience


def test_credentials_preserve_numeric_order_deduplicate_and_allow_legacy():
    values = {"TUDAGPT2_API_KEY_1": "alpha", "TUDAGPT2_API_KEY_2": "alpha",
              "TUDAGPT2_API_KEY_3": "beta", "TUDAGPT2_API_KEY": "legacy"}
    assert resilience.configured_credentials(values) == [
        ("TUDAGPT2_API_KEY_1", "alpha"), ("TUDAGPT2_API_KEY_3", "beta")]
    assert resilience.validate_credentials(values) == ["TUDAGPT2_API_KEY_1", "TUDAGPT2_API_KEY_3"]
    assert resilience.configured_credentials({"TUDAGPT2_API_KEY_2": "only-two"}) == [
        ("TUDAGPT2_API_KEY_2", "only-two")]
    assert resilience.configured_credentials({"TUDAGPT2_API_KEY": "legacy"}) == [
        ("TUDAGPT2_API_KEY", "legacy")]
    with pytest.raises(ValueError, match="at least one"):
        resilience.validate_credentials({})


def test_rate_limit_scope_controls_eligibility_for_credential_failover():
    msg = "hourly request limit reached"
    assert resilience.classify_rate_limit(429, {"x-ratelimit-scope": "key"}, msg) == "credential_hourly_quota"
    assert resilience.classify_rate_limit(429, {"x-ratelimit-scope": "user"}, msg) == "shared_quota"
    assert resilience.classify_rate_limit(429, {}, msg) == "unknown_hourly_quota_scope"
    assert resilience.classify_rate_limit(429, {}, "Too many requests; retry after 1 seconds") == "short_term_rate_limit"
    assert resilience.classify_rate_limit(429, {"x-ratelimit-scope": "key"}, "request limit reached in 10 seconds") == "short_term_rate_limit"
    assert resilience.classify_rate_limit(429, {}, "LiteLLM virtual key RPM limit") == "local_litellm_limit"


def test_router_rotates_only_explicit_key_hourly_quota_and_coordinates_threads(monkeypatch):
    import tuda_router as router

    monkeypatch.setattr(router, "KEYS", [("TUDAGPT2_API_KEY_1", "secret-a"),
                                           ("TUDAGPT2_API_KEY_2", "secret-b")])
    monkeypatch.setattr(router, "UNAVAILABLE", {})
    first = router._choose()
    assert first == ("TUDAGPT2_API_KEY_1", "secret-a")
    assert not router._key_quota(429, {"x-ratelimit-scope": "user"}, "hourly request limit reached")
    assert router._key_quota(429, {"x-ratelimit-scope": "key"}, "hourly request limit reached")
    assert not router._key_quota(429, {"x-ratelimit-scope": "key"}, "request limit reached in 10 seconds")
    router._block(first[0], 9999999999, "key hourly quota")
    assert router._choose() == ("TUDAGPT2_API_KEY_2", "secret-b")
    monkeypatch.setattr(router, "KEYS", [*router.KEYS, ("TUDAGPT2_API_KEY_3", "secret-c")])
    router._block("TUDAGPT2_API_KEY_2", 9999999999, "key hourly quota")
    assert router._choose() == ("TUDAGPT2_API_KEY_3", "secret-c")
    router._block("TUDAGPT2_API_KEY_3", 9999999999, "key hourly quota")
    assert router._choose() is None
    assert "secret-a" not in str(router.UNAVAILABLE)


def test_concurrent_requests_skip_a_shared_unavailable_credential(monkeypatch):
    import tuda_router as router
    monkeypatch.setattr(router, "KEYS", [("TUDAGPT2_API_KEY_1", "secret-a"),
                                           ("TUDAGPT2_API_KEY_2", "secret-b")])
    monkeypatch.setattr(router, "UNAVAILABLE", {})
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        first_wave = list(pool.map(lambda _n: router._choose(), range(8)))
    assert all(choice == first_wave[0] for choice in first_wave)
    router._block("TUDAGPT2_API_KEY_1", 9999999999, "key hourly quota")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        next_wave = list(pool.map(lambda _n: router._choose(), range(8)))
    assert all(choice == ("TUDAGPT2_API_KEY_2", "secret-b") for choice in next_wave)


def test_provider_failover_reuses_identical_model_messages_tools_and_parameters():
    import tuda_router as router
    payload = {"model": "gwdg/glm-5.3", "messages": [{"role": "user", "content": "same"}],
               "tools": [{"type": "function", "function": {"name": "probe", "parameters": {}}}],
               "temperature": 0, "max_tokens": 33, "metadata": {"run_id": "same-run"}}
    body = json.dumps(payload, separators=(",", ":")).encode()
    first = router._provider_request(body, "secret-a")
    second = router._provider_request(body, "secret-b")
    assert first.data == second.data == body
    assert json.loads(second.data) == payload
    assert first.get_header("Authorization") != second.get_header("Authorization")


def test_duplicate_router_credentials_are_collapsed(monkeypatch):
    import importlib
    import tuda_router as router

    monkeypatch.setattr(router, "KEYS", [])
    entries = [("TUDAGPT2_API_KEY_1", "same"), ("TUDAGPT2_API_KEY_2", "same"),
               ("TUDAGPT2_API_KEY_3", "other")]
    deduped = []
    for alias, value in entries:
        if value and all(existing != value for _, existing in deduped):
            deduped.append((alias, value))
    assert deduped == [("TUDAGPT2_API_KEY_1", "same"), ("TUDAGPT2_API_KEY_3", "other")]


def test_model_preference_order_and_stop_on_first_usable_response():
    calls = []

    async def transport(model, body, timeout):
        calls.append(model)
        assert body["max_tokens"] == 256
        if model.startswith("gwdg/deepseek-"):
            assert body["reasoning_effort"] == "low"
        else:
            assert "reasoning_effort" not in body
        if model == resilience.MODELS[0]:
            return 503, {}, {"error": {"message": "service unavailable"}}
        return 200, {}, {"choices": [{"message": {"content": "4"}, "finish_reason": "stop"}],
                         "usage": {"prompt_tokens": 9, "completion_tokens": 1}}

    selected, metadata = asyncio.run(resilience.select_model(transport=transport))
    assert selected == resilience.MODELS[1]
    assert calls == resilience.MODELS[:2]
    assert [r["model"] for r in metadata["models_tested"]] == calls
    assert metadata["models_tested"][0]["http_status"] == 503


def test_http_200_without_final_content_is_unavailable():
    calls = []

    async def transport(model, body, timeout):
        calls.append(model)
        if len(calls) == 1:
            return 200, {}, {"choices": [{"message": {"content": None, "reasoning_content": "4"},
                                           "finish_reason": "length"}]}
        return 200, {}, {"choices": [{"message": {"content": "The answer is 4."}, "finish_reason": "stop"}]}

    selected, metadata = asyncio.run(resilience.select_model(transport=transport))
    assert selected == resilience.MODELS[1]
    assert metadata["models_tested"][0]["status"] == "unavailable: unusable response"


def test_probe_deadline_and_explicit_selection():
    calls = []

    async def transport(model, body, timeout):
        calls.append(model)
        if len(calls) == 1:
            await asyncio.sleep(0.05)
        return 200, {}, {"choices": [{"message": {"content": "4"}, "finish_reason": "stop"}]}

    selected, metadata = asyncio.run(resilience.select_model(timeout_s=0.01, transport=transport))
    assert selected == resilience.MODELS[1]
    assert "timed out" in metadata["models_tested"][0]["status"]
    explicit, result = asyncio.run(resilience.select_model(mode="explicit", explicit_model="other/model",
                                                            transport=transport))
    assert explicit == "other/model" and result["mode"] == "explicit"
    assert calls[-1] == "other/model"


def test_run_selection_is_retained_and_metadata_has_no_key_values(tmp_path, monkeypatch):
    monkeypatch.setattr(resilience, "load_experiment_env", lambda: {
        "TUDAGPT2_API_KEY_1": "secret-one", "TUDAGPT2_API_KEY_2": "secret-two",
        "TUDAGPT2_AGENT_MODEL": "auto", "TUDAGPT2_MODEL_PROBE_TIMEOUT_SECONDS": "100"})
    selected = resilience.MODELS[0]
    async def probe(**kwargs):
        return selected, {"mode": "auto", "selected_model": selected, "models_tested": []}
    async def smoke(model):
        return {"status": "passed", "model": model}
    monkeypatch.setattr(resilience, "select_model", probe)
    monkeypatch.setattr(resilience, "deep_agents_tool_call_smoke", smoke)
    state_path = tmp_path / ".litereality" / "pipeline.json"
    state = {}
    assert resilience.select_for_pipeline_run(state, state_path) == selected
    assert state["selected_agent_model"] == selected
    metadata = state_path.with_name("model-selection.json").read_text()
    assert "TUDAGPT2_API_KEY_1" in metadata
    assert "secret-one" not in metadata and "secret-two" not in metadata
    monkeypatch.setattr(resilience, "select_model", lambda **kwargs: (_ for _ in ()).throw(AssertionError("reprobed")))
    assert resilience.select_for_pipeline_run(state, state_path) == selected


def test_explicit_model_change_reprobes_and_records_prior_model(tmp_path, monkeypatch):
    monkeypatch.setattr(resilience, "load_experiment_env", lambda: {
        "TUDAGPT2_API_KEY_1": "secret-one", "TUDAGPT2_AGENT_MODEL": "auto",
        "TUDAGPT2_MODEL_PROBE_TIMEOUT_SECONDS": "100"})
    monkeypatch.setenv("TUDAGPT2_AGENT_MODEL", "gwdg/glm-5.3")
    async def probe(**kwargs):
        assert kwargs["mode"] == "explicit" and kwargs["explicit_model"] == "gwdg/glm-5.3"
        return "gwdg/glm-5.3", {"mode": "explicit", "selected_model": "gwdg/glm-5.3", "models_tested": []}
    async def smoke(model):
        return {"status": "passed", "model": model}
    monkeypatch.setattr(resilience, "select_model", probe)
    monkeypatch.setattr(resilience, "deep_agents_tool_call_smoke", smoke)
    state = {"selected_agent_model": "gwdg/deepseek-v4.1-flash-1017"}
    path = tmp_path / ".litereality" / "pipeline.json"
    assert resilience.select_for_pipeline_run(state, path) == "gwdg/glm-5.3"
    metadata = json.loads(path.with_name("model-selection.json").read_text())
    assert metadata["explicit_checkpoint_model_change"] is True
    assert metadata["previous_selected_model"] == "gwdg/deepseek-v4.1-flash-1017"


def test_non_preference_explicit_model_is_registered_and_scoped(tmp_path, monkeypatch):
    import urllib.request
    monkeypatch.setattr(resilience, "MODELS", list(resilience.MODELS))
    monkeypatch.setattr(resilience, "load_experiment_env", lambda: {"LITELLM_MASTER_KEY": "master-secret"})
    client_env = tmp_path / ".env.client"
    client_env.write_text("LITELLM_BASE_URL=http://gateway.test\nLITELLM_VIRTUAL_KEY=virtual-secret\n")
    monkeypatch.setenv("LITELLM_CLIENT_ENV", str(client_env))
    calls = []

    class Response:
        status = 200
        def __init__(self, value):
            self.value = value
        def __enter__(self):
            return self
        def __exit__(self, *_args):
            return None
        def read(self):
            return json.dumps(self.value).encode()

    def fake_urlopen(req, timeout):
        payload = json.loads(req.data) if req.data else None
        calls.append((req.get_method(), req.full_url, req.get_header("Authorization"), payload))
        if req.full_url.endswith("/key/info"):
            return Response({"info": {"models": ["coding"]}})
        if req.full_url.endswith("/v1/models"):
            return Response({"data": []})
        if req.full_url.endswith("/model/new") or req.full_url.endswith("/key/update"):
            return Response({"status": "ok"})
        raise AssertionError(req.full_url)

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    resilience.ensure_explicit_model_registered("gwdg/my-valid-model")
    assert [call[1].rsplit("/", 1)[-1] for call in calls] == ["info", "models", "new", "update"]
    model_payload = calls[2][3]
    assert model_payload["model_name"] == "gwdg/my-valid-model"
    assert model_payload["litellm_params"]["model"] == "openai/gwdg/my-valid-model"
    assert calls[3][3]["models"] == ["coding", "gwdg/my-valid-model"]
    with pytest.raises(ValueError, match="provider namespace"):
        resilience.ensure_explicit_model_registered("other/model")
