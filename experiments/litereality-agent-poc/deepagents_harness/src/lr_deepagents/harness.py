"""DeepAgentsHarness: der Ersatz für ClaudeHarness / CodexHarness, gebaut auf LangChain Deep Agents."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack

from deepagents import create_deep_agent
from langchain.agents.middleware import TodoListMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage
from langgraph.errors import GraphRecursionError

from .capability_tools import make_capability_tools
from .events import AgentMessage, TextBlock, uebersetze_update
from .execution import DockerExecution, make_execution_tool
from .file_tools import make_file_tools
from .guard import ToolAllowlist
from .mcp_tools import make_mcp_tools
from .sandbox import PathPolicy
from .text_safety import text_only

try:
    from litereality_agent.agent.providers.base import SessionResult, SessionSpec
except ImportError:  # Ersatz für Betrieb ohne LiteReality-Agent (Tests)
    from dataclasses import dataclass
    from typing import Any

    @dataclass
    class SessionResult:
        result: str = ""
        total_cost_usd: float | None = None
        is_error: bool = False
        num_turns: int | None = None
        stopped: str = ""
        raw: Any = None

    SessionSpec = Any

# recursion_limit ist nur ein Sicherheitsnetz; max_turns wird in run() selbst gezählt.
SCHRITTE_PRO_RUNDE = 4
RESERVE_SCHRITTE = 20
# Immer erlaubt, zusätzlich zu spec.file_tools: eigenes ls (mit Sandbox) und write_todos (Todo-Middleware).
IMMER_ERLAUBT = {"ls"}


# Holt die echte Registry erst bei Bedarf, damit das Paket auch ohne LiteReality-Agent importierbar bleibt.
def _upstream_registry():
    from litereality_agent.agent.tools import build_default_registry

    return build_default_registry()


class DeepAgentsHarness:
    """Agent-Harness auf Basis von LangChain Deep Agents."""

    name = "deepagents"
    # "hooks", "cost" und "skills" fehlen noch (Schritt 6).
    supports = frozenset({"inproc_tools", "restricted", "images", "read_events"})

    # model_factory: Funktion spec -> Chat-Modell (Schnittstelle zu #29, in Tests ein Fake-Modell).
    # registry_factory: liefert die Upstream-Werkzeug-Registry (Standard: build_default_registry von LiteReality-Agent).
    def __init__(self, model_factory: Callable[[SessionSpec], BaseChatModel], registry_factory=None):
        self._model_factory = model_factory
        self._registry_factory = registry_factory or _upstream_registry

    # Never report legacy Claude/Codex labels stored in spec.model as the effective model.
    def effective_model(self, spec: SessionSpec) -> str:
        reporter = getattr(self._model_factory, "effective_model", None)
        return reporter(spec) if reporter else "gateway/coding (DeepSeek)"

    # Führt die Sitzung aus: Ereignisse streamen, am Ende genau ein SessionResult.
    # Zeitlimit -> stopped; max_turns -> selbst gezählt (Fehler); andere Fehler -> is_error.
    async def run(self, spec: SessionSpec) -> AsyncIterator[AgentMessage | SessionResult]:
        if spec.stdio_mcp:
            raise NotImplementedError("stdio_mcp wird nicht unterstützt (nur extra_mcp mit SDK-Server)")

        policy = PathPolicy(spec.cwd, spec.read_roots, spec.read_only)
        erlaubt = set(spec.file_tools) | set(spec.extra_allowed) | IMMER_ERLAUBT
        execution = None
        if "Bash" in erlaubt:
            execution = DockerExecution(policy, spec.read_roots)
            policy.path_aliases = execution.path_aliases
        tools = [t for t in make_file_tools(policy)
                 if t.name in erlaubt or (t.name == "analyze_images" and "Read" in erlaubt)]
        if execution:
            tools.append(make_execution_tool(execution))
        if spec.capability_tools:
            tools += make_capability_tools(
                self._registry_factory(), spec.capability_tools, spec.scene(), execution=execution
            )
        async with AsyncExitStack() as stack:
            tools += await make_mcp_tools(stack, spec.extra_mcp)
            async for nachricht in self._lauf(spec, tools, execution):
                yield nachricht

    # Der eigentliche Lauf (Agent bauen, streamen, Ergebnis); die MCP-Verbindungen bleiben dafür offen.
    async def _lauf(self, spec, tools, execution=None):

        ergebnis = SessionResult()
        turns = 0
        zu_viele_runden = False
        letzter_text = ""
        stream = None
        try:
            agent = create_deep_agent(
                model=self._model_factory(spec),
                tools=tools,
                middleware=[TodoListMiddleware(), ToolAllowlist([t.name for t in tools] + ["write_todos"])],
            )
            config = {"recursion_limit": spec.max_turns * SCHRITTE_PRO_RUNDE + RESERVE_SCHRITTE}
            stream = agent.astream(
                {"messages": [{"role": "user", "content": text_only(
                    execution.rewrite_prompt(spec.prompt) +
                    "\n\nExecution runs in an isolated Docker container. The writable job directory is /workspace; "
                    "authorized read-only roots are mounted under /inputs/. Use `blender` and `python3`; "
                    "network access is disabled. Use analyze_images with the reference and rendered previews "
                    "as separate image_paths in one call; Qwen returns textual findings, and image content "
                    "is never added to this coding conversation."
                    if execution else spec.prompt
                )}]},
                config=config, stream_mode="updates"
            )
            loop = asyncio.get_running_loop()
            deadline = loop.time() + spec.timeout_seconds if spec.timeout_seconds > 0 else None
            while True:
                rest = max(0.0, deadline - loop.time()) if deadline is not None else None
                try:
                    update = await asyncio.wait_for(stream.__anext__(), rest)
                except StopAsyncIteration:
                    break
                except asyncio.TimeoutError:
                    ergebnis.stopped = f"wall time budget {spec.timeout_seconds:g}s reached"
                    break
                for nachricht in uebersetze_update(update):
                    if isinstance(nachricht.raw, AIMessage):
                        turns += 1
                        for block in nachricht.content:
                            if isinstance(block, TextBlock) and block.text.strip():
                                letzter_text = block.text
                    yield nachricht
                    if isinstance(nachricht.raw, AIMessage) and nachricht.raw.tool_calls and turns >= spec.max_turns:
                        zu_viele_runden = True
                if zu_viele_runden:
                    ergebnis.is_error = True
                    letzter_text = f"max_turns {spec.max_turns} reached"
                    break
        except GraphRecursionError:
            ergebnis.is_error = True
            ergebnis.stopped = ""
            letzter_text = f"max_turns {spec.max_turns} reached"
        except Exception as fehler:  # noqa: BLE001
            ergebnis.is_error = True
            letzter_text = f"{type(fehler).__name__}: {fehler}"
        finally:
            if stream is not None:
                await stream.aclose()

        ergebnis.result = letzter_text
        ergebnis.num_turns = turns or None
        ergebnis.total_cost_usd = None  # unbekannt bleibt unbekannt, nie 0
        yield ergebnis
