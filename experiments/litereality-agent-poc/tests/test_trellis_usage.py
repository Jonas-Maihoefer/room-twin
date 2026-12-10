import pytest

from trellis_usage import aggregate, aggregate_files, estimated_spend_usd, load_records, sidecars_to_records


def test_usage_aggregation_separates_actual_estimate_unknown_and_cache():
    rows = [
        {"record_id": "uni-job-1", "actual_backend": "university", "scan_id": "scan-a", "status": "done", "actual_cost_usd": None},
        {"record_id": "modal-call-1", "actual_backend": "modal", "status": "done", "actual_cost_usd": None,
         "scan_id": "scan-a", "estimated_gpu_cost_usd": 0.00562, "pricing_basis": "client_elapsed_gpu_equivalent_estimate"},
        {"record_id": "modal-call-1", "actual_backend": "modal", "status": "done", "actual_cost_usd": None,
         "scan_id": "scan-a", "estimated_gpu_cost_usd": 0.00562, "pricing_basis": "client_elapsed_gpu_equivalent_estimate"},
        {"record_id": "cache-1", "actual_backend": "modal", "cache_reused": True, "status": "done",
         "actual_cost_usd": None, "estimated_gpu_cost_usd": 0.0},
        {"record_id": "modal-call-failed", "actual_backend": "modal", "status": "ambiguous", "actual_cost_usd": None},
    ]
    report = aggregate(rows)
    assert report["records"] == 4
    assert report["unique_generation_attempts"] == 3
    assert report["cache_reuses"] == 1
    assert report["known_actual_usd"] == 0
    assert report["estimated_gpu_usd"] == 0.00562
    assert report["unknown_charge_attempts"] == 3
    assert report["cost_status"] == "incomplete_unknown_charges"
    assert report["providers"]["university"]["known_actual_usd"] == 0
    assert report["scans"]["scan-a"]["providers"]["modal"]["estimated_gpu_usd"] == 0.00562
    assert estimated_spend_usd(rows) == 0.00562


def test_usage_aggregation_requires_stable_identity():
    with pytest.raises(ValueError, match="stable"):
        aggregate([{"actual_backend": "university", "status": "done"}])


def test_usage_and_sidecar_records_deduplicate_by_provider_lifecycle_identity(tmp_path):
    sidecar = tmp_path / "Chair0.trellis.json"
    sidecar.write_text('{"provider":"trellis-remote","job_id":"j-1","attempt_id":"a-1",'
                       '"asset_id":"Chair0","status":"done","cost":{"actual_usd":null}}')
    sidecar_row = sidecars_to_records([sidecar])[0]
    usage_row = {**sidecar_row, "record_id": "j-1", "provider_job_id": "j-1", "actual_backend": "university"}
    assert aggregate([usage_row, sidecar_row])["unique_generation_attempts"] == 1


def test_missing_or_truncated_usage_log_is_not_reported_as_complete(tmp_path):
    missing = tmp_path / "missing.jsonl"
    with pytest.raises(OSError, match="missing or unreadable"):
        aggregate_files([missing])
    broken = tmp_path / "broken.jsonl"
    broken.write_text('{"record_id":"ok"}\n{"record_id":')
    with pytest.raises(ValueError, match="Incomplete"):
        load_records([broken])


def test_readiness_and_fallback_events_are_not_generation_costs():
    report = aggregate([
        {"record_id": "probe", "event_type": "readiness_check", "status": "unavailable", "charge_risk": "none"},
        {"record_id": "decision", "event_type": "fallback_decision", "status": "modal_selected", "charge_risk": "none"},
        {"record_id": "rejected", "actual_backend": "university", "status": "rejected",
         "charge_risk": "none", "actual_cost_usd": None},
    ])
    assert report["readiness_checks"] == 1
    assert report["fallback_decisions"] == 1
    assert report["unknown_charge_attempts"] == 0
    assert report["rejected_unsubmitted_attempts"] == 1
