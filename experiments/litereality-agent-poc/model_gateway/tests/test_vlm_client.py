"""Offline tests for vlm_client.py (issue #29): payload shape, records, error propagation."""

from __future__ import annotations

import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import vlm_client as vc  # noqa: E402
from records import RecordLog, RunContext  # noqa: E402

KEY = "sk-virtual-" + "c" * 32


def reply(text="{\"route\": \"trellis\"}", cost=0, finish="stop", model="classify"):
    return 200, {}, {"model": model, "choices": [{"message": {"content": text}, "finish_reason": finish}],
                     "usage": {"prompt_tokens": 2754, "completion_tokens": 40, "cost": cost}}


class Fake:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, body, key, timeout):
        self.calls.append({"url": url, "body": body, "key": key, "timeout": timeout})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("LITELLM_BASE_URL", "http://127.0.0.1:4999")
    monkeypatch.setenv("LITELLM_VIRTUAL_KEY", KEY)
    img = tmp_path / "ref.jpg"
    img.write_bytes(b"\xff\xd8\xffjpeg")
    log = RecordLog(tmp_path / "rec.jsonl")
    ctx = RunContext(run_id="run_x", session_id="s1", stage="vlm", scan_id="scan_a", object_name="Chair0")
    return img, log, ctx


def test_message_order_alias_and_key(env):
    img, log, ctx = env
    fake = Fake(reply())
    out = vc.ask("classify", ["look at this", img, "answer"], ctx=ctx, log=log, transport=fake)
    assert out == '{"route": "trellis"}'
    call = fake.calls[0]
    assert call["url"] == "http://127.0.0.1:4999/v1/chat/completions" and call["key"] == KEY
    body = call["body"]
    assert body["model"] == "classify" and body["metadata"]["run_id"] == "run_x"
    content = body["messages"][-1]["content"]
    assert [c["type"] for c in content] == ["text", "image_url", "text"]
    assert content[1]["image_url"]["url"] == "data:image/jpeg;base64," + base64.b64encode(img.read_bytes()).decode()


def test_multiple_images_keep_text_labels_in_one_ordered_contact_sheet(tmp_path):
    from io import BytesIO
    from PIL import Image

    reference = tmp_path / "reference.png"
    rendered = tmp_path / "rendered.png"
    Image.new("RGB", (40, 30), (180, 40, 30)).save(reference)
    Image.new("RGB", (30, 40), (30, 80, 180)).save(rendered)
    content = vc.build_content([
        "IMAGE 1 — reference",
        reference,
        "IMAGE 2 — rendered",
        rendered,
        "Compare the two labeled images.",
    ])

    assert [part.get("text") for part in content if part["type"] == "text"] == [
        "IMAGE 1 — reference", "IMAGE 2 — rendered", "Compare the two labeled images."
    ]
    images = [part for part in content if part["type"] == "image_url"]
    assert len(images) == 1
    raw = base64.b64decode(images[0]["image_url"]["url"].split(",", 1)[1])
    with Image.open(BytesIO(raw)) as montage:
        assert montage.format == "JPEG" and montage.size == (768, 302)


def test_record_written_with_known_zero_cost(env):
    img, log, ctx = env
    vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=Fake(reply(cost=0)))
    (r,) = log.read()
    assert r["stage"] == "vlm" and r["role"] == "classify" and r["object_name"] == "Chair0"
    assert r["status"] == "ok" and r["endpoint"] == "gateway:/v1/chat/completions"
    assert r["cost_status"] == "known" and r["cost_usd"] == 0 and r["input_tokens"] == 2754
    assert r["model"] == "hessian.ai/Qwen3.8-27B"


def test_missing_cost_is_unknown_not_zero(env):
    img, log, ctx = env
    status, h, data = reply()
    del data["usage"]["cost"]
    vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=Fake((status, h, data)))
    r = log.read()[0]
    assert r["cost_status"] == "unknown" and r["cost_usd"] is None


@pytest.mark.parametrize("response, fragment", [
    ((429, {}, {"error": {"message": "rate-limited upstream"}}), "HTTP 429"),
    ((200, {}, {"choices": [{"message": {"content": ""}, "finish_reason": "length"}], "usage": {}}), "finish_reason=length"),
])
def test_errors_raise_vlmerror_and_are_recorded(env, response, fragment):
    img, log, ctx = env
    with pytest.raises(vc.VLMError) as e:
        vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=Fake(response))
    assert fragment in str(e.value)
    assert log.read()[0]["status"] == "error"


def test_transport_exception_is_redacted(env):
    img, log, ctx = env
    with pytest.raises(vc.VLMError) as e:
        vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=Fake(OSError(f"refused with Bearer {KEY}")))
    assert KEY not in str(e.value) and KEY not in log.path.read_text(encoding="utf-8")


def test_gateway_fallback_is_flagged(env):
    img, log, ctx = env
    status, _, data = reply(model="nvidia/nemotron-3.5-super-vl:free")
    vc.ask("classify", ["q", img], ctx=ctx, log=log,
           transport=Fake((status, {"x-litellm-attempted-fallbacks": "1", "x-litellm-attempted-retries": "0"}, data)))
    r = log.read()[0]
    assert r["is_fallback"] is True and "attempted_fallbacks=1" in r["error"]
    assert r["model"] == "nvidia/nemotron-3.5-super-vl:free"


def test_missing_virtual_key_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("LITELLM_VIRTUAL_KEY", raising=False)
    monkeypatch.setattr(vc, "HERE", tmp_path)  # no .env.client there
    with pytest.raises(vc.VLMError, match="LITELLM_VIRTUAL_KEY"):
        vc.settings()
