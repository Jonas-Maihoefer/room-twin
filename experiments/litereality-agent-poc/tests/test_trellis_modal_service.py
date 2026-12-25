import base64
import json
import struct
from pathlib import Path

import pytest

import trellis_modal_service as modal_module
from trellis_modal_service import ModalTrellisError, ModalTrellisService, TrellisRouterService


def glb():
    chunk = b'{"asset":{"version":"2.0"}}'
    chunk += b" " * ((-len(chunk)) % 4)
    return struct.pack("<4sII", b"glTF", 2, 20 + len(chunk)) + struct.pack("<II", len(chunk), 0x4E4F534A) + chunk


class Call:
    def __init__(self, value=None, object_id="fc-test"):
        self.object_id = object_id
        self.value = value or {"glb_b64": base64.b64encode(glb()).decode()}
        self.gets = 0

    def get(self, timeout=None):
        self.gets += 1
        assert timeout == 1200
        return self.value


class FakeFunction:
    def __init__(self, call=None):
        self.call = call or Call()
        self.requests = []

    def spawn(self, request):
        self.requests.append(request)
        return self.call


@pytest.fixture(autouse=True)
def clean_config(monkeypatch):
    monkeypatch.setattr(modal_module, "ENV_CONFIG", {})
    monkeypatch.setattr(modal_module, "validate_configuration", lambda *a, **k: {})
    monkeypatch.setattr(modal_module, "_config", lambda key, default="": {
        "TRELLIS_MODE": "normal", "TRELLIS_BACKEND": "modal", "MODAL_TRELLIS_APP": "litereality-trellis-l4",
        "MODAL_TRELLIS_FUNCTION": "trellis", "MODAL_ENVIRONMENT": "main", "MODAL_GPU_USD_PER_SECOND": "0.000206",
        "TRELLIS_USAGE_LOG": "",
    }.get(key, default))


@pytest.mark.parametrize("mode,pipeline", [("fast", "512"), ("normal", "1024_cascade")])
def test_modal_contract_atomic_glb_and_quality_modes(monkeypatch, tmp_path, mode, pipeline):
    monkeypatch.setattr(modal_module, "_config", lambda key, default="": {
        "TRELLIS_MODE": mode, "TRELLIS_BACKEND": "modal", "MODAL_GPU_USD_PER_SECOND": "0.000206",
        "TRELLIS_USAGE_LOG": "",
    }.get(key, default))
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    function = FakeFunction()
    service = ModalTrellisService(client=function)
    result = service.reconstruct_many({"Chair0": image}, out_dir=str(tmp_path / "out"), seed=42)
    assert Path(result["Chair0"]).read_bytes() == glb()
    assert function.requests == [{"image_b64": base64.b64encode(image.read_bytes()).decode(), "seed": 42,
        "pipeline_type": pipeline, "texture_size": 1024, "simplify": 0.95}]
    meta = json.loads((tmp_path / "out" / "Chair0.trellis.json").read_text())
    assert meta["provider"] == "modal" and meta["status"] == "done"
    assert meta["cost"]["actual_usd"] is None
    assert "not billed GPU time" in meta["cost"]["pricing_basis"]


def test_bad_base64_and_glb_fail_without_final_file(tmp_path):
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    malformed_json = struct.pack("<4sII", b"glTF", 2, 24) + struct.pack("<II", 4, 0x4E4F534A) + b"nope"
    for bad_response in ({"glb_b64": "!!!"}, {"glb_b64": base64.b64encode(malformed_json).decode()},
                         {"glb_b64": base64.b64encode(b"not-glb").decode()}):
        service = ModalTrellisService(client=FakeFunction(Call(bad_response)))
        with pytest.raises(ModalTrellisError):
            service.reconstruct_many({"Chair0": image}, out_dir=str(tmp_path / str(len(bad_response))))
        assert not list((tmp_path / str(len(bad_response))).glob("*.glb"))


