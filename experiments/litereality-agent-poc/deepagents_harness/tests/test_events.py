from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from lr_deepagents.events import (
    TextBlock,
    ToolResultBlock,
    ToolUseBlock,
    uebersetze_nachricht,
    uebersetze_update,
)


def test_ai_message_with_text_and_tool_call():
    msg = AIMessage(content="ich schreibe", tool_calls=[{"name": "Write", "args": {"file_path": "a"}, "id": "c1"}])
    out = uebersetze_nachricht(msg)
    assert out.content == [TextBlock("ich schreibe"), ToolUseBlock("c1", "Write", {"file_path": "a"})]
    assert out.raw is msg


def test_ai_message_list_content_only_text_parts():
    msg = AIMessage(content=[{"type": "text", "text": "hi"}, {"type": "tool_use", "id": "x", "name": "n", "input": {}}])
    assert uebersetze_nachricht(msg).content == [TextBlock("hi")]


def test_tool_result_and_error_flag():
    ok = uebersetze_nachricht(ToolMessage(content="OK", tool_call_id="c1"))
    assert ok.content == [ToolResultBlock("c1", "OK", False)]
    err = uebersetze_nachricht(ToolMessage(content="Error: Lesen verboten", tool_call_id="c2"))
    assert err.content[0].is_error is True
    err2 = uebersetze_nachricht(ToolMessage(content="boom", tool_call_id="c3", status="error"))
    assert err2.content[0].is_error is True


def test_human_message_is_no_event():
    assert uebersetze_nachricht(HumanMessage(content="aufgabe")) is None


def test_update_skips_nodes_without_messages_and_keeps_order():
    update = {
        "mw": {"todos": []},
        "model": {"messages": [AIMessage(content="a", tool_calls=[{"name": "Read", "args": {}, "id": "1"}])]},
        "tools": {"messages": [ToolMessage(content="x", tool_call_id="1")]},
    }
    out = uebersetze_update(update)
    assert [type(m.content[-1]).__name__ for m in out] == ["ToolUseBlock", "ToolResultBlock"]
