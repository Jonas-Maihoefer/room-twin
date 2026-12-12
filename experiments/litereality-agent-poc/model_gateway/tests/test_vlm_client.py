"""Offline tests for vlm_client.py (issue #29): payload shape, records, error propagation."""

from __future__ import annotations

import base64
import json
import sys
import threading
import time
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
    from PIL import Image
    Image.new("RGB", (40, 30), (180, 40, 30)).save(img, format="JPEG")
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
    assert body["model"] == "vision" and body["metadata"]["run_id"] == "run_x"
    assert body["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
    content = body["messages"][-1]["content"]
    assert [c["type"] for c in content] == ["text", "image_url", "text"]
    assert content[1]["image_url"]["url"] == "data:image/jpeg;base64," + base64.b64encode(img.read_bytes()).decode()


def test_multiple_images_are_individual_ordered_attachments_with_labels(tmp_path):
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
    assert len(images) == 2
    assert [part["image_url"]["url"].split(",", 1)[0] for part in images] == [
        "data:image/png;base64", "data:image/png;base64"]
    decoded = [base64.b64decode(part["image_url"]["url"].split(",", 1)[1]) for part in images]
    assert [Image.open(__import__("io").BytesIO(data)).size for data in decoded] == [(40, 30), (30, 40)]


@pytest.mark.parametrize("count,expected", [(0, "coding"), (1, "vision"), (2, "vision-multi"), (25, "vision-multi")])
def test_deterministic_image_count_routing(count, expected):
    assert vc.route_alias("critic", count) == expected


def test_multi_image_request_routes_alias_and_preserves_role(env, tmp_path):
    img, _, ctx = env
    from PIL import Image
    image2 = tmp_path / "other.webp"
    Image.new("RGB", (80, 60), (30, 80, 180)).save(image2)
    log = RecordLog(tmp_path / "multi.jsonl")
    fake = Fake(reply(model="vision-multi"))
    vc.ask("completeness", ["IMAGE 1 — reference", img, "IMAGE 2 — preview", image2],
           ctx=ctx, log=log, transport=fake)
    body = fake.calls[0]["body"]
    assert body["model"] == "vision-multi"
    assert body["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}
    content = body["messages"][-1]["content"]
    assert [p["text"] for p in content if p["type"] == "text"] == ["IMAGE 1 — reference", "IMAGE 2 — preview"]
    assert [p["image_url"]["url"].split(",", 1)[0] for p in content if p["type"] == "image_url"] == [
        "data:image/jpeg;base64", "data:image/webp;base64"]
    record = log.read()[0]
    assert record["role"] == "completeness" and record["alias"] == "vision-multi"
    assert record["model"] == "gwdg/qwen3.5-397b-a17b"


def test_single_image_record_keeps_effective_alias(env):
    img, log, ctx = env
    vc.ask("classify", ["look", img], ctx=ctx, log=log, transport=Fake(reply(model="vision")))
    assert log.read()[0]["alias"] == "vision"


def test_record_written_with_known_zero_cost(env):
    img, log, ctx = env
    vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=Fake(reply(cost=0)))
    (r,) = log.read()
    assert r["stage"] == "vlm" and r["role"] == "classify" and r["object_name"] == "Chair0"
    assert r["status"] == "ok" and r["endpoint"] == "gateway:/v1/chat/completions"
    assert r["cost_status"] == "known" and r["cost_usd"] == 0 and r["input_tokens"] == 2754
    assert r["cost_kind"] == "none"
    assert r["model"] == "gwdg/qwen3.5-397b-a17b"


def test_missing_cost_uses_configured_free_tuda_policy(env):
    img, log, ctx = env
    status, h, data = reply()
    del data["usage"]["cost"]
    vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=Fake((status, h, data)))
    r = log.read()[0]
    assert r["cost_status"] == "known" and r["cost_usd"] == 0
    assert r["pricing_source"] == "TUDA GPT student-access policy (user-configured)"


@pytest.mark.parametrize("response, fragment", [
    ((429, {}, {"error": {"message": "rate-limited upstream"}}), "HTTP 429"),
    ((200, {}, {"choices": [{"message": {"content": "partial"}, "finish_reason": "length"}], "usage": {}}), "finish_reason=length"),
])
def test_errors_raise_vlmerror_and_are_recorded(env, response, fragment):
    img, log, ctx = env
    with pytest.raises(vc.VLMError) as e:
        vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=Fake(response), max_retries=0)
    assert fragment in str(e.value)
    assert log.read()[0]["status"] == "error"


def test_invalid_image_is_rejected_before_provider_request(env):
    img, log, ctx = env
    img.write_bytes(b"not an image")
    fake = Fake(reply())
    with pytest.raises(ValueError, match="invalid image input"):
        vc.ask("vision", [img], ctx=ctx, log=log, transport=fake)
    assert fake.calls == [] and log.read() == []