def test_modal_experiment_budget_persists_unresolved_reservation(monkeypatch, tmp_path):
    class InterruptedCall(Call):
        def get(self, timeout=None):
            raise TimeoutError("result unavailable")

    monkeypatch.setenv("LR_MODAL_BUDGET_LEDGER", str(tmp_path / "modal-budget.sqlite"))
    monkeypatch.setenv("LR_MODAL_BUDGET_USD", "0.60")
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    first = ModalTrellisService(client=FakeFunction(InterruptedCall()))
    with pytest.raises(TimeoutError):
        first.reconstruct_many({"Chair0": image}, out_dir=str(tmp_path / "first"))

    transport = FakeFunction()
    second = ModalTrellisService(client=transport)
    with pytest.raises(ModalTrellisError, match="budget cannot cover"):
        second.reconstruct_many({"Chair1": image}, out_dir=str(tmp_path / "second"))
    assert transport.requests == []
    assert not (tmp_path / "second" / "Chair1.trellis.json").exists()


def test_interrupted_call_recovers_by_id_without_second_paid_submission(tmp_path):
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    first_call = Call()
    first = ModalTrellisService(client=FakeFunction(first_call))
    first.reconstruct_many({"Chair0": image}, out_dir=str(tmp_path / "out"))
    assert first_call.gets == 1
    # A completed record is a cache hit; a persisted pending call is tested by changing
    # only status and removing the completed artifact, then restoring through from_id.
    sidecar = tmp_path / "out" / "Chair0.trellis.json"
    meta = json.loads(sidecar.read_text())
    meta["status"] = "interrupted"
    (tmp_path / "out" / "Chair0.glb").unlink()
    sidecar.write_text(json.dumps(meta))
    class Recoverable(FakeFunction):
        def from_id(self, call_id):
            assert call_id == "fc-test"
            return self.call
    recovered_call = Call()
    transport = Recoverable(recovered_call)
    second = ModalTrellisService(client=transport)
    second.reconstruct_many({"Chair0": image}, out_dir=str(tmp_path / "out"))
    assert transport.requests == []
    assert recovered_call.gets == 1


def test_malformed_metadata_and_unresolved_provider_prevent_duplicate_dispatch(tmp_path):
    image = tmp_path / "input.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    out = tmp_path / "out"; out.mkdir()
    (out / "Chair0.trellis.json").write_text(json.dumps({"provider": "modal", "status": "outcome_unknown"}))
    function = FakeFunction()
    with pytest.raises(ModalTrellisError, match="ambiguous"):
        ModalTrellisService(client=function).reconstruct_many({"Chair0": image}, out_dir=str(out))
    assert function.requests == []


def test_cache_provenance_matches_explicit_provider_and_auto_accepts_both(monkeypatch, tmp_path):
    from trellis_service import _sha256, _sha256_file
    image = tmp_path / "input.png"; image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    output = tmp_path / "asset.glb"; output.write_bytes(glb())
    meta = {"provider": "trellis-remote", "asset_id": "asset", "image_sha256": _sha256(image.read_bytes()),
        "seed": 42, "mode": "normal", "pipeline_type": "1024_cascade", "status": "done",
        "glb_sha256": _sha256_file(output)}
    assert TrellisRouterService().cache_matches(meta, output, meta["image_sha256"], 42) is False
    monkeypatch.setattr(modal_module, "_config", lambda key, default="": {
        "TRELLIS_BACKEND": "auto", "TRELLIS_MODE": "normal", "TRELLIS_USAGE_LOG": "",
    }.get(key, default))
    assert TrellisRouterService().cache_matches(meta, output, meta["image_sha256"], 42) is True
    assert TrellisRouterService().cache_matches(meta, output, "different", 42) is False


