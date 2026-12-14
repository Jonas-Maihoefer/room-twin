"""Offline contract tests for request records and the image-stage client (issue #29).

No network: a fake transport plays OpenRouter's Images API.
    .venv/Scripts/python.exe -m pytest tests -q
"""

from __future__ import annotations

import base64
import json
import sys
import threading
from io import BytesIO
from pathlib import Path

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import image_client as ic  # noqa: E402
from records import RecordLog, RunContext, redact, summarize  # noqa: E402

_png_buffer = BytesIO()
Image.new("RGB", (2, 2), (25, 30, 35)).save(_png_buffer, format="PNG")
PNG = _png_buffer.getvalue()
B64 = base64.b64encode(PNG).decode()
FLUX = "black-forest-labs/flux-3-image-klein"


def ok(cost=0.009, image_tokens=4175):
    usage = {"prompt_tokens": 0, "completion_tokens": image_tokens, "total_tokens": image_tokens,
             "completion_tokens_details": {"image_tokens": image_tokens}}
    if cost is not None:
        usage["cost"] = cost
    return 200, {}, {"created": 1, "data": [{"b64_json": B64, "media_type": "image/png"}], "usage": usage}


def err(status, msg="boom", retry_after=None):
    headers = {"retry-after": str(retry_after)} if retry_after is not None else {}
    return status, headers, {"error": {"code": status, "message": msg}}


class FakeTransport:
    """Returns queued responses per model and remembers every call."""

    def __init__(self, script: dict[str, list]):
        self.script = {m: list(v) for m, v in script.items()}
        self.calls: list[dict] = []

    def __call__(self, url, body, key, timeout):
        self.calls.append({"url": url, "body": body, "key": key})
        resp = self.script[body["model"]].pop(0)
        if isinstance(resp, Exception):
            raise resp
        return resp


def make(tmp_path, script, budget=1.0, max_retries=1):
    transport = FakeTransport(script)
    log = RecordLog(tmp_path / "records.jsonl")
    client = ic.ImageClient(key="sk-or-v1-" + "a" * 64, log=log, budget_usd=budget, transport=transport,
                            max_retries=max_retries, sleep=lambda s: None)
    ctx = RunContext(run_id="run_test", session_id="sess_1", stage="reference_image", scan_id="scan_a", object_name="Table0")
    return client, transport, log, ctx


def test_success_writes_one_complete_record(tmp_path):
    client, transport, log, ctx = make(tmp_path, {FLUX: [ok()]})
    res = client.generate(ctx, "draw it", PNG, [FLUX])
    with Image.open(BytesIO(res.png)) as image:
        image.verify()
    assert res.model == FLUX and res.attempts == 1 and res.cost_usd == pytest.approx(0.009)
    (r,) = log.read()
    assert r["schema"] == "room-twin.request-record.v1"
    assert (r["run_id"], r["session_id"], r["stage"], r["scan_id"], r["object_name"]) == \
        ("run_test", "sess_1", "reference_image", "scan_a", "Table0")
    assert r["status"] == "ok" and r["http_status"] == 200 and r["model"] == FLUX and r["is_fallback"] is False
    assert r["cost_status"] == "known" and r["cost_kind"] == "billed" and r["cost_usd"] == pytest.approx(0.009)
    assert r["image_tokens"] == 4175 and r["images_generated"] == 1
    assert r["pricing_source"] and r["pricing_date"]
    assert r["started_utc"].endswith("+00:00") and r["duration_s"] >= 0
    # the request carries the reference image and the session id, as the Images API expects
    body = transport.calls[0]["body"]
    assert body["input_references"][0]["image_url"]["url"].startswith("data:image/png;base64,")
    assert body["session_id"] == "sess_1" and body["response_format"] == "b64_json"


def test_evidence_images_are_decoded_to_png_bytes(tmp_path):
    jpeg_buffer = BytesIO()
    Image.new("RGB", (3, 2), (50, 60, 70)).save(jpeg_buffer, format="JPEG")
    png = ic.as_png(jpeg_buffer.getvalue())
    with Image.open(BytesIO(png)) as image:
        assert image.format == "PNG" and image.size == (3, 2)


