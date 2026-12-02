import json
import importlib.util
import struct
from pathlib import Path

import pytest
import requests

from trellis_service import (
    AmbiguousSubmissionError,
    LostJobError,
    RemoteTrellisService,
    TrellisError,
    _atomic_json,
    configured_mode,
)


FRP_HTML = b'''<!DOCTYPE html><html><title>404</title><body>The page you requested was not found. The server is powered by <a href="https://github.com/fatedier/frp">frp</a>. Faithfully yours, frp.</body></html>'''


class Response:
    def __init__(self, status, payload=None, *, content=None, content_type=None, headers=None):
        self.status_code = status
        self.headers = dict(headers or {})
        self.content = content if content is not None else json.dumps(payload).encode() if payload is not None else b""
        self.closed = False
        if content_type:
            self.headers["Content-Type"] = content_type

    def json(self):
        return json.loads(self.content)

    def iter_content(self, chunk_size):
        for offset in range(0, len(self.content), chunk_size):
            yield self.content[offset : offset + chunk_size]

    def close(self):
        self.closed = True


def valid_glb():
    chunk = b"{}  "
    return struct.pack("<4sII", b"glTF", 2, 20 + len(chunk)) + struct.pack("<II", len(chunk), 0x4E4F534A) + chunk


def json_response(status, payload, headers=None):
    return Response(status, payload, content_type="application/json", headers=headers)


def configure(monkeypatch, mode="normal"):
    monkeypatch.setenv("TRELLIS_API_KEY", "secret-test-value")
    monkeypatch.setenv("TRELLIS_MODE", mode)
    monkeypatch.setattr("trellis_service.time.sleep", lambda _seconds: None)


def install_fake(service, handler):
    calls = []

    def request(method, url, **kwargs):
        calls.append((method, url, kwargs))
        return handler(method, url, kwargs)

    service._session.request = request
    return calls


def successful_handler(_method, url, _kwargs):
    if url.endswith("/v1/jobs"):
        return json_response(202, {"id": "job-1", "status": "queued", "position": 1})
    if url.endswith("/result.glb"):
        return Response(200, content=valid_glb(), content_type="model/gltf-binary")
    return json_response(200, {"status": "done", "timings": {"generate_s": 1.2, "export_s": 0.3}})


def test_mode_defaults_and_mapping(monkeypatch):
    monkeypatch.delenv("TRELLIS_MODE", raising=False)
    assert configured_mode() == ("normal", "1024_cascade")
    monkeypatch.setenv("TRELLIS_MODE", "fast")
    assert configured_mode() == ("fast", "512")


