"""DeepAgentsHarness: der Ersatz für ClaudeHarness / CodexHarness, gebaut auf LangChain Deep Agents."""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack

from deepagents import create_deep_agent
from langchain.agents.middleware import TodoListMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langgraph.errors import GraphRecursionError

from .capability_tools import make_capability_tools
from .events import AgentMessage, TextBlock, ist_fehler, uebersetze_update
from .execution import DockerExecution, make_execution_tool
from .file_tools import make_file_tools
from .guard import LocalRequestLimitRetry, ToolAllowlist, redact_gateway_key_identifier
from .mcp_tools import make_mcp_tools
from .model_factory import mark_successful_tool
from .sandbox import PathPolicy
from .text_safety import text_only
from .validation_tools import make_validation_tools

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
        authoring_session = "render" in spec.capability_tools
        resume_authoring = authoring_session and "author_resume_summary.md" in spec.prompt
        focused_repair = authoring_session and "ROOM TWIN RECOVERY: focused acceptance repair" in spec.prompt
        if resume_authoring or focused_repair:
            # Resume mode has a complete saved finding summary and a known room root.
            # Directory discovery repeatedly wasted model calls without finding acceptance artifacts.
            erlaubt.discard("Glob")
            erlaubt.discard("ls")
        if authoring_session:
            erlaubt.add("Grep")
        execution = None
        if "Bash" in erlaubt:
            execution = DockerExecution(policy, spec.read_roots)
            policy.path_aliases = execution.path_aliases
        try:
            tools = [t for t in make_file_tools(policy)
                     if t.name in erlaubt or (t.name == "analyze_images" and "Read" in erlaubt)]
            if execution:
                tools.append(make_execution_tool(execution))
                if "Read" in erlaubt:
                    # Only fixed upstream checks run with the trusted host integration; agent-authored
                    # code stays offline in Docker and never receives gateway credentials.
                    tools.extend(make_validation_tools(policy))
            if spec.capability_tools:
                tools += make_capability_tools(
                    self._registry_factory(), spec.capability_tools, spec.scene(), execution=execution
                )
            async with AsyncExitStack() as stack:
                tools += await make_mcp_tools(stack, spec.extra_mcp)
                async for nachricht in self._lauf(spec, tools, execution):
                    yield nachricht
        finally:
            if execution:
                execution.close()

    # Der eigentliche Lauf (Agent bauen, streamen, Ergebnis); die MCP-Verbindungen bleiben dafür offen.
    async def _lauf(self, spec, tools, execution=None):

        ergebnis = SessionResult()
        authoring_session = "render" in spec.capability_tools
        resume_authoring = authoring_session and "author_resume_summary.md" in spec.prompt
        focused_repair = authoring_session and "ROOM TWIN RECOVERY: focused acceptance repair" in spec.prompt
        turns = 0
        zu_viele_runden = False
        agent_failure = None
        first_failure = None
        continuations = 0
        tool_call_signatures = {}
        failed_tool_calls = set()
        terminal_tool_failure = False
        letzter_text = ""
        stream = None
        loop = asyncio.get_running_loop()
        deadline = loop.time() + spec.timeout_seconds if spec.timeout_seconds > 0 else None
        while True:
            try:
                agent = create_deep_agent(
                    model=self._model_factory(spec),
                    tools=tools,
                    middleware=[TodoListMiddleware(), LocalRequestLimitRetry(),
                                ToolAllowlist([t.name for t in tools] + ["write_todos"])],
                )
                config = {"recursion_limit": spec.max_turns * SCHRITTE_PRO_RUNDE + RESERVE_SCHRITTE}
                recovery = (
                    (
                        "\n\nContinuation of focused acceptance repair after a truncated model response. "
                        "Directory browsing tools are intentionally unavailable. Use the exact saved assessment "
                        "path already named in the task and one bounded Room.py range for a single reported ID. "
                        "Keep manifest identities, do not delete or hide objects, and make one small Edit. "
                        "If the assessment or relevant source cannot be read, return a concise blocker instead "
                        "of probing paths."
                        if focused_repair else
                        "\n\nSaved-room continuation after a truncated response: tool calls from the incomplete "
                        "turn were not executed. Use the already gathered summary and evidence; do not repeat "
                        "Read or Grep calls. Make one small Room.py edit now, or return a concise reason if the "
                        "finding cannot be addressed safely."
                        if resume_authoring else
                        "\n\nContinuation after an incomplete model turn: the previous response was truncated or "
                        "contained an invalid tool call. That incomplete call was discarded and was not executed. "
                        "The same job workspace persists. Inspect its current files, preserve completed work, and "
                        "continue from there. Use smaller, complete Write/Edit calls and produce the initial build "
                        "recipe early if it is still missing. Do not repeat completed analysis or restart completed work."
                    )
                    if continuations else ""
                )
                prompt = execution.rewrite_prompt(spec.prompt) if execution else spec.prompt
                if resume_authoring:
                    prompt += (
                        "\n\nRoom-twin saved-room continuation: your current workspace is the room directory "
                        "mounted as `/workspace`. Use only the workspace-relative filenames "
                        "`author_resume_summary.md`, `Room.md`, and `Room.py`; never use a host absolute path "
                        "or prepend `output/input/realism_authoring/room`. Read the saved summary once, then "
                        "inspect only a bounded relevant range of `Room.py`. If any tool returns `BLOCKED` or "
                        "`NOT_FOUND`, do not retry that path; stop with a concise reason. Do not repeat a "
                        "successful Read or Grep, search directories, or inspect `validation.json`; the "
                        "external pipeline runs strict validation after this session. Address one evidence-"
                        "supported finding, make one compiling Room.py edit, then use the existing render, "
                        "critic, and collision tools. Preserve all prior assets and scene identities."
                    )
                elif focused_repair:
                    prompt += (
                        "\n\nRoom-twin focused repair: resolve the saved assessment, including structural and "
                        "visual blockers, without changing its manifest identities or validators. Use only the "
                        "exact assessment path and current room workspace. Directory browsing and Bash are not "
                        "available; use one bounded Read of the relevant report and at most two bounded ranges "
                        "from Room.py. Make at most one evidence-backed edit, then run one collision check or "
                        "targeted render. If visual and structural findings conflict, preserve the stricter "
                        "identity/completeness requirement and report the conflict for independent review."
                    )
                elif authoring_session:
                    prompt += (
                        "\n\nRoom-twin authoring recovery: use Grep to locate relevant definitions in long files, "
                        "then read only bounded line ranges. Room.py is a large assembler; do not read it end to "
                        "end or repeat ranges already inspected. Inspect Room.md, the existing preview and the "
                        "surface references before making a focused Room.py change. Save that change early, then "
                        "compile, render and run the required validation tools. Keep model replies and visual "
                        "analysis questions concise, and reuse existing previews and evidence. Never repeat an "
                        "identical tool call after it returns an error. For a missing image path, use Glob with "
                        "the explicit scan root and copy an exact returned path; if no valid path is available, "
                        "stop that analysis and report the missing evidence."
                    )
                if execution:
                    prompt += (
                    "\n\nExecution runs in an isolated Docker container. The writable job directory is /workspace; "
                    "authorized read-only roots are mounted under /inputs/. Use `blender` and `python3`; "
                    "network access is disabled. Use analyze_images with the reference and rendered previews "
                    "as separate image_paths in one call; Qwen returns textual findings, and image content "
                    "is never added to this coding conversation. Unless you explicitly request a detailed "
                    "inspection, ask Qwen for concise, actionable findings about proportions, articulated "
                    "parts, materials, handles/details, and differences from the latest preview.\n\n"
                    "Procedural workflow: analyze the reference and determine dimensions, orientation, "
                    "articulation, and materials; retrieve needed textures; inspect only relevant helper "
                    "functions/examples using Grep and bounded Read ranges; then write a small, functional "
                    "Blender recipe no later than the fourth DeepSeek model turn. After reference, dimensions, "
                    "articulation, and required textures are understood, stop optional exploration and create "
                    "a reference-derived first build. Make complete, incremental Write/Edit calls rather than "
                    "composing one enormous script. Execute it and produce an initial GLB, render and inspect "
                    "that preview, then correct the object and complete every original validation and deliverable. "
                    "The first recipe and GLB are intermediate milestones, never final acceptance. Use "
                    "check_physics on the GLB and check_completeness on the reference plus front/closed/open "
                    "previews. Those trusted tools run the pinned upstream checks outside Docker; do not run "
                    "the physics module or completeness script directly inside the offline container."
                    )
                prompt += recovery
                stream = agent.astream(
                    {"messages": [{"role": "user", "content": text_only(prompt)}]},
                    config=config, stream_mode="updates"
                )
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
                            for call in nachricht.raw.tool_calls or []:
                                args_key = json.dumps(call.get("args") or {}, sort_keys=True,
                                                       ensure_ascii=False, default=str)
                                tool_call_signatures[call.get("id") or ""] = (
                                    call.get("name") or "tool", args_key,
                                )
                        if isinstance(nachricht.raw, ToolMessage) and ist_fehler(nachricht.raw):
                            signature = tool_call_signatures.get(nachricht.raw.tool_call_id)
                            if signature is not None:
                                if signature in failed_tool_calls:
                                    terminal_tool_failure = True
                                    agent_failure = (
                                        f"identical failed tool call repeated ({signature[0]}); "
                                        "stopping this session to preserve the workspace"
                                    )
                                failed_tool_calls.add(signature)
                        if (isinstance(nachricht.raw, ToolMessage)
                                and not ist_fehler(nachricht.raw)):
                            mark_successful_tool(
                                os.environ.get("LR_SESSION_ID"),
                                nachricht.raw.name or "tool",
                            )
                        if isinstance(nachricht.raw, AIMessage):
                            turns += 1
                            raw = nachricht.raw
                            finish = (getattr(raw, "response_metadata", None) or {}).get("finish_reason")
                            invalid = getattr(raw, "invalid_tool_calls", None) or []
                            calls = getattr(raw, "tool_calls", None) or []
                            if finish in {"length", "max_tokens", "MAX_TOKENS"}:
                                agent_failure = f"DeepSeek response truncated at output limit (finish_reason={finish})"
                            elif invalid:
                                agent_failure = f"DeepSeek returned {len(invalid)} invalid or incomplete tool call(s); none executed"
                            elif not calls and not any(
                                isinstance(block, TextBlock) and block.text.strip() for block in nachricht.content
                            ):
                                agent_failure = "DeepSeek returned an empty response without a tool call"
                            for block in nachricht.content:
                                if isinstance(block, TextBlock) and block.text.strip():
                                    letzter_text = block.text
                        if agent_failure:
                            if terminal_tool_failure and isinstance(nachricht.raw, ToolMessage):
                                yield nachricht
                            break
                        yield nachricht
                        if isinstance(nachricht.raw, AIMessage) and nachricht.raw.tool_calls and turns >= spec.max_turns:
                            zu_viele_runden = True
                    if zu_viele_runden or agent_failure or ergebnis.stopped:
                        break
            except GraphRecursionError:
                ergebnis.is_error = True
                ergebnis.stopped = ""
                letzter_text = f"max_turns {spec.max_turns} reached"
            except Exception as fehler:  # noqa: BLE001
                ergebnis.is_error = True
                detail = redact_gateway_key_identifier(str(fehler))
                if "429" in detail or "rate limit" in detail.lower() or "rate_limit" in detail.lower():
                    ergebnis.stopped = "rate limit exhausted; bounded client retries were exhausted"
                    letzter_text = f"rate-limit exhaustion: {detail}"
                elif not detail:
                    letzter_text = (f"{first_failure}; continuation ended unexpectedly without a final response"
                                    if first_failure else
                                    "unexpected agent termination after an empty or incomplete model response")
                else:
                    letzter_text = f"{type(fehler).__name__}: {detail}"
            finally:
                if stream is not None:
                    await stream.aclose()
                    stream = None
            max_continuations = 1
            if (agent_failure and not terminal_tool_failure and continuations < max_continuations
                    and not ergebnis.stopped and not ergebnis.is_error and turns < spec.max_turns):
                continuations += 1
                first_failure = agent_failure
                agent_failure = None
                letzter_text = ""
                continue
            if agent_failure:
                ergebnis.is_error = True
                letzter_text = f"{agent_failure}; bounded continuation exhausted"
            if zu_viele_runden:
                ergebnis.is_error = True
                letzter_text = f"max_turns {spec.max_turns} reached"
            break

        ergebnis.result = letzter_text
        ergebnis.num_turns = turns or None
        if not ergebnis.is_error and not ergebnis.stopped and not letzter_text.strip():
            ergebnis.is_error = True
            ergebnis.result = "unexpected agent termination without a final text response"
        ergebnis.total_cost_usd = None  # unbekannt bleibt unbekannt, nie 0
        yield ergebnis
