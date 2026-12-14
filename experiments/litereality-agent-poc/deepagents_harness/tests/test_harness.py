import asyncio
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from lr_deepagents.events import TextBlock, ToolResultBlock, ToolUseBlock
from lr_deepagents.harness import DeepAgentsHarness, SessionResult


@dataclass
class Spec:  # Ersatz für SessionSpec mit denselben Feldnamen
    prompt: str = "go"
    cwd: Path = Path(".")
    read_roots: tuple = ()
    capability_tools: tuple = ()
    extra_mcp: dict = field(default_factory=dict)
    stdio_mcp: dict = field(default_factory=dict)
    read_only: bool = False
    timeout_seconds: float = 0
    extra_allowed: tuple = ()
    file_tools: tuple = ("Read", "Edit", "Write", "Glob")
    model: str | None = None
    max_turns: int = 80
    capability_scene: Path | None = None

    def scene(self):
        return self.capability_scene or self.cwd


class Fake(GenericFakeChatModel):
    def bind_tools(self, tools, **kwargs):
        self.__dict__.setdefault("gesehen", []).append([t.name if hasattr(t, "name") else t["name"] for t in tools])
        return self


def aufruf(name, args, id_):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": id_}])


async def sammle(harness, spec):
    return [m async for m in harness.run(spec)]


def harness_mit(*antworten):
    modell = Fake(messages=iter(antworten))
    return DeepAgentsHarness(lambda spec: modell), modell


async def test_normal_run_streams_events_and_ends_with_one_result(tmp_path):
    h, _ = harness_mit(aufruf("Write", {"file_path": "Room.py", "content": "x=1"}, "c1"), AIMessage(content="fertig"))
    out = await sammle(h, Spec(cwd=tmp_path))
    assert (tmp_path / "Room.py").read_text() == "x=1"
    assert isinstance(out[-1], SessionResult) and len([m for m in out if isinstance(m, SessionResult)]) == 1
    assert out[-1].result == "fertig" and not out[-1].is_error and out[-1].num_turns == 2
    assert out[-1].total_cost_usd is None
    kinds = [type(b) for m in out[:-1] for b in m.content]
    assert kinds == [ToolUseBlock, ToolResultBlock, TextBlock]


async def test_model_only_sees_allowed_tools(tmp_path):
    h, modell = harness_mit(AIMessage(content="ok"))
    await sammle(h, Spec(cwd=tmp_path))
    assert set(modell.gesehen[0]) == {
        "Read", "Edit", "Write", "Glob", "ls", "write_todos", "analyze_images",
    }


async def test_authoring_session_gets_sandboxed_grep_for_large_room_recipe(tmp_path):
    h, modell = harness_mit(AIMessage(content="ok"))
    await sammle(h, Spec(cwd=tmp_path, capability_tools=("render",)))
    assert "Grep" in modell.gesehen[0]
    assert "Grep" not in Spec.file_tools


async def test_saved_room_resume_hides_directory_discovery_tools(tmp_path):
    h, modell = harness_mit(AIMessage(content="resume complete"))
    spec = Spec(
        cwd=tmp_path,
        capability_tools=("render",),
        prompt="Continue the saved room from author_resume_summary.md",
    )

    await sammle(h, spec)

    visible = set(modell.gesehen[0])
    assert "Grep" in visible
    assert "Glob" not in visible
    assert "ls" not in visible


async def test_focused_acceptance_repair_hides_directory_discovery_tools(tmp_path):
    h, model = harness_mit(AIMessage(content="repair complete"))
    spec = Spec(
        cwd=tmp_path,
        capability_tools=("render",),
        prompt="Repair the saved assessment. ROOM TWIN RECOVERY: focused acceptance repair",
    )

    await sammle(h, spec)

    visible = set(model.gesehen[0])
    assert "Glob" not in visible
    assert "ls" not in visible


async def test_saved_room_resume_gets_one_bounded_truncation_retry(tmp_path):
    truncated = AIMessage(content="", response_metadata={"finish_reason": "length"})
    h, _ = harness_mit(truncated, AIMessage(content="continued from saved evidence"))
    spec = Spec(
        cwd=tmp_path,
        capability_tools=("render",),
        prompt="Continue the saved room from author_resume_summary.md",
    )

    out = await sammle(h, spec)

    assert not out[-1].is_error
    assert out[-1].result == "continued from saved evidence"
    assert out[-1].num_turns == 2


async def test_procedural_execution_exposes_trusted_upstream_validation_tools(tmp_path):
    h, modell = harness_mit(AIMessage(content="done"))
    spec = Spec(cwd=tmp_path, file_tools=("Read", "Write", "Edit", "Glob", "Grep", "Bash"))
    await sammle(h, spec)
    assert {"Bash", "check_physics", "check_completeness"}.issubset(modell.gesehen[0])


