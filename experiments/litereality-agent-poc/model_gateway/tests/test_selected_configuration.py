"""Offline assertions for the active PoC model routing and credential boundaries."""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
GATEWAY = ROOT / "model_gateway"


def test_gateway_routes_only_to_the_selected_tuda_models():
    config = yaml.safe_load((GATEWAY / "litellm_config.yaml").read_text(encoding="utf-8"))
    models = {entry["model_name"]: entry["litellm_params"] for entry in config["model_list"]}
    assert models["coding"]["model"] == "openai/gwdg/deepseek-v4-flash-0731"
    assert models["vision"]["model"] == "openai/gwdg/qwen3.5-397b-a17b"
    assert models["vision-multi"]["model"] == "openai/gwdg/qwen3.5-397b-a17b"
    assert models["vision"]["model"] == models["vision-multi"]["model"]
    assert models["vision"]["max_tokens"] == models["vision-multi"]["max_tokens"] == 16384
    assert models["vision"]["timeout"] == models["vision-multi"]["timeout"] == 360
    assert "max_tokens" not in models["coding"]
    assert all("max_tokens" not in models[role] for role in
               ("author", "materials", "refine", "procedural"))
    assert models["coding"]["api_base"] == models["vision"]["api_base"] == models["vision-multi"]["api_base"] == \
        "http://tuda-router:8001/v1"
    assert models["coding"]["api_key"] == models["vision"]["api_key"] == \
        models["vision-multi"]["api_key"] == "os.environ/LITELLM_MASTER_KEY"
    for role in ("author", "materials", "refine", "procedural"):
        assert models[role]["model"] == models["coding"]["model"]
    for role in ("critic", "classify", "chair-judge", "completeness"):
        assert models[role]["model"] == models["vision"]["model"]
    assert not config["router_settings"].get("fallbacks")
    assert config["router_settings"]["num_retries"] == 0
    assert all("openrouter" not in str(entry).lower() for entry in config["model_list"])
    from resilience import MODELS
    assert [entry["model_name"] for entry in config["model_list"] if entry["model_name"] in MODELS] == MODELS
    assert all(next(entry for entry in config["model_list"] if entry["model_name"] == model)
               ["litellm_params"]["api_key"] == "os.environ/LITELLM_MASTER_KEY" for model in MODELS)


def test_gateway_compose_never_receives_openrouter_key():
    compose = yaml.safe_load((GATEWAY / "docker-compose.yml").read_text(encoding="utf-8"))
    environment = compose["services"]["litellm"]["environment"]
    provider_env = compose["services"]["tuda-router"]["environment"]
    assert all(f"TUDAGPT2_API_KEY_{index}" in provider_env for index in range(1, 4))
    assert not any(key.startswith("TUDAGPT2_API_KEY") for key in environment)
    assert "OPENROUTER_API_KEY" not in environment


def test_admin_scopes_virtual_keys_to_role_aliases_only():
    import sys

    sys.path.insert(0, str(GATEWAY))
    import gateway_admin

    from resilience import MODELS
    assert set(gateway_admin.ROLE_ALIASES) == {
        "coding", "vision", "vision-multi", "author", "materials", "critic", "refine", "procedural",
        "classify", "chair-judge", "completeness", *MODELS,
    }
    assert not any(name.startswith("or/") for name in gateway_admin.ROLE_ALIASES)


def test_existing_key_migration_adds_multi_alias_and_removes_tuda_budget(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(GATEWAY))
    import gateway_admin

    env_file, client_file = tmp_path / ".env", tmp_path / ".env.client"
    env_file.write_text("LITELLM_MASTER_KEY=sk-master-test\n")
    client_file.write_text("LITELLM_VIRTUAL_KEY=sk-virtual-test\n")
    calls = []
    def fake_call(method, path, key, body=None, secrets=None):
        calls.append((method, path, body))
        if path == "/key/info":
            return 200, {"info": {"tpm_limit": None, "rpm_limit": 30,
                                   "max_parallel_requests": 4}}
        return 200, {}
    monkeypatch.setattr(gateway_admin, "call", fake_call)
    monkeypatch.setattr(sys, "argv", ["gateway_admin.py", "update-limits", "--env", str(env_file),
                                       "--client-env", str(client_file)])
    assert gateway_admin.main() == 0
    method, path, body = calls[0]
    assert (method, path) == ("POST", "/key/update")
    assert body["max_budget"] is None and "vision-multi" in body["models"]
    assert body["tpm_limit"] is None
    assert calls[1][0:2] == ("GET", "/key/info")


def test_optional_tpm_limit_can_be_set_explicitly(tmp_path, monkeypatch):
    import sys
    sys.path.insert(0, str(GATEWAY))
    import gateway_admin

    env_file, client_file = tmp_path / ".env", tmp_path / ".env.client"
    env_file.write_text("LITELLM_MASTER_KEY=sk-master-test\n")
    client_file.write_text("LITELLM_VIRTUAL_KEY=sk-virtual-test\n")
    calls = []
    def fake_call(method, path, key, body=None, secrets=None):
        calls.append((method, path, body))
        return (200, {"info": {"tpm_limit": 12345, "rpm_limit": 30,
                                "max_parallel_requests": 4}} if path == "/key/info" else {})
    monkeypatch.setattr(gateway_admin, "call", fake_call)
    monkeypatch.setattr(sys, "argv", ["gateway_admin.py", "update-limits", "--env", str(env_file),
                                       "--client-env", str(client_file), "--tpm", "12345"])
    assert gateway_admin.main() == 0
    assert calls[0][2]["tpm_limit"] == 12345