def test_dotenv_is_resolved_from_module_directory_not_cwd(monkeypatch, tmp_path):
    monkeypatch.delenv("TRELLIS_API_KEY", raising=False)
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    experiment_copy = tmp_path / "experiment"
    experiment_copy.mkdir()
    source = Path(__file__).resolve().parents[1] / "trellis_service.py"
    module_path = experiment_copy / "trellis_service.py"
    module_path.write_bytes(source.read_bytes())
    (experiment_copy / ".env").write_text("TRELLIS_API_KEY=local-test-key\nTRELLIS_MODE=fast\n")
    monkeypatch.chdir(tmp_path)
    spec = importlib.util.spec_from_file_location("trellis_service_from_fixture", module_path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.configured_mode() == ("fast", "512")
    assert module.RemoteTrellisService().api_key == "local-test-key"
    assert "TRELLIS_API_KEY" not in __import__("os").environ


def test_invalid_mode_fails_before_network(monkeypatch, tmp_path):
    monkeypatch.setenv("TRELLIS_MODE", "turbo")
    with pytest.raises(TrellisError, match="TRELLIS_MODE"):
        RemoteTrellisService()


def test_unsupported_pipeline_conflict_fails_before_network(monkeypatch, tmp_path):
    configure(monkeypatch, "fast")
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    calls = install_fake(service, successful_handler)
    with pytest.raises(TrellisError, match="conflicts"):
        service.reconstruct([image], out_dir=str(tmp_path / "out"), pipeline_type="1024_cascade")
    assert calls == []


def test_missing_key_fails_before_post_and_does_not_store_secret(monkeypatch, tmp_path):
    monkeypatch.setenv("TRELLIS_MODE", "normal")
    monkeypatch.delenv("TRELLIS_API_KEY", raising=False)
    service = RemoteTrellisService()
    calls = install_fake(service, successful_handler)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    with pytest.raises(TrellisError, match="TRELLIS_API_KEY"):
        service.reconstruct([image], out_dir=str(tmp_path / "out"), asset_id="Chair0")
    assert calls == []
    assert "secret-test-value" not in str(service.last_report)


def test_success_auth_multipart_metadata_and_reuse(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "chair.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ntransparent-png")
    out = tmp_path / "out"
    service = RemoteTrellisService()
    calls = install_fake(service, successful_handler)
    result = service.reconstruct_many({"Chair0": image}, out_dir=str(out), seed=42)
    assert result == {"Chair0": str(out / "Chair0.glb")}
    assert [call[0] for call in calls] == ["POST", "GET", "GET"]
    post = calls[0][2]
    assert post["headers"] == {"X-API-Key": "secret-test-value"}
    assert post["allow_redirects"] is False
    assert post["data"] == {"pipeline_type": "1024_cascade", "seed": "42"}
    assert post["files"]["image"][2] == "image/png"
    assert post["files"]["image"][1] == image.read_bytes()
    metadata = json.loads((out / "Chair0.trellis.json").read_text())
    assert metadata["provider"] == "trellis-remote"
    assert metadata["job_id"] == "job-1"
    assert metadata["pipeline_type"] == "1024_cascade"
    assert metadata["glb_sha256"]
    assert "secret-test-value" not in json.dumps(metadata)

    monkeypatch.delenv("TRELLIS_API_KEY")
    cached = RemoteTrellisService()
    cached_calls = install_fake(cached, successful_handler)
    assert cached.reconstruct([image], out_dir=str(out), asset_id="Chair0") == str(out / "Chair0.glb")
    assert cached_calls == []
    assert cached.last_report["assets"][0]["cache_reused"] is True


def test_bytes_and_pil_inputs_preserve_png_transparency(monkeypatch, tmp_path):
    configure(monkeypatch)
    service = RemoteTrellisService()
    uploads = []

    def handler(method, url, kwargs):
        if method == "POST":
            uploads.append(kwargs["files"]["image"])
        return successful_handler(method, url, kwargs)

    install_fake(service, handler)
    png = b"\x89PNG\r\n\x1a\nalpha-channel"
    service.reconstruct_many({"Bytes": png}, out_dir=str(tmp_path / "bytes"))
    assert uploads[0][1] == png
    assert uploads[0][2] == "image/png"

    pil = pytest.importorskip("PIL.Image")
    image = pil.new("RGBA", (1, 1), (255, 0, 0, 64))
    service.reconstruct_many({"PIL": image}, out_dir=str(tmp_path / "pil"))
    from io import BytesIO

    encoded = pil.open(BytesIO(uploads[1][1]))
    assert encoded.mode == "RGBA"
    assert encoded.getpixel((0, 0))[3] == 64


@pytest.mark.parametrize("mode,pipeline", [("fast", "512"), ("normal", "1024_cascade")])
def test_effective_mode_is_sent_and_recorded(monkeypatch, tmp_path, mode, pipeline):
    configure(monkeypatch, mode)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    calls = install_fake(service, successful_handler)
    service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert calls[0][2]["data"]["pipeline_type"] == pipeline
    assert service.last_report["pipeline_type"] == pipeline


def test_multiple_assets_are_processed_in_input_order(monkeypatch, tmp_path):
    configure(monkeypatch)
    images = {}
    for asset in ("Chair0", "Table0"):
        image = tmp_path / f"{asset}.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n" + asset.encode())
        images[asset] = image
    service = RemoteTrellisService()
    posts = []

    def handler(method, url, kwargs):
        if method == "POST":
            posts.append(kwargs["files"]["image"][0])
        return successful_handler(method, url, kwargs)

    install_fake(service, handler)
    result = service.reconstruct_many(images, out_dir=str(tmp_path / "out"))
    assert posts == ["Chair0.png", "Table0.png"]
    assert list(result) == ["Chair0", "Table0"]


