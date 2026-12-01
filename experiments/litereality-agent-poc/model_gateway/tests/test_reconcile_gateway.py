"""Offline tests for reconcile_gateway.reconcile (issue #29)."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reconcile_gateway import reconcile  # noqa: E402


def rec(rid, gen, status="ok", cost=0.0, tin=100, tout=10, endpoint="gateway:/v1/chat/completions"):
    return {"request_id": rid, "role": "classify", "provider_request_id": gen, "status": status, "cost_usd": cost,
            "input_tokens": tin, "output_tokens": tout, "endpoint": endpoint}


def row(gen, spend=0.0, status="success", tin=100, tout=10, model="openrouter/nvidia/nemotron-3.5-super-vl:free"):
    return {"request_id": gen, "spend": spend, "status": status, "prompt_tokens": tin, "completion_tokens": tout,
            "model": model, "model_group": "classify"}


def test_matching_records_agree_and_resolve_model():
    r = reconcile([rec("r1", "gen-1"), rec("r2", "gen-2", cost=0.0012)], [row("gen-1"), row("gen-2", spend=0.0012)])
    assert r["matched"] == 2 and r["unmatched_records"] == 0 and r["all_matched_agree"] is True
    assert r["items"][0]["resolved_model"] == "openrouter/nvidia/nemotron-3.5-super-vl:free"
    assert r["gateway_spend_usd"] == r["record_cost_known_usd"] == 0.0012


def test_mismatches_are_reported():
    r = reconcile([rec("r1", "gen-1", cost=0.01, tout=11)], [row("gen-1", spend=0.02)])
    checks = r["items"][0]["checks"]
    assert checks["cost"] is False and checks["output_tokens"] is False and r["all_matched_agree"] is False


def test_unknown_record_cost_is_not_compared_as_zero():
    r = reconcile([rec("r1", "gen-1", cost=None)], [row("gen-1", spend=0.5)])
    item = r["items"][0]
    assert item["checks"]["cost"] is None and item["agree"] is True  # a gap, not a match at 0
    assert r["record_cost_known_usd"] == 0.0 and r["gateway_spend_usd"] == 0.5


def test_missing_rows_and_extra_rows_are_listed():
    r = reconcile([rec("r1", "gen-1"), rec("r2", None)], [row("gen-1"), row("gen-9")])
    assert r["matched"] == 1 and r["unmatched_records"] == 1
    assert [x["request_id"] for x in r["gateway_rows_not_in_records"]] == ["gen-9"]


def test_non_gateway_records_are_ignored():
    r = reconcile([rec("r1", "gen-1", endpoint="openrouter:/api/v1/images")], [row("gen-1")])
    assert r["records"] == 0
