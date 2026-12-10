"""Deduplicated TRELLIS usage aggregation for issue #30 cost reports."""
from __future__ import annotations

import json
import argparse
from pathlib import Path
from typing import Any, Iterable


def load_records(paths: Iterable[str | Path]) -> list[dict[str, Any]]:
    rows = []
    for path in paths:
        source = Path(path)
        try:
            contents = source.read_text(encoding="utf-8")
        except OSError as exc:
            raise OSError(f"TRELLIS usage log is missing or unreadable: {source}") from exc
        for line_number, line in enumerate(contents.splitlines(), start=1):
            if line.strip():
                try:
                    value = json.loads(line)
                except ValueError as exc:
                    raise ValueError(f"Incomplete TRELLIS usage record in {source}:{line_number}") from exc
                if not isinstance(value, dict):
                    raise ValueError(f"Invalid TRELLIS usage record in {source}")
                rows.append(value)
    return rows


def aggregate(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Produce scan-ready totals without turning unknown charges into zero."""
    unique: dict[str, dict[str, Any]] = {}
    for row in records:
        if not isinstance(row, dict):
            raise TypeError("TRELLIS usage records must be dictionaries")
        stable_id = row.get("record_id") or row.get("provider_job_id") or row.get("function_call_id") or row.get("attempt_id")
        if not stable_id:
            raise ValueError("Every TRELLIS usage record needs a stable record, job, call, or attempt ID")
        unique[str(stable_id)] = row
    rows = list(unique.values())
    generated = [r for r in rows if not r.get("cache_reused")
                 and r.get("event_type") not in {"readiness_check", "fallback_decision"}]
    chargeable = [r for r in generated if r.get("charge_risk") != "none"]
    known_actual = [r["actual_cost_usd"] for r in chargeable if isinstance(r.get("actual_cost_usd"), (int, float))]
    estimates = [r["estimated_gpu_cost_usd"] for r in chargeable if isinstance(r.get("estimated_gpu_cost_usd"), (int, float))]
    unknown = sum(1 for r in chargeable if r.get("actual_cost_usd") is None)
    providers = {}
    for provider in ("university", "modal"):
        group = [r for r in generated if r.get("actual_backend") == provider or r.get("provider") in {provider, f"trellis-{provider}"}]
        providers[provider] = {
            "attempts": len(group),
            "successes": sum(r.get("status") == "done" for r in group),
            "failures": sum(r.get("status") in {"failed", "ambiguous"} for r in group),
            "known_actual_usd": round(sum(r["actual_cost_usd"] for r in group if isinstance(r.get("actual_cost_usd"), (int, float))), 8),
            "estimated_gpu_usd": round(sum(r["estimated_gpu_cost_usd"] for r in group if isinstance(r.get("estimated_gpu_cost_usd"), (int, float))), 8),
            "unknown_charge_attempts": sum(r.get("actual_cost_usd") is None and r.get("charge_risk") != "none" for r in group),
        }
    scans = {}
    for scan_id in sorted({str(r.get("scan_id") or "unknown") for r in rows}):
        scoped = [r for r in rows if str(r.get("scan_id") or "unknown") == scan_id]
        generated_scoped = [r for r in scoped if not r.get("cache_reused")]
        scans[scan_id] = {
            "generation_attempts": len(generated_scoped),
            "cache_reuses": sum(bool(r.get("cache_reused")) for r in scoped),
            "known_actual_usd": round(sum(r["actual_cost_usd"] for r in generated_scoped
                                           if isinstance(r.get("actual_cost_usd"), (int, float))), 8),
            "estimated_gpu_usd": round(sum(r["estimated_gpu_cost_usd"] for r in generated_scoped
                                            if isinstance(r.get("estimated_gpu_cost_usd"), (int, float))), 8),
            "unknown_charge_attempts": sum(r.get("actual_cost_usd") is None and r.get("charge_risk") != "none" for r in generated_scoped),
            "providers": {
                provider: {
                    "generation_attempts": sum(1 for r in generated_scoped if r.get("actual_backend") == provider),
                    "known_actual_usd": round(sum(r["actual_cost_usd"] for r in generated_scoped
                        if r.get("actual_backend") == provider and isinstance(r.get("actual_cost_usd"), (int, float))), 8),
                    "estimated_gpu_usd": round(sum(r["estimated_gpu_cost_usd"] for r in generated_scoped
                        if r.get("actual_backend") == provider and isinstance(r.get("estimated_gpu_cost_usd"), (int, float))), 8),
                    "unknown_charge_attempts": sum(1 for r in generated_scoped
                        if r.get("actual_backend") == provider and r.get("actual_cost_usd") is None and r.get("charge_risk") != "none"),
                } for provider in ("university", "modal")
            },
        }
    return {
        "schema_version": 1,
        "records": len(rows),
        "unique_generation_attempts": len(generated),
        "cache_reuses": sum(bool(r.get("cache_reused")) for r in rows),
        "known_actual_usd": round(sum(known_actual), 8),
        "estimated_gpu_usd": round(sum(estimates), 8),
        "unknown_charge_attempts": unknown,
        "cost_status": "incomplete_unknown_charges" if unknown else "complete_for_recorded_actuals",
        "readiness_checks": sum(r.get("event_type") == "readiness_check" for r in rows),
        "fallback_decisions": sum(r.get("event_type") == "fallback_decision" for r in rows),
        "rejected_unsubmitted_attempts": sum(r.get("charge_risk") == "none" for r in generated),
        "providers": providers,
        "scans": scans,
        "usage_records": rows,
    }


def aggregate_files(paths: Iterable[str | Path]) -> dict[str, Any]:
    return aggregate(load_records(paths))


def sidecars_to_records(paths: Iterable[str | Path]) -> list[dict[str, Any]]:
    """Convert durable per-asset metadata into the same aggregation interface."""
    rows = []
    for path in paths:
        value = json.loads(Path(path).read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError(f"Invalid TRELLIS sidecar: {path}")
        provider = value.get("provider")
        cost = value.get("cost") if isinstance(value.get("cost"), dict) else {}
        rows.append({
            "record_id": value.get("job_id") or value.get("function_call_id") or value.get("attempt_id"),
            "attempt_id": value.get("attempt_id"), "provider_job_id": value.get("job_id"),
            "function_call_id": value.get("function_call_id"), "asset_id": value.get("asset_id"),
            "run_id": value.get("run_id"), "scan_id": value.get("scan_id"),
            "stage_id": value.get("stage_id", "reconstruct"),
            "configured_backend": value.get("configured_backend", "university"),
            "actual_backend": "modal" if provider == "modal" else "university",
            "provider": provider, "mode": value.get("mode"), "status": value.get("status"),
            "started_at": value.get("started_at"), "completed_at": value.get("completed_at"),
            "client_elapsed_s": value.get("client_elapsed_s", value.get("elapsed_s")),
            "remote_execution_s": value.get("remote_execution_s", value.get("timings")),
            "retry_counts": value.get("retry_counts"), "resumed": value.get("resumed", False),
            "cache_reused": False, "actual_cost_usd": cost.get("actual_usd", value.get("cost_usd")),
            "estimated_gpu_cost_usd": cost.get("estimated_gpu_usd"),
            "pricing_basis": cost.get("pricing_basis", "unknown"),
        })
    return rows


def estimated_spend_usd(records: Iterable[dict[str, Any]]) -> float:
    """Spend-guard hook; deliberately totals estimates separately from actual charges."""
    rows = list(records)
    aggregate(rows)  # validate identities using the same acceptance rules as the full report
    unique = {str(r.get("record_id") or r.get("provider_job_id") or r.get("function_call_id") or r.get("attempt_id")): r
              for r in rows}
    return round(sum((r.get("actual_cost_usd") or 0) if r.get("actual_cost_usd") is not None
                     else (r.get("estimated_gpu_cost_usd") or 0)
                     for r in unique.values() if not r.get("cache_reused") and r.get("charge_risk") != "none"), 8)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("usage_log", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    report = aggregate_files([args.usage_log])
    rendered = json.dumps(report, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(rendered + "\n", encoding="utf-8")
    else:
        print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