def test_busy_and_frp_submission_retry_are_bounded(monkeypatch, tmp_path):
    configure(monkeypatch)
    monkeypatch.setattr("trellis_service.BUSY_RETRY_DELAY_SECONDS", 0)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    submissions = iter([
        Response(404, content=FRP_HTML, content_type="text/html"),
        json_response(202, {"id": "job-1", "status": "queued"}),
    ])
    calls = install_fake(service, lambda method, url, _kw: next(submissions) if method == "POST" else successful_handler(method, url, _kw))
    service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert len([call for call in calls if call[0] == "POST"]) == 2

    service3 = RemoteTrellisService()
    monkeypatch.setattr("trellis_service.MAX_SUBMIT_ATTEMPTS", 2)
    repeated_frp = install_fake(service3, lambda _method, _url, _kw: Response(404, content=FRP_HTML, content_type="text/html"))
    with pytest.raises(AmbiguousSubmissionError, match="outcome is unknown"):
        service3.reconstruct([image], out_dir=str(tmp_path / "frp-exhausted"))
    assert len(repeated_frp) == 2
    assert json.loads((tmp_path / "frp-exhausted" / "asset.trellis.json").read_text())["status"] == "outcome_unknown"

    service2 = RemoteTrellisService()
    busy = install_fake(service2, lambda _method, _url, _kw: Response(503, content=b"busy", content_type="text/plain"))
    monkeypatch.setattr("trellis_service.MAX_SUBMIT_ATTEMPTS", 2)
    with pytest.raises(TrellisError, match="busy"):
        service2.reconstruct([image], out_dir=str(tmp_path / "busy"))
    assert len(busy) == 2


def test_documented_json_503_busy_response_retries_then_submits(monkeypatch, tmp_path):
    configure(monkeypatch)
    monkeypatch.setattr("trellis_service.BUSY_RETRY_DELAY_SECONDS", 0)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    responses = iter([
        json_response(503, {"error": "This device is currently in use"}),
        json_response(202, {"id": "accepted", "status": "queued"}),
    ])
    calls = install_fake(service, lambda method, url, _kw: next(responses) if method == "POST" else successful_handler(method, url, _kw))
    service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert [call[0] for call in calls].count("POST") == 2
    assert json.loads((tmp_path / "out" / "asset.trellis.json").read_text())["job_id"] == "accepted"


def test_persistent_documented_busy_is_retryable_on_later_invocation(monkeypatch, tmp_path):
    configure(monkeypatch)
    monkeypatch.setattr("trellis_service.BUSY_RETRY_DELAY_SECONDS", 0)
    monkeypatch.setattr("trellis_service.MAX_SUBMIT_ATTEMPTS", 2)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    out = tmp_path / "out"
    first = RemoteTrellisService()
    busy_calls = install_fake(first, lambda *_: json_response(503, {"error": "This device is currently in use"}))
    with pytest.raises(TrellisError, match="remained busy"):
        first.reconstruct([image], out_dir=str(out))
    assert len([call for call in busy_calls if call[0] == "POST"]) == 2
    assert json.loads((out / "asset.trellis.json").read_text())["status"] == "rejected"

    retry = RemoteTrellisService()
    retry_calls = install_fake(retry, successful_handler)
    retry.reconstruct([image], out_dir=str(out))
    assert len([call for call in retry_calls if call[0] == "POST"]) == 1


