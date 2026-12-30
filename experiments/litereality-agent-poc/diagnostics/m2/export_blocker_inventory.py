#!/usr/bin/env python3
"""Expand a production spatial-validation result into a stable M2 inventory.

This utility does not edit or accept a scene. The input must be a validation
result produced by the production ``spatial_fidelity.core.compare`` path.
It joins every blocking violation to that validator's per-entity measurements
and emits JSON suitable for review and follow-up boundary comparisons.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def measurement_for(entity_id: str | None, measurements: list[dict[str, Any]]) -> dict[str, Any] | None:
    for measurement in measurements:
        if measurement.get("entity_id") == entity_id:
            return measurement
    return None


def classify(code: str, entity_id: str) -> tuple[str, str, str]:
    if code == "compiled_transform_shear":
        return ("representation_or_hierarchy", "evaluated world transform", "Candidate scene only; this rule does not compare a State B scalar")
    if code == "invalid_floor_polygon":
        return ("missing_semantic_evidence", "floor polygon XY", "No valid candidate polygon was serialized")
    if code in {"wall_endpoint_displacement", "wall_thickness_change"}:
        return ("geometry_or_correspondence", "world XY, metres", "Wall endpoints or inferred thickness differ from State B")
    if code in {"opening_sill_change", "opening_wall_offset_changed"}:
        return ("geometry_or_correspondence", "world elevation / wall-relative metres", "Opening sill or projection onto its matched wall differs")
    if code in {"floor_elevation_change", "floor_surface_change", "ceiling_elevation_change"}:
        return ("geometry_or_evidence_representation", "world Z / XY square metres", "Architectural surface/elevation comparison differs")
    if code in {"horizontal_displacement", "vertical_displacement", "dimension_change", "rotation_change"}:
        return ("object_geometry_or_correspondence", "world displacement; local-axis dimensions; degrees", "Matched semantic object measurement differs")
    return ("unclassified", "validator-defined", "Needs rule-specific inspection")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("validation_json", type=Path, help="full JSON emitted by production validator comparison")
    parser.add_argument("--state", default="state_b_strict_validation")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    payload = load(args.validation_json)
    result = payload[args.state]
    measurements = result.get("measurements", [])
    blockers: list[dict[str, Any]] = []
    for index, violation in enumerate(result.get("blocking_violations", []), start=1):
        entity_id = violation.get("entity_id")
        measurement = measurement_for(entity_id, measurements)
        cause_class, coordinate, interpretation = classify(violation.get("code", ""), entity_id or "")
        blockers.append({
            "index": index,
            "entity_id": entity_id,
            "rule": violation.get("code"),
            "validator_detail": violation.get("detail"),
            "measurement": measurement,
            "reference_value": "not emitted by production validator; see measurement delta and preserved State B evidence",
            "observed_value": "not emitted by production validator; see measurement delta and preserved candidate evidence",
            "absolute_discrepancy": measurement,
            "relative_discrepancy": next((d.get("relative") for d in (measurement or {}).get("dimension_changes", []) if abs(float(d.get("relative", 0))) > 0.005), None),
            "applicable_tolerance": result.get("policy", {}).get("thresholds"),
            "coordinate_system": coordinate,
            "earliest_candidate": "post-QC checkpoint confirmed; finer boundary not independently rerun in this artifact",
            "probable_class": cause_class,
            "classification_evidence": interpretation,
            "confidence": "medium for rule semantics; low for causal stage without same-validator boundary snapshots",
        })
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps({
        "schema": "room-twin.m2.blocker-inventory.v1",
        "candidate_blend_sha256": payload.get("candidate_blend_sha256"),
        "state_b_fingerprint": result.get("baseline_fingerprint"),
        "passed": result.get("passed"),
        "verification_coverage": result.get("verification_coverage"),
        "count": len(blockers),
        "blockers": blockers,
    }, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    print(f"wrote {len(blockers)} blockers to {args.output}")


if __name__ == "__main__":
    main()