@pytest.mark.parametrize("status", ["queued", "running", "interrupted", "failed", "lost", "outcome_unknown"])
def test_router_never_treats_unfinished_university_sidecars_as_cache_hits(monkeypatch, tmp_path, status):
    from trellis_service import _sha256, _sha256_file
    monkeypatch.setattr(modal_module, "_config", lambda key, default="": {
        "TRELLIS_BACKEND": "auto", "TRELLIS_MODE": "normal", "TRELLIS_USAGE_LOG": "",
    }.get(key, default))
    image = tmp_path / "reference.png"; image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    output = tmp_path / "Chair0.glb"; output.write_bytes(glb())
    meta = {"provider": "trellis-remote", "asset_id": "Chair0", "image_sha256": _sha256(image.read_bytes()),
        "seed": 42, "mode": "normal", "pipeline_type": "1024_cascade", "status": status,
        "service_url": "https://trellis.aurilabs.de", "glb_sha256": _sha256_file(output)}
    assert not TrellisRouterService().cache_matches(meta, output, meta["image_sha256"], 42)


@pytest.mark.parametrize("backend", ["university", "modal", "auto"])
@pytest.mark.parametrize("state", ["lost", "failed", "outcome_unknown", "queued", "interrupted"])
def test_provider_switch_routes_unresolved_attempt_to_original_adapter(monkeypatch, tmp_path, backend, state):
    monkeypatch.setattr(modal_module, "_config", lambda key, default="": {
        "TRELLIS_BACKEND": backend, "TRELLIS_MODE": "normal", "TRELLIS_USAGE_LOG": "",
    }.get(key, default))
    monkeypatch.setattr(modal_module, "university_readiness", lambda: pytest.fail("must not preflight unresolved work"))
    image = tmp_path / "reference.png"; image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    out = tmp_path / "out"; out.mkdir()
    (out / "Chair0.trellis.json").write_text(json.dumps({"provider": "modal", "asset_id": "Chair0", "status": state}))
    calls = []
    class Original:
        last_report = {"assets": []}
        def reconstruct_many(self, *args, **kwargs):
            calls.append("modal")
            raise ModalTrellisError("manual recovery required")
    class Other:
        last_report = {"assets": []}
        def reconstruct_many(self, *args, **kwargs):
            calls.append("university")
            raise AssertionError("must not switch providers")
    router = TrellisRouterService()
    monkeypatch.setattr(router, "_service", lambda provider: Original() if provider == "modal" else Other())
    with pytest.raises(ModalTrellisError, match="manual recovery"):
        router.reconstruct_many({"Chair0": image}, out_dir=str(out))
    assert calls == ["modal"]


def test_modal_cache_rejects_bad_asset_checksum_and_glb(monkeypatch, tmp_path):
    from trellis_service import _sha256, _sha256_file
    monkeypatch.setattr(modal_module, "_config", lambda key, default="": {
        "TRELLIS_BACKEND": "modal", "TRELLIS_MODE": "normal", "TRELLIS_USAGE_LOG": "",
        "MODAL_TRELLIS_APP": "litereality-trellis-l4", "MODAL_TRELLIS_FUNCTION": "trellis", "MODAL_ENVIRONMENT": "main",
    }.get(key, default))
    image = b"\x89PNG\r\n\x1a\nimage"
    output = tmp_path / "Chair0.glb"; output.write_bytes(glb())
    meta = {"provider": "modal", "asset_id": "Chair0", "image_sha256": _sha256(image),
        "seed": 42, "mode": "normal", "pipeline_type": "1024_cascade", "status": "done",
        "deployment": modal_module.configured_deployment_identity(), "glb_sha256": _sha256_file(output)}
    router = TrellisRouterService()
    assert router.cache_matches(meta, output, _sha256(image), 42)
    assert not router.cache_matches({**meta, "asset_id": "Other"}, output, _sha256(image), 42)
    assert not router.cache_matches({**meta, "glb_sha256": "wrong"}, output, _sha256(image), 42)
    output.write_bytes(b"not-glb")
    assert not router.cache_matches(meta, output, _sha256(image), 42)