def test_text_only_visual_role_routes_to_deepseek(env):
    _, log, ctx = env
    fake = Fake(reply(model="coding"))
    vc.ask("critic", ["summarize the decision schema"], ctx=ctx, log=log, transport=fake)
    assert fake.calls[0]["body"]["model"] == "coding"
    assert "extra_body" not in fake.calls[0]["body"]
    assert log.read()[0]["role"] == "critic" and log.read()[0]["alias"] == "coding"


def test_request_concurrency_is_bounded(env, monkeypatch):
    img, log, ctx = env
    active = 0
    maximum = 0
    lock = threading.Lock()
    def transport(*args):
        nonlocal active, maximum
        with lock:
            active += 1
            maximum = max(maximum, active)
        time.sleep(0.03)
        with lock:
            active -= 1
        return reply()
    workers = [threading.Thread(target=vc.ask, args=("classify", [img]),
                                kwargs={"ctx": ctx, "log": log, "transport": transport,
                                        "min_request_interval_s": 0}) for _ in range(8)]
    for worker in workers: worker.start()
    for worker in workers: worker.join()
    assert maximum <= 3


def test_request_starts_are_paced(env):
    img, log, ctx = env
    sleeps = []
    fake = Fake(reply(), reply())
    for _ in range(2):
        vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=fake,
               sleep=sleeps.append, min_request_interval_s=2.1)
    assert sleeps and 0 < sleeps[0] <= 2.1


def test_transport_exception_is_redacted(env):
    img, log, ctx = env
    with pytest.raises(vc.VLMError) as e:
        vc.ask("classify", ["q", img], ctx=ctx, log=log,
               transport=Fake(OSError(f"refused with Bearer {KEY}")), max_retries=0)
    assert KEY not in str(e.value) and KEY not in log.path.read_text(encoding="utf-8")


def test_gateway_fallback_is_flagged(env):
    img, log, ctx = env
    status, _, data = reply(model="nvidia/nemotron-3.5-super-vl:free")
    vc.ask("classify", ["q", img], ctx=ctx, log=log,
           transport=Fake((status, {"x-litellm-attempted-fallbacks": "1", "x-litellm-attempted-retries": "0"}, data)))
    r = log.read()[0]
    assert r["is_fallback"] is True and "attempted_fallbacks=1" in r["error"]
    assert r["model"] == "nvidia/nemotron-3.5-super-vl:free"


@pytest.mark.parametrize("status", [429, 503])
def test_transient_provider_responses_retry_and_honor_retry_after(env, status):
    img, log, ctx = env
    sleeps = []
    fake = Fake((status, {"retry-after": "0.75"}, {"error": {"message": "try later"}}), reply())
    vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=fake, sleep=sleeps.append,
           min_request_interval_s=0)
    assert len(fake.calls) == 2 and sleeps == [0.75]
    assert [(r["attempt"], r["http_status"], r["status"]) for r in log.read()] == [
        (1, status, "error"), (2, 200, "ok")]
    assert log.read()[0]["request_id"] == log.read()[1]["request_id"]


def test_retry_delay_from_provider_error_message(env):
    img, log, ctx = env
    sleeps = []
    fake = Fake((429, {}, {"error": {"message": "rate limit exceeded. Retry after 1 seconds."}}), reply())
    vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=fake, sleep=sleeps.append,
           min_request_interval_s=0)
    assert sleeps == [1.0] and len(fake.calls) == 2


def test_explicit_hourly_quota_limit_is_not_retried(env):
    img, log, ctx = env
    sleeps = []
    fake = Fake((429, {"retry-after": "1"}, {
        "error": {"message": "Rate limit exceeded: user hourly request limit reached (3000 of 3000). Retry after 1 seconds."}
    }))
    with pytest.raises(vc.VLMError, match="hourly request limit reached"):
        vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=fake,
               sleep=sleeps.append, min_request_interval_s=0)
    assert len(fake.calls) == 1 and sleeps == []
    assert len(log.read()) == 1 and log.read()[0]["attempt"] == 1


def test_transient_retry_exhaustion_is_bounded_and_recorded(env):
    img, log, ctx = env
    retry = (429, {}, {"error": {"message": "rate limit"}})
    fake = Fake(retry, retry, retry, retry)
    with pytest.raises(vc.VLMError, match="HTTP 429"):
        vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=fake, sleep=lambda _delay: None,
               min_request_interval_s=0)
    assert len(fake.calls) == 3
    assert [r["attempt"] for r in log.read()] == [1, 2, 3]


def test_network_timeout_retries_then_exhausts(env):
    img, log, ctx = env
    fake = Fake(TimeoutError("read timed out"), TimeoutError("read timed out"), TimeoutError("read timed out"))
    with pytest.raises(vc.VLMError, match="after 3 attempt"):
        vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=fake, sleep=lambda _delay: None,
               min_request_interval_s=0)
    assert len(fake.calls) == 3 and [r["attempt"] for r in log.read()] == [1, 2, 3]