async def test_escape_attempt_is_blocked_without_becoming_a_fatal_tool_error(tmp_path):
    raum = tmp_path / "raum"
    raum.mkdir()
    h, _ = harness_mit(aufruf("Write", {"file_path": "../boese.txt", "content": "x"}, "c1"), AIMessage(content="ende"))
    out = await sammle(h, Spec(cwd=raum))
    assert not (tmp_path / "boese.txt").exists()
    ergebnis = [b for m in out[:-1] for b in m.content if isinstance(b, ToolResultBlock)][0]
    assert not ergebnis.is_error and ergebnis.content.startswith("BLOCKED:")


async def test_repeated_sandbox_denial_does_not_abort_room_authoring(tmp_path):
    room = tmp_path / "room"
    sibling = tmp_path / "outside"
    room.mkdir()
    sibling.mkdir()
    h, _ = harness_mit(
        aufruf("ls", {"path": str(sibling)}, "blocked-1"),
        aufruf("ls", {"path": str(sibling)}, "blocked-2"),
        AIMessage(content="continued from the room workspace"),
    )

    out = await sammle(h, Spec(cwd=room))

    assert not out[-1].is_error and out[-1].result == "continued from the room workspace"
    blocked = [block for message in out[:-1] for block in message.content if isinstance(block, ToolResultBlock)]
    assert len(blocked) == 2 and all(not item.is_error and item.content.startswith("BLOCKED:") for item in blocked)


async def test_repeated_missing_folder_does_not_abort_room_authoring(tmp_path):
    room = tmp_path / "room"
    room.mkdir()
    h, _ = harness_mit(
        aufruf("ls", {"path": "output"}, "missing-1"),
        aufruf("ls", {"path": "output"}, "missing-2"),
        AIMessage(content="continued from the room workspace"),
    )

    out = await sammle(h, Spec(cwd=room))

    assert not out[-1].is_error and out[-1].result == "continued from the room workspace"
    results = [block for message in out[:-1] for block in message.content if isinstance(block, ToolResultBlock)]
    assert len(results) == 2 and all(not item.is_error and item.content.startswith("NOT_FOUND:") for item in results)


async def test_builtin_tool_name_is_refused(tmp_path):
    h, _ = harness_mit(aufruf("write_file", {"file_path": "/a.txt", "content": "x"}, "c1"), AIMessage(content="ende"))
    out = await sammle(h, Spec(cwd=tmp_path))
    ergebnis = [b for m in out[:-1] for b in m.content if isinstance(b, ToolResultBlock)][0]
    assert ergebnis.is_error and "nicht erlaubt" in ergebnis.content


async def test_read_only_blocks_write(tmp_path):
    h, _ = harness_mit(aufruf("Write", {"file_path": "a.txt", "content": "x"}, "c1"), AIMessage(content="ende"))
    out = await sammle(h, Spec(cwd=tmp_path, read_only=True))
    assert not (tmp_path / "a.txt").exists()
    result = [b for m in out[:-1] for b in m.content if isinstance(b, ToolResultBlock)][0]
    assert not result.is_error and result.content.startswith("BLOCKED:")


async def test_max_turns_is_an_error_result(tmp_path):
    schleife = (aufruf("Glob", {"pattern": "*"}, f"c{i}") for i in range(100))
    modell = Fake(messages=schleife)
    h = DeepAgentsHarness(lambda spec: modell)
    out = await sammle(h, Spec(cwd=tmp_path, max_turns=3))
    assert out[-1].is_error and "max_turns 3" in out[-1].result
    assert out[-1].num_turns == 3


async def test_repeated_identical_transient_tool_failure_stops_session(tmp_path, monkeypatch):
    import sys
    import types

    image = tmp_path / "frame.jpg"
    image.write_bytes(b"valid test image")

    class BrokenVision:
        def ask(self, *args, **kwargs):
            raise RuntimeError("temporary vision provider failure")

    module = types.ModuleType("litereality_agent.models.gateway_vlm")
    module.vlm = BrokenVision()
    monkeypatch.setitem(sys.modules, "litereality_agent.models.gateway_vlm", module)
    args = {"image_paths": [str(image)], "question": "review frame"}
    h, _ = harness_mit(
        aufruf("analyze_images", args, "bad-1"),
        aufruf("analyze_images", args, "bad-2"),
        AIMessage(content="this must not be reached"),
    )

    out = await sammle(h, Spec(cwd=tmp_path))

    assert out[-1].is_error
    assert "identical failed tool call repeated (analyze_images)" in out[-1].result
    results = [b for m in out[:-1] for b in m.content if isinstance(b, ToolResultBlock)]
    assert len(results) == 2 and all(result.is_error for result in results)