def test_alternative_models_are_rejected_before_network(tmp_path):
    client, transport, log, ctx = make(tmp_path, {FLUX: [ok()]})
    with pytest.raises(ValueError, match="alternatives are disabled"):
        client.generate(ctx, "p", PNG, ["another/model"])
    assert transport.calls == [] and log.read() == []


def test_retry_is_bounded_and_every_attempt_recorded_without_model_fallback(tmp_path):
    client, transport, log, ctx = make(tmp_path, {FLUX: [err(429, retry_after=0), err(502), ok()]}, max_retries=2)
    res = client.generate(ctx, "p", PNG, [FLUX])
    assert res.model == FLUX and res.attempts == 3
    recs = log.read()
    assert [r["status"] for r in recs] == ["error", "error", "ok"]
    assert [r["attempt"] for r in recs] == [1, 2, 3]
    assert [r["is_fallback"] for r in recs] == [False, False, False]
    assert len({r["request_id"] for r in recs}) == 1 and len({r["attempt_id"] for r in recs}) == 3
    # failed generations are recorded as not billed, not as a known zero
    assert [r["cost_status"] for r in recs] == ["not_billed", "not_billed", "known"]
    assert recs[0]["cost_usd"] is None


def test_non_retryable_error_does_not_switch_models(tmp_path):
    client, transport, log, ctx = make(tmp_path, {FLUX: [err(400, "bad size")]}, max_retries=3)
    with pytest.raises(ic.ImageStageError):
        client.generate(ctx, "p", PNG, [FLUX])
    assert [c["body"]["model"] for c in transport.calls] == [FLUX]


def test_selected_model_failure_raises_after_bounded_attempts(tmp_path):
    client, transport, log, ctx = make(tmp_path, {FLUX: [err(500), err(500)]}, max_retries=1)
    with pytest.raises(ic.ImageStageError):
        client.generate(ctx, "p", PNG, [FLUX])
    assert len(transport.calls) == 2  # bounded retries on the selected model only
    assert all(r["status"] == "error" for r in log.read())


def test_network_exception_is_a_recorded_retryable_attempt(tmp_path):
    client, transport, log, ctx = make(tmp_path, {FLUX: [TimeoutError("read timed out"), ok()]})
    res = client.generate(ctx, "p", PNG, [FLUX])
    assert res.png.startswith(b"\x89PNG\r\n\x1a\n")
    first = log.read()[0]
    assert first["status"] == "error" and first["http_status"] is None and "TimeoutError" in first["error"]
    assert first["cost_status"] == "unknown"  # no HTTP answer: billing state is unknown, not zero


def test_budget_refuses_attempt_before_sending(tmp_path):
    client, transport, log, ctx = make(tmp_path, {FLUX: [ok()]}, budget=0.005)
    with pytest.raises(ic.BudgetExceeded):
        client.generate(ctx, "p", PNG, [FLUX])
    assert transport.calls == []
    (r,) = log.read()
    assert r["status"] == "skipped_budget" and r["cost_status"] == "not_billed"


def test_spent_accumulates_and_stops_the_next_request(tmp_path):
    client, transport, log, ctx = make(tmp_path, {FLUX: [ok(cost=0.009), ok(cost=0.009)]}, budget=0.015)
    client.generate(ctx, "p", PNG, [FLUX])
    assert client.spent_usd == pytest.approx(0.009)
    with pytest.raises(ic.BudgetExceeded):
        client.generate(ctx, "p", PNG, [FLUX])
    assert len(transport.calls) == 1


@pytest.mark.parametrize("charge_known", [True, False])
def test_experiment_ledger_accounts_for_previous_process(tmp_path, monkeypatch, charge_known):
    monkeypatch.setenv("LR_IMAGE_BUDGET_LEDGER", str(tmp_path / "experiment.sqlite"))
    first, _, _, ctx = make(tmp_path, {FLUX: [ok(cost=0.009 if charge_known else None)]}, budget=0.06)
    first.generate(ctx, "p", PNG, [FLUX])
    next_dir = tmp_path / "another-run"
    next_dir.mkdir()
    resumed, transport, log, ctx = make(next_dir, {FLUX: [ok()]}, budget=0.06)
    if charge_known:
        resumed.generate(ctx, "p", PNG, [FLUX])
        assert len(transport.calls) == 1
    else:
        with pytest.raises(ic.BudgetExceeded, match="shared image budget"):
            resumed.generate(ctx, "p", PNG, [FLUX])
        assert not transport.calls
        assert log.read()[0]["status"] == "skipped_budget"