def test_malformed_success_response_fails_explicitly(env):
    img, log, ctx = env
    fake = Fake((200, {}, {"choices": []}))
    with pytest.raises(vc.VLMError, match="malformed gateway response"):
        vc.ask("classify", ["q", img], ctx=ctx, log=log, transport=fake)
    assert log.read()[0]["status"] == "error"


def test_json_visual_request_preserves_json_mode_and_disables_thinking(env):
    img, log, ctx = env
    fake = Fake(reply())
    vc.ask("classify", ["return JSON", img], json_object=True, ctx=ctx, log=log, transport=fake)
    body = fake.calls[0]["body"]
    assert body["response_format"] == {"type": "json_object"}
    assert body["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}


def test_empty_reasoning_only_response_has_durable_diagnostics(env):
    img, log, ctx = env
    response = (200, {}, {"id": "resp_reasoning", "model": "gwdg/qwen3.5-397b-a17b",
        "choices": [{"message": {"content": None, "reasoning": "private reasoning text"},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 30, "completion_tokens": 300, "completion_tokens_details": {
            "reasoning_tokens": 300}}})
    with pytest.raises(vc.VLMError, match="reasoning but no final content"):
        vc.ask("classify", ["inspect", img], ctx=ctx, log=log, transport=Fake(response))
    record = log.read()[0]
    assert record["status"] == "error"
    assert record["provider_request_id"] == "resp_reasoning"
    assert record["diagnostics"]["message_fields"] == ["content", "reasoning"]
    assert record["diagnostics"]["reasoning_length"] == len("private reasoning text")
    assert "private reasoning text" not in log.path.read_text(encoding="utf-8")
    assert record["diagnostics"]["images"] == [{"format": "JPEG", "width": 40, "height": 30}]
    assert record["diagnostics"]["thinking_disabled"] is True


def test_truncated_response_reports_usage_and_persists_response_shape(env):
    img, log, ctx = env
    response = (200, {}, {"id": "resp_truncated", "model": "vision",
        "choices": [{"message": {"content": None, "reasoning": "omitted"}, "finish_reason": "length"}],
        "usage": {"prompt_tokens": 1234, "completion_tokens": 8192,
                   "completion_tokens_details": {"reasoning_tokens": 8192}}})
    with pytest.raises(vc.VLMError) as exc:
        vc.ask("classify", ["inspect", img], ctx=ctx, log=log, transport=Fake(response))
    assert "finish_reason=length" in str(exc.value)
    assert "input_tokens=1234" in str(exc.value) and "completion_tokens=8192" in str(exc.value)
    record = log.read()[0]
    assert record["diagnostics"]["response_id"] == "resp_truncated"
    assert record["diagnostics"]["provider_model"] == "gwdg/qwen3.5-397b-a17b"
    assert record["diagnostics"]["alias"] == "vision"
    assert record["diagnostics"]["reasoning_tokens"] == 8192
    assert record["input_tokens"] == 1234 and record["output_tokens"] == 8192


def test_text_blocks_in_vision_model_response_are_joined(env):
    img, log, ctx = env
    response = (200, {}, {"model": "vision", "choices": [{"message": {
        "content": [{"type": "text", "text": "The reference shows a cabinet."},
                    {"type": "provider_text_block", "text": "The preview is consistent."}],
    }, "finish_reason": "stop"}], "usage": {}})

    result = vc.ask("vision", [img], ctx=ctx, log=log, transport=Fake(response))

    assert result == "The reference shows a cabinet.\nThe preview is consistent."
    assert log.read()[0]["status"] == "ok"


def test_nested_provider_text_response_is_normalized(env):
    img, log, ctx = env
    response = (200, {}, {"choices": [{"message": {"content": {
        "type": "provider_text", "text": "A text object was returned."
    }}, "finish_reason": "stop"}]})

    assert vc.ask("vision", [img], ctx=ctx, log=log, transport=Fake(response)) == "A text object was returned."


def test_non_text_content_blocks_remain_malformed(env):
    img, log, ctx = env
    response = (200, {}, {"choices": [{"message": {"content": [
        {"type": "image", "image_url": "..."},
    ]}, "finish_reason": "stop"}]})

    with pytest.raises(vc.VLMError, match="must contain text"):
        vc.ask("vision", [img], ctx=ctx, log=log, transport=Fake(response))
    assert log.read()[0]["status"] == "error"


def test_missing_virtual_key_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("LITELLM_VIRTUAL_KEY", raising=False)
    monkeypatch.setattr(vc, "HERE", tmp_path)  # no .env.client there
    with pytest.raises(vc.VLMError, match="LITELLM_VIRTUAL_KEY"):
        vc.settings()