async def test_timeout_ends_gracefully_with_stopped(tmp_path):
    class Langsam(Fake):
        async def _agenerate(self, *a, **k):
            await asyncio.sleep(5)

    h = DeepAgentsHarness(lambda spec: Langsam(messages=iter([AIMessage(content="x")])))
    out = await sammle(h, Spec(cwd=tmp_path, timeout_seconds=0.3))
    assert out[-1].stopped.startswith("wall time budget") and not out[-1].is_error


@pytest.mark.parametrize("message,expected", [
    (AIMessage(content="partial", response_metadata={"finish_reason": "length"}), "truncated"),
    (AIMessage(content="", invalid_tool_calls=[{"name": "Write", "args": "{", "id": "bad",
                                                "error": "invalid JSON"}]), "invalid or incomplete"),
    (AIMessage(content=""), "empty response"),
])
async def test_incomplete_or_empty_model_output_fails_without_executing_tools(tmp_path, message, expected):
    h, _ = harness_mit(message)
    out = await sammle(h, Spec(cwd=tmp_path))
    assert out[-1].is_error and expected in out[-1].result
    assert not list(tmp_path.glob("*.py"))


async def test_rate_limit_failure_is_identified_and_not_reported_as_success(tmp_path):
    class RateLimited(Fake):
        def _generate(self, *a, **k):
            raise RuntimeError("429 rate limit exhausted")

        async def _agenerate(self, *a, **k):
            raise RuntimeError("429 rate limit exhausted")

    h = DeepAgentsHarness(lambda spec: RateLimited(messages=iter([])))
    out = await sammle(h, Spec(cwd=tmp_path))
    assert out[-1].is_error and out[-1].stopped.startswith("rate limit exhausted")


async def test_truncated_turn_gets_one_bounded_workspace_continuation(tmp_path):
    truncated = AIMessage(content="partial", response_metadata={"finish_reason": "length"})
    h, _ = harness_mit(truncated, AIMessage(content="continued from the workspace"))
    out = await sammle(h, Spec(cwd=tmp_path))
    assert not out[-1].is_error and out[-1].result == "continued from the workspace"
    assert out[-1].num_turns == 2


async def test_model_error_becomes_error_result(tmp_path):
    class Kaputt(Fake):
        def _generate(self, *a, **k):
            raise RuntimeError("API down")

        async def _agenerate(self, *a, **k):
            raise RuntimeError("API down")

    h = DeepAgentsHarness(lambda spec: Kaputt(messages=iter([])))
    out = await sammle(h, Spec(cwd=tmp_path))
    assert len(out) == 1 and out[0].is_error and "API down" in out[0].result


async def test_stdio_mcp_is_rejected_loudly(tmp_path):
    h, _ = harness_mit(AIMessage(content="x"))
    with pytest.raises(NotImplementedError):
        await sammle(h, Spec(cwd=tmp_path, stdio_mcp={"obj": {}}))


async def test_non_sdk_extra_mcp_is_rejected_loudly(tmp_path):
    h, _ = harness_mit(AIMessage(content="x"))
    with pytest.raises(NotImplementedError):
        await sammle(h, Spec(cwd=tmp_path, extra_mcp={"obj": {"type": "stdio"}}))


async def test_ls_lists_real_disk_inside_sandbox_and_denies_outside(tmp_path):
    raum = tmp_path / "raum"
    raum.mkdir()
    (raum / "a.txt").write_text("x")
    (raum / "sub").mkdir()
    h, _ = harness_mit(aufruf("ls", {"path": ""}, "c1"), aufruf("ls", {"path": ".."}, "c2"), AIMessage(content="ende"))
    out = await sammle(h, Spec(cwd=raum))
    r = [b for m in out[:-1] for b in m.content if isinstance(b, ToolResultBlock)]
    assert r[0].content == "a.txt\nsub/" and not r[0].is_error
    assert not r[1].is_error and r[1].content.startswith("BLOCKED:")


async def test_write_todos_is_allowed(tmp_path):
    todos = {"todos": [{"content": "a", "status": "pending"}]}
    h, _ = harness_mit(aufruf("write_todos", todos, "c1"), AIMessage(content="ende"))
    out = await sammle(h, Spec(cwd=tmp_path))
    r = [b for m in out[:-1] for b in m.content if isinstance(b, ToolResultBlock)]
    assert r and not r[0].is_error
