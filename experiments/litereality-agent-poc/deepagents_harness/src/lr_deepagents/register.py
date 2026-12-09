"""Hängt DeepAgentsHarness in LiteReality-Agent ein, ohne dessen Code zu ändern."""

from __future__ import annotations

import os

from .harness import DeepAgentsHarness

NAME = "deepagents"


# Macht "deepagents" als Provider wählbar (LR_AGENT_PROVIDER / LR_<ROLLE>_PROVIDER).
# model_factory: Funktion spec -> Chat-Modell (von #29).
def install(model_factory) -> None:
    from litereality_agent import settings as einstellungen
    from litereality_agent.agent import providers
    from litereality_agent.agent.providers import base

    if NAME not in base.PROVIDERS:
        base.PROVIDERS = (*base.PROVIDERS, NAME)
        providers.PROVIDERS = base.PROVIDERS
    klasse = getattr(einstellungen, "LiteRealitySettings", None)
    if klasse is not None and NAME not in getattr(klasse, "AGENT_PROVIDERS", ()):
        klasse.AGENT_PROVIDERS = (*getattr(klasse, "AGENT_PROVIDERS", ()), NAME)

    if getattr(providers.resolve, "_lr_deepagents", False):
        return
    original = providers.resolve

    # Gibt unsere Harness zurück, wenn sie gewählt ist; sonst wie bisher.
    def resolve(role: str = "", override: str | None = None):
        if base.provider_name(role, override) == NAME:
            # role comes from LiteReality's resolver, while SessionSpec.model contains a legacy
            # Claude/Codex model label. Bind the real role here and never route from spec.model.
            factory = lambda spec: model_factory(spec, role=role)
            factory.effective_model = lambda _spec: {
                "author": "gwdg/deepseek-v4-flash-0731",
                "materials": "gwdg/deepseek-v4-flash-0731",
                "quality": "gwdg/deepseek-v4-flash-0731",
                "refine": "gwdg/deepseek-v4-flash-0731",
                "procedural": "gwdg/deepseek-v4-flash-0731",
            }.get(role, "gwdg/deepseek-v4-flash-0731")
            return DeepAgentsHarness(factory)
        return original(role, override)

    resolve._lr_deepagents = True
    providers.resolve = resolve


# Ist "deepagents" per Umgebungsvariable gewählt?
def ist_gewaehlt() -> bool:
    return os.environ.get("LR_AGENT_PROVIDER", "").strip().lower() == NAME
