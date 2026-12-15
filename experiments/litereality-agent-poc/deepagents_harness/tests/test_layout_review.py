from types import SimpleNamespace

from langchain_core.messages import AIMessage

from lr_deepagents import layout_review


def test_layout_review_uses_only_sandboxed_qwen_image_tool(tmp_path, monkeypatch):
    calls = {}
    source_evidence = tmp_path / "source-measurements.json"
    source_evidence.write_text('{"observed_top_q01_z_is_short_of_wall_line_by_m": -0.106}', encoding="utf-8")
    monkeypatch.setenv("LR_LAYOUT_SOURCE_EVIDENCE", str(source_evidence))
    source_image = tmp_path / "source-geometry.png"
    source_image.write_bytes(b"diagnostic image bytes")
    monkeypatch.setenv("LR_LAYOUT_SOURCE_EVIDENCE_IMAGE", str(source_image))
    batch_dir = tmp_path / "layout-workspace"
    batch_dir.mkdir()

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
        ["C:/scan/ref.jpg"], read_root=batch_dir,
    )

    assert result == '{"action":"none","confidence":0.9}'
    assert calls["tools"] == []
    staged_image = batch_dir / "source-geometry-evidence.png"
    assert calls["vision_payload"]["image_paths"] == ["C:/scan/ref.jpg", str(staged_image)]
    assert staged_image.read_bytes() == source_image.read_bytes()
    assert calls["vision_payload"]["labels"] == ["ref.jpg", "source-geometry-evidence.png"]
    assert "supplemental geometry evidence" in calls["vision_payload"]["question"]
    assert calls["vision_payload"]["timeout_seconds"] == 300
    assert calls["vision_payload"]["max_image_dimension"] == 1280
    assert "Qwen sees the table beside the wall." in calls["payload"]["messages"][0]["content"]
    assert "observed_top_q01_z_is_short_of_wall_line_by_m" in calls["payload"]["messages"][0]["content"]
    assert "READ THEM with the Read tool" not in calls["payload"]["messages"][0]["content"]
    assert calls["config"] == {"recursion_limit": 8}
