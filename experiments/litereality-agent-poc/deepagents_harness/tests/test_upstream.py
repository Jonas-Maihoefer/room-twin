"""Tests gegen den echten LiteReality-Agent (werden übersprungen, wenn er nicht installiert ist)."""

import pytest
from langchain_core.messages import AIMessage

pytest.importorskip("litereality_agent")

from litereality_agent.agent import providers  # noqa: E402
from litereality_agent.agent.providers import base  # noqa: E402
from litereality_agent.agent.tools import build_default_registry  # noqa: E402

from lr_deepagents.capability_tools import make_capability_tools  # noqa: E402
from lr_deepagents.harness import DeepAgentsHarness  # noqa: E402
from lr_deepagents.register import NAME, install  # noqa: E402

from .test_harness import Fake, aufruf, sammle  # noqa: E402

NAMEN = ("render", "critic", "select_views", "grid", "fetch_material", "check_collisions")


def test_real_registry_tools_become_langchain_tools(tmp_path):
    tools = make_capability_tools(build_default_registry(), NAMEN, tmp_path)
    assert [t.name for t in tools] == [f"mcp__cap__{n}" for n in NAMEN]
    assert all(t.description and t.args_schema for t in tools)


def test_real_session_spec_runs_through_harness(tmp_path):
    spec = base.SessionSpec(prompt="go", cwd=tmp_path)
    modell = Fake(messages=iter([aufruf("Write", {"file_path": "Room.py", "content": "x=1"}, "c1"), AIMessage(content="fertig")]))
    import asyncio

    out = asyncio.run(sammle(DeepAgentsHarness(lambda s: modell), spec))
    assert (tmp_path / "Room.py").read_text() == "x=1"
    assert isinstance(out[-1], base.SessionResult) and out[-1].result == "fertig"


def test_install_makes_deepagents_selectable(monkeypatch, tmp_path):
    original = providers.resolve
    monkeypatch.setattr(base, "PROVIDERS", base.PROVIDERS)
    monkeypatch.setattr(providers, "resolve", original)
    for role in ("AUTHOR", "PROCEDURAL", "MATERIALS", "QUALITY", "REFINE"):
        monkeypatch.delenv(f"LR_{role}_PROVIDER", raising=False)
    install(lambda spec: None)
    monkeypatch.setenv("LR_AGENT_PROVIDER", NAME)
    harness = providers.resolve("author")
    assert isinstance(harness, DeepAgentsHarness)
    monkeypatch.setenv("LR_SELECTED_AGENT_MODEL", "gwdg/glm-5.3")
    spec = base.SessionSpec(prompt="test", cwd=tmp_path)
    assert harness.effective_model(spec) == "gwdg/glm-5.3"
    monkeypatch.setenv("LR_AGENT_PROVIDER", "codex")
    assert providers.resolve("author").name == "codex"


def test_describe_accepts_our_harness(tmp_path):
    spec = base.SessionSpec(prompt="go", cwd=tmp_path)
    zeile = providers.describe(DeepAgentsHarness(lambda s: None), spec)
    assert "provider=deepagents" in zeile and "WARNING" not in zeile


async def test_sdk_server_in_extra_mcp_becomes_tool(tmp_path):
    from claude_agent_sdk import create_sdk_mcp_server, tool

    @tool("render_object", "Build and render", {})
    async def render_object(args):
        return {"content": [{"type": "text", "text": "montage.png"}], "is_error": False}

    server = create_sdk_mcp_server(name="obj", version="1.0.0", tools=[render_object])
    spec = base.SessionSpec(
        prompt="go", cwd=tmp_path, extra_mcp={"obj": server}, extra_allowed=("mcp__obj__render_object",)
    )
    modell = Fake(messages=iter([aufruf("mcp__obj__render_object", {}, "c1"), AIMessage(content="fertig")]))
    out = await sammle(DeepAgentsHarness(lambda s: modell), spec)
    ergebnisse = [b for m in out[:-1] for b in m.content if type(b).__name__ == "ToolResultBlock"]
    assert ergebnisse and "montage.png" in str(ergebnisse[0].content) and not ergebnisse[0].is_error
    assert out[-1].result == "fertig"
