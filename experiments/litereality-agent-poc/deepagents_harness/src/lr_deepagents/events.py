"""Übersetzt LangChain-Nachrichten in den Ereignisstrom von LiteReality-Agent."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage

try:
    from litereality_agent.agent.providers.base import (
        AgentMessage,
        TextBlock,
        ToolResultBlock,
        ToolUseBlock,
    )
except ImportError:  # Ersatz mit denselben Feldern, wenn Upstream nicht installiert ist

    @dataclass
    class TextBlock:
        text: str

    @dataclass
    class ToolUseBlock:
        id: str
        name: str
        input: dict

    @dataclass
    class ToolResultBlock:
        tool_use_id: str
        content: Any
        is_error: bool = False

    @dataclass
    class AgentMessage:
        content: list = field(default_factory=list)
        raw: Any = None


# Holt den Text aus str- oder Listen-Inhalt (Werkzeug-Teile kommen über tool_calls).
def _text_von(content) -> str:
    if isinstance(content, str):
        return content
    teile = []
    for teil in content or []:
        if isinstance(teil, str):
            teile.append(teil)
        elif isinstance(teil, dict) and teil.get("type") == "text":
            teile.append(teil.get("text", ""))
    return "".join(teile)


# Fehler = status "error" oder Text beginnt mit "Error:".
def ist_fehler(nachricht: ToolMessage) -> bool:
    if getattr(nachricht, "status", None) == "error":
        return True
    return isinstance(nachricht.content, str) and nachricht.content.startswith("Error:")


# AIMessage -> TextBlock + ToolUseBlocks; ToolMessage -> ToolResultBlock; sonst None.
def uebersetze_nachricht(nachricht) -> AgentMessage | None:
    if isinstance(nachricht, AIMessage):
        bloecke = []
        text = _text_von(nachricht.content)
        if text:
            bloecke.append(TextBlock(text=text))
        for aufruf in nachricht.tool_calls or []:
            bloecke.append(
                ToolUseBlock(id=aufruf.get("id") or "", name=aufruf["name"], input=aufruf.get("args") or {})
            )
        return AgentMessage(content=bloecke, raw=nachricht)
    if isinstance(nachricht, ToolMessage):
        block = ToolResultBlock(
            tool_use_id=nachricht.tool_call_id,
            content=nachricht.content,
            is_error=ist_fehler(nachricht),
        )
        return AgentMessage(content=[block], raw=nachricht)
    return None


# Übersetzt einen stream_mode="updates"-Schritt; Knoten ohne "messages" werden übersprungen.
def uebersetze_update(update: dict) -> list[AgentMessage]:
    ergebnis = []
    for daten in update.values():
        if not isinstance(daten, dict) or "messages" not in daten:
            continue
        nachrichten = getattr(daten["messages"], "value", daten["messages"])
        if not isinstance(nachrichten, (list, tuple)):
            nachrichten = [nachrichten]
        for nachricht in nachrichten:
            uebersetzt = uebersetze_nachricht(nachricht)
            if uebersetzt is not None:
                ergebnis.append(uebersetzt)
    return ergebnis