def test_auto_checks_readiness_per_asset_and_uses_mixed_providers(monkeypatch, tmp_path):
    monkeypatch.setattr(modal_module, "_config", lambda key, default="": {
        "TRELLIS_BACKEND": "auto", "TRELLIS_MODE": "normal", "MODAL_GPU_USD_PER_SECOND": "0.000206",
        "TRELLIS_USAGE_LOG": "",
    }.get(key, default))
    checks = iter([(False, "dns_or_connection_failure_before_submission"), (True, None)])
    seen = []
    def readiness():
        value = next(checks); seen.append(value); return value
    monkeypatch.setattr(modal_module, "university_readiness", readiness)
    class Service:
        def __init__(self, provider): self.provider = provider; self.last_report = {"assets": [{"status": "done"}]}
        def reconstruct_many(self, items, *, out_dir, **kwargs):
            return {key: f"{self.provider}:{key}" for key in items}
    services = {"university": Service("university"), "modal": Service("modal")}
    router = TrellisRouterService()
    monkeypatch.setattr(router, "_service", lambda provider: services[provider])
    image = tmp_path / "input.png"; image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    result = router.reconstruct_many({"Chair0": image, "Table0": image}, out_dir=str(tmp_path / "out"))
    assert result == {"Chair0": "modal:Chair0", "Table0": "university:Table0"}
    assert len(seen) == 2
    assert [a["actual_backend"] for a in router.last_report["assets"]] == ["modal", "university"]


def test_explicit_modal_never_checks_university(monkeypatch, tmp_path):
    monkeypatch.setattr(modal_module, "university_readiness", lambda: pytest.fail("must not probe university"))
    router = TrellisRouterService()
    assert router.backend == "modal"


@pytest.mark.parametrize("status,body,content_type,available,category", [
    (404, b'{"detail":"not found"}', "application/json", True, None),
    (404, b'<html>The page you requested was not found. The server is powered by <a>frp</a></html>', "text/html", False,
     "verified_frp_reverse_proxy_outage"),
])
def test_readiness_uses_documented_get_contract(monkeypatch, status, body, content_type, available, category):
    import requests
    from trellis_service import ENV_CONFIG
    class Response:
        status_code = status
        content = body
        headers = {"Content-Type": content_type}
        def json(self): return json.loads(body)
        def close(self): self.closed = True
    calls = []
    monkeypatch.setattr(requests, "get", lambda *a, **k: (calls.append((a, k)) or Response()))
    monkeypatch.setattr("trellis_service.ENV_CONFIG", {"TRELLIS_API_KEY": "secret"})
    assert modal_module.university_readiness() == (available, category)
    args, kwargs = calls[0]
    assert "/v1/jobs/room-twin-readiness-probe" in args[0]
    assert kwargs["timeout"] == (2, 3) and kwargs["allow_redirects"] is False
    assert kwargs["headers"]["X-API-Key"] == "secret"


@pytest.mark.parametrize("exc", [
    __import__("requests").exceptions.ConnectTimeout("timeout"),
    __import__("requests").exceptions.ConnectionError("dns"),
])
def test_readiness_classifies_bounded_transport_failures(monkeypatch, exc):
    import requests
    monkeypatch.setattr(requests, "get", lambda *a, **k: (_ for _ in ()).throw(exc))
    monkeypatch.setattr("trellis_service.ENV_CONFIG", {"TRELLIS_API_KEY": "secret"})
    available, reason = modal_module.university_readiness()
    assert available is False and "before_submission" in reason


