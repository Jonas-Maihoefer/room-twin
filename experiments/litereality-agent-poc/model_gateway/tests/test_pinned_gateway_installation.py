"""The CI checkout is the exact upstream pin and has had the combined installer applied."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GATEWAY = ROOT / "model_gateway"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(GATEWAY))


def test_combined_installation_contains_gateway_patches(monkeypatch):
    checkout_value = os.environ.get("LITEREALITY_UPSTREAM_CHECKOUT")
    if not checkout_value:
        pytest.fail("LITEREALITY_UPSTREAM_CHECKOUT is required for pinned install regression checks")
    checkout = Path(checkout_value)
    package = checkout / "src" / "litereality_agent"
    expected = {
        package / "models" / "gateway_vlm.py": "issue #29: routed through the litellm gateway",
        package / "agent" / "tools" / "_vlm.py": "issue #29: routed through the litellm gateway",
        package / "pipeline" / "scene_init" / "ingest" / "references" / "image_gen.py": "room-twin: openrouter flux",
        package / "pipeline" / "scene_init" / "reconstruct" / "classify" / "classify_complexity.py": "issue #29: routed through the litellm gateway",
        checkout / "models.env": "room-twin: explicit gateway and provider defaults",
    }
    for path, marker in expected.items():
        assert path.is_file()
        text = path.read_text(encoding="utf-8")
        assert marker in text.lower()
    assert 'LR_AGENT_PROVIDER:-deepagents' in (checkout / "models.env").read_text(encoding="utf-8")
    assert 'LR_IMAGE_PROVIDER:-openrouter' in (checkout / "models.env").read_text(encoding="utf-8")