def test_auth_failure_does_not_retry(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    calls = install_fake(service, lambda *_: json_response(401, {"detail": "denied"}))
    with pytest.raises(TrellisError, match="authentication"):
        service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert len(calls) == 1


def test_ambiguous_post_is_never_resubmitted_after_restart(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    out = tmp_path / "out"
    service = RemoteTrellisService()
    calls = install_fake(service, lambda *_: (_ for _ in ()).throw(requests.Timeout("timeout")))
    with pytest.raises(AmbiguousSubmissionError):
        service.reconstruct([image], out_dir=str(out), asset_id="Chair0")
    assert len(calls) == 1
    service = RemoteTrellisService()
    calls = install_fake(service, successful_handler)
    with pytest.raises(AmbiguousSubmissionError, match="outcome is unknown"):
        service.reconstruct([image], out_dir=str(out), asset_id="Chair0")
    assert calls == []


def test_unrecognized_post_404_is_ambiguous_and_not_retried(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    calls = install_fake(service, lambda *_: Response(404, content=b"<html>unknown proxy page</html>", content_type="text/html"))
    with pytest.raises(AmbiguousSubmissionError, match="HTTP 404"):
        service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert len(calls) == 1
    assert json.loads((tmp_path / "out" / "asset.trellis.json").read_text())["status"] == "outcome_unknown"


def test_malformed_accepted_post_is_persisted_as_ambiguous(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    calls = install_fake(service, lambda *_: Response(202, content=b"", content_type="application/json"))
    with pytest.raises(AmbiguousSubmissionError, match="unknown"):
        service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert len(calls) == 1
    assert json.loads((tmp_path / "out" / "asset.trellis.json").read_text())["status"] == "outcome_unknown"


def test_accepted_job_with_malformed_optional_metadata_is_persisted(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    out = tmp_path / "out"
    phase = [0]
    def handler(method, url, _kwargs):
        if method == "POST":
            return json_response(202, {"id": "accepted-job", "status": ["unexpected"], "position": "soon", "waiting": {"count": 2}})
        if url.endswith("result.glb"):
            return Response(200, content=valid_glb(), content_type="model/gltf-binary")
        if phase[0] == 0:
            return Response(502, content=b"temporary gateway")
        return json_response(200, {"status": "done", "timings": "unknown display value"})

    service = RemoteTrellisService()
    calls = install_fake(service, handler)
    with pytest.raises(TrellisError, match="status failed"):
        service.reconstruct([image], out_dir=str(out))
    interrupted = json.loads((out / "asset.trellis.json").read_text())
    assert interrupted["job_id"] == "accepted-job"
    assert interrupted["status"] == "interrupted"

    phase[0] = 1
    resumed = RemoteTrellisService()
    resumed_calls = install_fake(resumed, handler)
    resumed.reconstruct([image], out_dir=str(out))
    metadata = json.loads((out / "asset.trellis.json").read_text())
    assert metadata["job_id"] == "accepted-job"
    assert metadata["status"] == "done"
    assert metadata["position"] is None
    assert metadata["waiting"] is None
    assert metadata["timings"] is None
    assert [call[0] for call in calls + resumed_calls].count("POST") == 1


def test_generic_503_is_ambiguous_and_not_retried(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    calls = install_fake(service, lambda *_: Response(503, content=b"upstream gateway failure", content_type="text/plain"))
    with pytest.raises(AmbiguousSubmissionError):
        service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert len(calls) == 1
    assert json.loads((tmp_path / "out" / "asset.trellis.json").read_text())["status"] == "outcome_unknown"


def test_server_diagnostics_are_redacted_from_reports_and_sidecars(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()

    def handler(method, _url, _kwargs):
        if method == "POST":
            return json_response(202, {"id": "job-1", "status": "queued"})
        return json_response(200, {"status": "failed", "error": "secret-test-value api_key=LEAKME API key: SPACELEAK Bearer bearer-leak"})

    install_fake(service, handler)
    with pytest.raises(TrellisError, match="job failed") as exc_info:
        service.reconstruct([image], out_dir=str(tmp_path / "out"))
    persisted = (tmp_path / "out" / "asset.trellis.json").read_text()
    report = json.dumps(service.last_report)
    assert "secret-test-value" not in persisted + report + str(exc_info.value)
    assert all(value not in persisted + report + str(exc_info.value) for value in ("LEAKME", "SPACELEAK", "bearer-leak"))
    assert "[REDACTED]" in persisted + report


def test_frp_outage_during_poll_and_download_reuses_same_job(monkeypatch, tmp_path):
    configure(monkeypatch)
    monkeypatch.setattr("trellis_service.FRP_RETRY_SECONDS", 0)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    status_responses = iter([
        json_response(200, {"status": "running"}),
        Response(404, content=FRP_HTML, content_type="text/html"),
        json_response(200, {"status": "done"}),
    ])
    download_responses = iter([
        Response(404, content=FRP_HTML, content_type="text/html"),
        Response(200, content=valid_glb(), content_type="model/gltf-binary"),
    ])

    def handler(method, url, _kwargs):
        if method == "POST":
            return json_response(202, {"id": "job-1", "status": "queued"})
        if url.endswith("result.glb"):
            return next(download_responses)
        return next(status_responses)

    calls = install_fake(service, handler)
    result = service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert result
    assert [call[1].split("/v1/jobs/")[-1] for call in calls if call[0] == "GET"] == [
        "job-1", "job-1", "job-1", "job-1/result.glb", "job-1/result.glb"
    ]


def test_persistent_frp_polling_stops_at_deadline_and_retains_job(monkeypatch, tmp_path):
    configure(monkeypatch)
    clock = [0.0]
    monkeypatch.setattr("trellis_service.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("trellis_service.time.sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr("trellis_service.MAX_ASSET_SECONDS", 3)
    monkeypatch.setattr("trellis_service.MAX_POLL_SECONDS", 100)
    monkeypatch.setattr("trellis_service.FRP_RETRY_SECONDS", 1)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    calls = install_fake(
        service,
        lambda method, _url, _kw: json_response(202, {"id": "job-1", "status": "queued"})
        if method == "POST"
        else Response(404, content=FRP_HTML, content_type="text/html"),
    )
    with pytest.raises(TrellisError, match="deadline"):
        service.reconstruct([image], out_dir=str(tmp_path / "out"))
    status_gets = [call for call in calls if call[0] == "GET"]
    assert len(status_gets) == 3
    sidecar = json.loads((tmp_path / "out" / "asset.trellis.json").read_text())
    assert sidecar["job_id"] == "job-1"
    assert sidecar["status"] == "interrupted"


def test_poll_deadline_restart_resumes_and_downloads_without_second_post(monkeypatch, tmp_path):
    configure(monkeypatch)
    clock = [0.0]
    monkeypatch.setattr("trellis_service.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("trellis_service.time.sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr("trellis_service.MAX_ASSET_SECONDS", 100)
    monkeypatch.setattr("trellis_service.MAX_POLL_SECONDS", 2)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    out = tmp_path / "out"
    phase = [0]

    def handler(method, url, _kwargs):
        if method == "POST":
            return json_response(202, {"id": "resumable-job", "status": "queued"})
        if url.endswith("result.glb"):
            return Response(200, content=valid_glb(), content_type="model/gltf-binary")
        if phase[0] == 0:
            return json_response(200, {"status": "running"})
        return json_response(200, {"status": "done"})

    first = RemoteTrellisService()
    calls = install_fake(first, handler)
    with pytest.raises(TrellisError, match="deadline"):
        first.reconstruct([image], out_dir=str(out))
    assert json.loads((out / "asset.trellis.json").read_text())["status"] == "interrupted"

    phase[0] = 1
    second = RemoteTrellisService()
    second_calls = install_fake(second, handler)
    second.reconstruct([image], out_dir=str(out))
    assert second.last_report["assets"][0]["resumed"] is True
    assert len([call for call in calls + second_calls if call[0] == "POST"]) == 1
    assert (out / "asset.glb").is_file()


def test_download_deadline_is_checked_while_streaming_and_response_closes(monkeypatch, tmp_path):
    configure(monkeypatch)
    clock = [0.0]
    monkeypatch.setattr("trellis_service.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("trellis_service.MAX_ASSET_SECONDS", 1)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    streamed = Response(200, content=valid_glb(), content_type="model/gltf-binary")

    def slow_chunks(chunk_size):
        clock[0] = 2.0
        yield valid_glb()

    streamed.iter_content = slow_chunks
    service = RemoteTrellisService()
    calls = install_fake(service, lambda method, url, _kw: json_response(202, {"id": "job-1", "status": "queued"}) if method == "POST" else json_response(200, {"status": "done"}) if not url.endswith("result.glb") else streamed)
    with pytest.raises(TrellisError, match="deadline"):
        service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert streamed.closed
    assert not (tmp_path / "out" / "asset.glb.part").exists()
    assert len([call for call in calls if call[0] == "POST"]) == 1


def test_stream_request_exception_closes_response_before_retry(monkeypatch, tmp_path):
    configure(monkeypatch)
    monkeypatch.setattr("trellis_service.GET_BACKOFF_SECONDS", (0, 0))
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    broken = Response(200, content=valid_glb(), content_type="model/gltf-binary")
    original_iter = broken.iter_content

    def broken_chunks(chunk_size):
        yield from original_iter(chunk_size)
        raise requests.ConnectionError("stream interrupted")

    broken.iter_content = broken_chunks
    downloads = iter([broken, Response(200, content=valid_glb(), content_type="model/gltf-binary")])
    service = RemoteTrellisService()
    calls = install_fake(service, lambda method, url, _kw: json_response(202, {"id": "job-1", "status": "queued"}) if method == "POST" else json_response(200, {"status": "done"}) if not url.endswith("result.glb") else next(downloads))
    service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert broken.closed
    assert len([call for call in calls if call[1].endswith("result.glb")]) == 2


def test_failed_download_response_closes_before_retry(monkeypatch, tmp_path):
    configure(monkeypatch)
    monkeypatch.setattr("trellis_service.GET_BACKOFF_SECONDS", (0, 0))
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    failed = Response(502, content=b"gateway")
    success = Response(200, content=valid_glb(), content_type="model/gltf-binary")
    responses = iter([failed, success])
    service = RemoteTrellisService()
    calls = install_fake(service, lambda method, url, _kw: json_response(202, {"id": "job-1", "status": "queued"}) if method == "POST" else json_response(200, {"status": "done"}) if not url.endswith("result.glb") else next(responses))
    service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert failed.closed and success.closed
    assert len([call for call in calls if call[1].endswith("result.glb")]) == 2


def test_status_json_404_is_explicit_lost_job(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    calls = install_fake(service, lambda method, _url, _kw: json_response(202, {"id": "gone", "status": "queued"}) if method == "POST" else json_response(404, {"error": "not found"}))
    with pytest.raises(LostJobError, match="missing or expired"):
        service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert json.loads((tmp_path / "out" / "asset.trellis.json").read_text())["status"] == "lost"
    assert len(calls) == 2


def test_corrupt_metadata_stops_before_new_submission(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    out = tmp_path / "out"
    out.mkdir()
    (out / "asset.trellis.json").write_text("{broken json")
    service = RemoteTrellisService()
    calls = install_fake(service, successful_handler)
    with pytest.raises(TrellisError, match="unreadable"):
        service.reconstruct([image], out_dir=str(out))
    assert calls == []


@pytest.mark.parametrize(
    "body,content_type",
    [(b"", "application/json"), (b"{broken", "application/json"), (b"<html>bad</html>", "text/html")],
)
def test_poll_malformed_empty_or_html_response_is_bounded(monkeypatch, tmp_path, body, content_type):
    configure(monkeypatch)
    monkeypatch.setattr("trellis_service.GET_BACKOFF_SECONDS", (0, 0))
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    calls = install_fake(service, lambda method, _url, _kw: json_response(202, {"id": "job-1", "status": "queued"}) if method == "POST" else Response(200, content=body, content_type=content_type))
    with pytest.raises(TrellisError, match="status failed"):
        service.reconstruct([image], out_dir=str(tmp_path / "out"))
    assert len(calls) == 4


@pytest.mark.parametrize("status", [502, 504])
def test_gateway_failures_retry_same_job(monkeypatch, tmp_path, status):
    configure(monkeypatch)
    monkeypatch.setattr("trellis_service.GET_BACKOFF_SECONDS", (0, 0))
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    responses = iter([Response(status, content=b"gateway"), json_response(200, {"status": "done"})])
    calls = install_fake(service, lambda method, url, _kw: json_response(202, {"id": "job-1", "status": "queued"}) if method == "POST" else Response(200, content=valid_glb(), content_type="model/gltf-binary") if url.endswith("result.glb") else next(responses))
    service.reconstruct([image], out_dir=str(tmp_path / "out"))
    status_calls = [call for call in calls if call[0] == "GET" and not call[1].endswith("result.glb")]
    assert len(status_calls) == 2
    assert all("job-1" in call[1] for call in status_calls)


def test_resume_known_job_without_post(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    payload = b"\x89PNG\r\n\x1a\ncontent"
    image.write_bytes(payload)
    out = tmp_path / "out"
    out.mkdir()
    _atomic_json(out / "Chair0.trellis.json", {
        "provider": "trellis-remote", "asset_id": "Chair0", "image_sha256": __import__("hashlib").sha256(payload).hexdigest(),
        "mode": "normal", "pipeline_type": "1024_cascade", "seed": 42, "status": "running", "job_id": "job-existing",
    })
    service = RemoteTrellisService()
    calls = install_fake(service, lambda method, url, _kw: json_response(200, {"status": "done"}) if method == "GET" and not url.endswith("result.glb") else Response(200, content=valid_glb(), content_type="model/gltf-binary"))
    service.reconstruct([image], out_dir=str(out), asset_id="Chair0")
    assert [call[0] for call in calls] == ["GET", "GET"]
    assert service.last_report["assets"][0]["resumed"] is True


def test_invalid_glb_is_not_saved_and_retry_downloads_same_job(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    downloads = iter([Response(200, content=b"not a GLB", content_type="model/gltf-binary"), Response(200, content=valid_glb(), content_type="model/gltf-binary")])
    calls = install_fake(service, lambda method, url, _kw: json_response(202, {"id": "job-1", "status": "queued"}) if method == "POST" else json_response(200, {"status": "done"}) if not url.endswith("result.glb") else next(downloads))
    out = tmp_path / "out"
    service.reconstruct([image], out_dir=str(out))
    assert len([call for call in calls if call[0] == "POST"]) == 1
    assert len([call for call in calls if call[1].endswith("result.glb")]) == 2
    assert not (out / "asset.glb.part").exists()


def test_changed_mode_or_seed_misses_cache(monkeypatch, tmp_path):
    configure(monkeypatch, "fast")
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    out = tmp_path / "out"
    service = RemoteTrellisService()
    install_fake(service, successful_handler)
    service.reconstruct([image], out_dir=str(out), seed=42)

    configure(monkeypatch, "normal")
    service = RemoteTrellisService()
    calls = install_fake(service, successful_handler)
    service.reconstruct([image], out_dir=str(out), seed=42)
    assert [call[0] for call in calls].count("POST") == 1

    service = RemoteTrellisService()
    calls = install_fake(service, successful_handler)
    service.reconstruct([image], out_dir=str(out), seed=43)
    assert [call[0] for call in calls].count("POST") == 1

    reverse_out = tmp_path / "reverse"
    configure(monkeypatch, "normal")
    service = RemoteTrellisService()
    install_fake(service, successful_handler)
    service.reconstruct([image], out_dir=str(reverse_out), seed=42)
    configure(monkeypatch, "fast")
    service = RemoteTrellisService()
    calls = install_fake(service, successful_handler)
    service.reconstruct([image], out_dir=str(reverse_out), seed=42)
    assert [call[0] for call in calls].count("POST") == 1


def test_changed_reference_image_misses_cache(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nfirst")
    out = tmp_path / "out"
    service = RemoteTrellisService()
    install_fake(service, successful_handler)
    service.reconstruct([image], out_dir=str(out))
    image.write_bytes(b"\x89PNG\r\n\x1a\nsecond")
    service = RemoteTrellisService()
    calls = install_fake(service, successful_handler)
    service.reconstruct([image], out_dir=str(out))
    assert [call[0] for call in calls].count("POST") == 1


def test_failed_regeneration_keeps_old_glb_but_reports_failure(monkeypatch, tmp_path):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nnew-image")
    out = tmp_path / "out"
    out.mkdir()
    output = out / "asset.glb"
    old_glb = valid_glb()
    output.write_bytes(old_glb)
    from trellis_service import _sha256

    _atomic_json(out / "asset.trellis.json", {
        "provider": "trellis-remote", "asset_id": "asset", "image_sha256": _sha256(b"\x89PNG\r\n\x1a\nold-image"),
        "mode": "normal", "pipeline_type": "1024_cascade", "seed": 42, "status": "done",
        "job_id": "old-job", "glb_sha256": _sha256(old_glb),
    })
    service = RemoteTrellisService()
    calls = install_fake(service, lambda method, _url, _kw: json_response(202, {"id": "new-job", "status": "queued"}) if method == "POST" else json_response(200, {"status": "failed", "error": "generation failed"}))
    with pytest.raises(TrellisError, match="job failed"):
        service.reconstruct([image], out_dir=str(out))
    assert output.read_bytes() == old_glb
    assert service.last_report["assets"][0]["status"] == "failed"
    assert len([call for call in calls if call[0] == "POST"]) == 1


def test_outage_on_later_asset_preserves_earlier_completed_assets(monkeypatch, tmp_path):
    configure(monkeypatch)
    monkeypatch.setattr("trellis_service.GET_BACKOFF_SECONDS", (0, 0))
    first = tmp_path / "Chair.png"
    second = tmp_path / "Table.png"
    first.write_bytes(b"\x89PNG\r\n\x1a\nchair")
    second.write_bytes(b"\x89PNG\r\n\x1a\ntable")
    service = RemoteTrellisService()
    post_names = []

    def handler(method, url, kwargs):
        if method == "POST":
            name = kwargs["files"]["image"][0]
            post_names.append(name)
            return json_response(202, {"id": name, "status": "queued"})
        if "/Table.png" in url or url.endswith("/Table/result.glb"):
            return Response(502, content=b"proxy unavailable")
        return successful_handler(method, url, kwargs)

    calls = install_fake(service, handler)
    with pytest.raises(TrellisError):
        service.reconstruct_many({"Chair": first, "Table": second}, out_dir=str(tmp_path / "out"))
    assert post_names == ["Chair.png", "Table.png"]
    assert (tmp_path / "out" / "Chair.glb").is_file()
    assert json.loads((tmp_path / "out" / "Chair.trellis.json").read_text())["status"] == "done"
    assert len([call for call in calls if call[0] == "POST"]) == 2
    assert service.last_report["assets"][0]["status"] == "done"
    assert service.last_report["assets"][1]["status"] == "failed"


@pytest.mark.parametrize("asset_id", ["../escape", "a/b", "a\\b", "", ".."])
def test_asset_ids_cannot_escape_output(monkeypatch, tmp_path, asset_id):
    configure(monkeypatch)
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\ncontent")
    service = RemoteTrellisService()
    calls = install_fake(service, successful_handler)
    with pytest.raises(TrellisError, match="asset ID"):
        service.reconstruct([image], out_dir=str(tmp_path / "out"), asset_id=asset_id)
    assert calls == []