@pytest.mark.parametrize("exc", [
    RuntimeError("authentication rejected"),
    RuntimeError("ambiguous submission; do not retry"),
])
def test_auto_does_not_hide_university_auth_or_ambiguous_generation_errors(monkeypatch, tmp_path, exc):
    monkeypatch.setattr(modal_module, "_config", lambda key, default="": {
        "TRELLIS_BACKEND": "auto", "TRELLIS_MODE": "normal", "TRELLIS_USAGE_LOG": "",
    }.get(key, default))
    monkeypatch.setattr(modal_module, "university_readiness", lambda: (True, None))
    calls = []
    class Failing:
        last_report = {"assets": []}
        def reconstruct_many(self, *a, **k): calls.append("university"); raise exc
    class Paid:
        last_report = {"assets": []}
        def reconstruct_many(self, *a, **k): calls.append("modal"); return {"Chair0": "modal"}
    router = TrellisRouterService()
    monkeypatch.setattr(router, "_service", lambda provider: Failing() if provider == "university" else Paid())
    image = tmp_path / "input.png"; image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    with pytest.raises(type(exc)):
        router.reconstruct_many({"Chair0": image}, out_dir=str(tmp_path / "out"))
    assert calls == ["university"]


def test_typed_preacceptance_unavailability_can_fall_back(monkeypatch, tmp_path):
    monkeypatch.setattr(modal_module, "_config", lambda key, default="": {
        "TRELLIS_BACKEND": "auto", "TRELLIS_MODE": "normal", "TRELLIS_USAGE_LOG": "",
    }.get(key, default))
    monkeypatch.setattr(modal_module, "university_readiness", lambda: (True, None))
    class University:
        last_report = {"assets": []}
        def reconstruct_many(self, *a, **k): raise modal_module.UniversityUnavailableError("connect_failed_before_post")
    class Paid:
        last_report = {"assets": [{"status": "done"}]}
        def reconstruct_many(self, items, **kwargs): return {key: "modal-output" for key in items}
    router = TrellisRouterService()
    monkeypatch.setattr(router, "_service", lambda provider: University() if provider == "university" else Paid())
    image = tmp_path / "input.png"; image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    assert router.reconstruct_many({"Chair0": image}, out_dir=str(tmp_path / "out"))["Chair0"] == "modal-output"
    assert router.last_report["assets"][0]["actual_backend"] == "modal"


def test_real_university_adapter_classifies_verified_frp_post_as_preacceptance_fallback(monkeypatch, tmp_path):
    import requests
    import trellis_service as university_module
    monkeypatch.setattr(modal_module, "_config", lambda key, default="": {
        "TRELLIS_BACKEND": "auto", "TRELLIS_MODE": "normal", "TRELLIS_USAGE_LOG": "",
    }.get(key, default))
    monkeypatch.setattr(university_module, "ENV_CONFIG", {
        "TRELLIS_BACKEND": "auto", "TRELLIS_API_KEY": "test-key", "TRELLIS_USAGE_LOG": "",
    })
    monkeypatch.setattr(modal_module, "university_readiness", lambda: (True, None))
    class Response:
        status_code = 404
        content = b'<html><body>The page you requested was not found. The server is powered by <a href="https://github.com/fatedier/frp">frp</a>.</body></html>'
        headers = {"Content-Type": "text/html"}
        def close(self): pass
        def json(self): raise ValueError("not json")
    calls = []
    monkeypatch.setattr(requests.Session, "request", lambda self, method, url, **kwargs:
                        (calls.append((method, url)) or Response()))
    class Paid:
        last_report = {"assets": [{"status": "done", "function_call_id": "fc-1"}]}
        def reconstruct_many(self, items, **kwargs): return {key: "modal-output.glb" for key in items}
    router = TrellisRouterService()
    monkeypatch.setattr(router, "_service", lambda provider: university_module.RemoteTrellisService() if provider == "university" else Paid())
    image = tmp_path / "input.png"; image.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    assert router.reconstruct_many({"Chair0": image}, out_dir=str(tmp_path / "out"))["Chair0"] == "modal-output.glb"
    assert calls and calls[0][0] == "POST"
    assert router.last_report["assets"][0]["fallback_reason"] == "verified_frp_reverse_proxy_outage"
