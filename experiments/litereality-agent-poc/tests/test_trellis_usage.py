import pytest

from trellis_usage import aggregate, estimated_spend_usd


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
