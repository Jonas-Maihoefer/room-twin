"""Explicit pytest plugin only for replaying fake upstream runner/ingest tests."""

import pytest


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    from litereality_agent.models import gateway_vlm

    def denied(*args, **kwargs):
        raise AssertionError("offline test attempted network")

    monkeypatch.setattr("socket.socket.connect", denied)
    monkeypatch.setattr("socket.getaddrinfo", denied)
    monkeypatch.setattr(gateway_vlm, "select_for_pipeline_run", lambda *_: "offline")
