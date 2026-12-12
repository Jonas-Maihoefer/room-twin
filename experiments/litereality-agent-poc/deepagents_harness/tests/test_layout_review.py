from types import SimpleNamespace

from langchain_core.messages import AIMessage

from lr_deepagents import layout_review


def test_layout_review_uses_only_sandboxed_qwen_image_tool(tmp_path, monkeypatch):
    calls = {}
    class ImageTool:
        name = "analyze_images"

        async def ainvoke(self, payload):
            calls["vision_payload"] = payload
            return "Qwen sees the table beside the wall."

    image_tool = ImageTool()
    other_tool = SimpleNamespace(name="Read")

    monkeypatch.setattr(layout_review, "make_file_tools", lambda policy: [other_tool, image_tool])
    monkeypatch.setattr(layout_review, "make_model", lambda *_args, **_kwargs: object())

    class FakeAgent:
        async def ainvoke(self, payload, config):
            calls["payload"] = payload
            calls["config"] = config
            return {"messages": [AIMessage(content='{"action":"none","confidence":0.9}')]}

    def create_agent(**kwargs):
        calls["tools"] = kwargs["tools"]
        return FakeAgent()

    monkeypatch.setattr(layout_review, "create_deep_agent", create_agent)
    result = layout_review.review_layout(
        "Review object Storage0 using C:/scan/ref.jpg. READ THEM with the Read tool before answering — "
        "they are the evidence for\nwhether the box actually bounds the thing it claims to. Reply only JSON.",
        ["C:/scan/ref.jpg"], read_root=tmp_path,
    )

    assert result == '{"action":"none","confidence":0.9}'
    assert calls["tools"] == []
    assert calls["vision_payload"]["image_paths"] == ["C:/scan/ref.jpg"]
    assert "Qwen sees the table beside the wall." in calls["payload"]["messages"][0]["content"]
    assert "READ THEM with the Read tool" not in calls["payload"]["messages"][0]["content"]
    assert calls["config"] == {"recursion_limit": 8}
