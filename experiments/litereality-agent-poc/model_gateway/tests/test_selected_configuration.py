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
    assert models["vision"]["model"] == "openai/hessian.ai/Qwen3.8-27B"
    assert models["coding"]["api_base"] == models["vision"]["api_base"] == \
        "https://tudagpt2.hrz.tu-darmstadt.de/api"
    assert models["coding"]["api_key"] == models["vision"]["api_key"] == "os.environ/TUDAGPT2_API_KEY"
    for role in ("author", "materials", "refine", "procedural"):
        assert models[role]["model"] == models["coding"]["model"]
    for role in ("critic", "classify", "chair-judge", "completeness"):
        assert models[role]["model"] == models["vision"]["model"]
    assert not config["router_settings"].get("fallbacks")
    assert all("openrouter" not in str(entry).lower() for entry in config["model_list"])


def test_gateway_compose_never_receives_openrouter_key():
    compose = yaml.safe_load((GATEWAY / "docker-compose.yml").read_text(encoding="utf-8"))
    environment = compose["services"]["litellm"]["environment"]
    assert "TUDAGPT2_API_KEY" in environment
    assert "OPENROUTER_API_KEY" not in environment


def test_admin_scopes_virtual_keys_to_role_aliases_only():
    import sys

    sys.path.insert(0, str(GATEWAY))
    import gateway_admin

    assert set(gateway_admin.ROLE_ALIASES) == {
        "coding", "vision", "author", "materials", "critic", "refine", "procedural",
        "classify", "chair-judge", "completeness",
    }
    assert not any(name.startswith("or/") for name in gateway_admin.ROLE_ALIASES)