def test_unknown_cost_keeps_image_but_blocks_further_requests(tmp_path):
    client, transport, log, ctx = make(tmp_path, {FLUX: [ok(cost=None), ok()]})
    res = client.generate(ctx, "p", PNG, [FLUX])
    assert res.png.startswith(b"\x89PNG\r\n\x1a\n") and res.cost_unknown and res.cost_usd is None
    r = log.read()[0]
    assert r["cost_status"] == "unknown" and r["cost_usd"] is None  # unknown is never 0
    with pytest.raises(ic.BudgetExceeded):
        client.generate(ctx, "p", PNG, [FLUX])
    assert len(transport.calls) == 1


def test_malformed_image_payload_is_an_error(tmp_path):
    malformed = (200, {}, {
        "data": [{"b64_json": base64.b64encode(b"not an image").decode(), "media_type": "image/png"}],
        "usage": {"cost": 0.009},
    })
    client, transport, log, ctx = make(tmp_path, {FLUX: [malformed]})
    with pytest.raises(ic.ImageStageError, match="invalid generated image"):
        client.generate(ctx, "p", PNG, [FLUX])
    assert log.read()[0]["status"] == "error"


def test_cancel_before_attempt_sends_nothing(tmp_path):
    client, transport, log, ctx = make(tmp_path, {FLUX: [ok()]})
    stop = threading.Event()
    stop.set()
    with pytest.raises(ic.Cancelled):
        client.generate(ctx, "p", PNG, [FLUX], cancel=stop)
    assert transport.calls == [] and log.read()[0]["status"] == "cancelled"


def test_missing_credentials_raise(tmp_path, monkeypatch):
    monkeypatch.delenv(ic.KEY_ENV, raising=False)
    (tmp_path / ".env").write_text("OPENROUTER_IMAGE_API_KEY=sk-or-v1-old\n", encoding="utf-8")
    with pytest.raises(ic.MissingCredentials):
        ic.load_key(tmp_path / ".env")
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=sk-or-v1-main\n", encoding="utf-8")
    assert ic.load_key(tmp_path / ".env") == "sk-or-v1-main"


def test_secrets_and_image_data_never_reach_the_log(tmp_path):
    key = "sk-or-v1-" + "b" * 64
    leaky = err(401, f"invalid key {key} for request data:image/png;base64,{'A' * 400}")
    client, transport, log, ctx = make(tmp_path, {FLUX: [leaky]})
    client.key = key
    with pytest.raises(ic.ImageStageError):
        client.generate(ctx, "p", PNG, [FLUX])
    text = log.path.read_text(encoding="utf-8")
    assert key not in text and "base64," not in text and B64 not in text
    assert "[redacted]" in text
    assert redact("Bearer abcdefgh12345678") == "[redacted]"


def test_summary_separates_known_and_unknown_costs(tmp_path):
    recs = [
        {"stage": "reference_image", "model": FLUX, "request_id": "r1", "status": "ok", "images_generated": 1,
         "cost_status": "known", "cost_usd": 0.009, "input_tokens": 0, "output_tokens": 4175},
        {"stage": "reference_image", "model": FLUX, "request_id": "r2", "status": "error", "images_generated": 0,
         "cost_status": "not_billed", "cost_usd": None},
        {"stage": "reference_image", "model": FLUX, "request_id": "r2", "status": "ok", "images_generated": 1,
         "cost_status": "unknown", "cost_usd": None},
    ]
    s = summarize(recs)
    assert s["total"]["requests"] == 2 and s["total"]["attempts"] == 3 and s["total"]["images"] == 2
    assert s["total"]["cost_known_usd"] == pytest.approx(0.009)
    assert s["total"]["cost_unknown_attempts"] == 1 and s["total"]["cost_complete"] is False
    flux = next(g for g in s["groups"] if g["model"] == FLUX)
    assert flux["cost_complete"] is False and flux["errors"] == 1
    json.dumps(s)  # report must be serialisable
