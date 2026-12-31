"""Observe the installed layout checkpoint without loading pickle data."""

import hashlib
import json
from pathlib import Path

from spatial_fidelity.core import _canonical_hash

BOUND = {
    "layout_baseline.json": "baseline_sha256",
    "objects.extracted.pkl": "extraction_sha256",
    "objects.pre_layout.pkl": "pre_layout_sha256",
    "objects.pkl": "accepted_objects_sha256",
    "layout_shell.json": "accepted_shell_sha256",
}
SHELL = ("walls.pkl", "wall_holes.pkl", "floor.pkl")


def inspect(directory, sha):
    root = Path(directory)
    issues = []
    files = {}
    for name in (
        *BOUND,
        *SHELL,
        "layout_report.json",
        "merge_review.json",
        "layout_validation.json",
    ):
        path = root / name
        files[name] = sha(path) if path.is_file() else None
        if not files[name]:
            issues.append("Unavailable: " + name)

    def read(name):
        try:
            data = json.loads((root / name).read_text(encoding="utf8"))
            if isinstance(data, dict):
                return data
        except (ValueError, OSError):
            pass
        issues.append("Cannot inspect " + name)
        return {}

    checkpoint = read("layout_report.json").get("layout_checkpoint")
    if not isinstance(checkpoint, dict):
        issues.append("Missing layout checkpoint")
        checkpoint = {}
    for name, key in BOUND.items():
        if files[name] and checkpoint.get(key) != files[name]:
            issues.append("Digest mismatch: " + name)
    policy = checkpoint.get("policy")
    if policy == "room-twin-layout-v3":
        architecture = checkpoint.get("architecture")
        if not isinstance(architecture, dict):
            issues.append("v3 does not bind walls.pkl, wall_holes.pkl or floor.pkl")
        elif architecture.get("sha256") != [files[name] for name in SHELL]:
            issues.append("Architecture digest mismatch")
        path = root / "objects.extracted.pkl"
        if path.is_file():
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256")
            digest.update(b"\nroom-twin-layout-floor-top-v1")
            if digest.hexdigest() != read("layout_baseline.json").get(
                "source_key"
            ) or digest.hexdigest() != checkpoint.get("baseline_source_key"):
                issues.append("Extraction and layout baseline source keys disagree")
    else:
        issues.append("Unknown checkpoint policy")
    merge = read("merge_review.json")
    inputs = {
        "files": {k: files[k] for k in (*BOUND, *SHELL)},
        "policy": policy,
        "correction_policy": checkpoint.get("correction_policy"),
        "merge_policy": merge.get("policy_version"),
        "merge_settings": merge.get("settings"),
    }
    return {
        "directory": str(root.resolve()),
        "files": files,
        "issues": issues,
        "observed_inputs_sha256": _canonical_hash(inputs),
        "policy": policy,
    }
