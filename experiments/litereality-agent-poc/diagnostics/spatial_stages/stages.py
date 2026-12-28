"""Read-only stage observations using the production spatial fidelity validator."""

import argparse
import datetime
import hashlib
import json
from pathlib import Path

from spatial_fidelity.cli import _shell_from_recipe
from spatial_fidelity.core import (
    Policy,
    _canonical_hash,
    compare,
    from_room_layout,
    from_shell,
    load_baseline,
)

from .cache import inspect as inspect_cache
from .extract import extract


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=_unique)


def sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def load_stage(path):
    stage = read(path)
    digest = stage.pop("snapshot_sha256", None)
    if stage.get("schema") != "room-twin-spatial-stage/v1" or digest != _canonical_hash(
        stage
    ):
        raise ValueError("invalid or modified stage snapshot")
    stage["snapshot_sha256"] = digest
    return stage


def candidate(path, kind, manifest=None, entity_map=None, layout_step=None):
    if kind == "layout-report":
        objects = read(path).get("geometry", {}).get(layout_step)
        if not isinstance(objects, dict):
            raise ValueError("requested layout-report geometry step unavailable")
        snapshot = from_shell({"objects": objects})
        snapshot["extraction"] = {
            "method": "layout report / " + layout_step,
            "limitations": [
                "Object-only proposal. Architecture and support are unavailable."
            ],
        }
        return snapshot
    if kind == "baseline":
        return load_baseline(path)["geometry"]
    if kind == "compiled":
        envelope = read(path)
        if envelope.get("schema") != "room-twin-compiled-spatial-evidence/v1":
            raise ValueError("expected compiled evidence")
        return envelope["snapshot"]
    if kind == "canonical":
        return read(path)
    if kind == "shell":
        return from_shell(read(path))
    if kind == "recipe":
        return from_shell(_shell_from_recipe(path))
    if kind == "layout":
        return from_room_layout(
            read(path),
            manifest=read(manifest) if manifest else None,
            entity_map=read(entity_map) if entity_map else {},
        )
    raise ValueError("unsupported input format")


def keys(result):
    return {(x.get("entity_id"), x["code"]) for x in result["blocking_violations"]}


def record(args):
    inputs = {
        k: Path(getattr(args, k)).resolve()
        for k in ("input", "reference", "manifest", "entity_map")
        if getattr(args, k)
    }
    sources = {k: {"path": str(v), "sha256": sha(v)} for k, v in inputs.items()}
    reference = load_baseline(args.reference)
    if reference.get("reference_type") != "validated-reconciled-layout":
        raise ValueError("reference must be a validated reconciled State B")
    if args.format in ("blend", "glb"):
        if args.entity_map:
            raise ValueError("binary scenes require exact identities")
        geometry = extract(
            args.input,
            args.format,
            reference["geometry"],
            args.manifest,
            getattr(args, "blender", None),
        )
    else:
        geometry = candidate(
            args.input,
            args.format,
            args.manifest,
            args.entity_map,
            getattr(args, "layout_step", None),
        )
    if any(sha(p) != sources[k]["sha256"] for k, p in inputs.items()):
        raise ValueError("input changed during observation")
    if (
        not isinstance(geometry, dict)
        or "geometry" in geometry
        or "snapshot" in geometry
    ):
        raise ValueError(
            "expected a canonical snapshot, use baseline or compiled for an envelope"
        )
    current = compare(reference, geometry, Policy.strict(), checkpoint=args.stage)
    previous = load_stage(args.previous) if args.previous else None
    if (
        previous
        and previous["reference_fingerprint"] != reference["baseline_fingerprint"]
    ):
        raise ValueError("previous stage uses a different reference")
    prior = previous["against_state_b"] if previous else None
    step = (
        compare(previous["geometry"], geometry, Policy.strict(), checkpoint=args.stage)
        if previous
        else None
    )
    now, before = keys(current), keys(prior) if prior else set()

    def entries(items):
        return [
            {"entity_id": entity, "code": code}
            for entity, code in sorted(items, key=lambda x: (str(x[0]), x[1]))
        ]

    body = {
        "schema": "room-twin-spatial-stage/v1",
        "stage": args.stage,
        "format": args.format,
        "source_baseline_fingerprint": reference.get("provenance", {}).get(
            "source_baseline_fingerprint"
        ),
        "observed_at_utc": datetime.datetime.now(datetime.UTC).isoformat(),
        "candidate_id": args.candidate_id,
        "previous_candidate_id": previous.get("candidate_id") if previous else None,
        "reference_fingerprint": reference["baseline_fingerprint"],
        "sources": sources,
        "previous_snapshot_sha256": previous["snapshot_sha256"] if previous else None,
        "geometry": geometry,
        "reference_geometry": reference["geometry"],
        "against_state_b": current,
        "against_previous": step,
        "blocker_changes": {
            "new": entries(now - before) if prior else None,
            "existing": entries(now & before) if prior else None,
            "resolved": entries(before - now) if prior else None,
        },
        "notice": "Observational only; this record does not authorize acceptance or publication.",
    }
    body["upstream_observation"] = bool(
        args.format == "layout-report"
        or getattr(args, "upstream", False)
        or (
            args.format == "baseline"
            and sources["input"]["sha256"] != sources["reference"]["sha256"]
        )
    )
    if getattr(args, "missing_before", None):
        body["missing_before"] = args.missing_before
    if getattr(args, "layout_dir", None):
        cache = inspect_cache(args.layout_dir, sha)
        prior_cache = previous.get("layout_cache") if previous else None
        if prior_cache:
            cache["changed_files"] = [
                name
                for name, value in cache["files"].items()
                if prior_cache["files"].get(name) != value
            ]
        body["layout_cache"] = cache
    body["snapshot_sha256"] = _canonical_hash(body)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(body, f, indent=2, sort_keys=True, allow_nan=False)
        f.write("\n")
    return body


def report(paths, output, state_a=None):
    stages = [load_stage(path) for path in paths]
    if not stages or len({s["reference_fingerprint"] for s in stages}) != 1:
        raise ValueError("provide stages with one common reference")
    a = load_baseline(state_a) if state_a else None
    locations = {s["snapshot_sha256"]: i for i, s in enumerate(stages)}
    if len(locations) != len(stages):
        raise ValueError("repeated snapshot")
    expected = next(
        (
            s.get("source_baseline_fingerprint")
            for s in stages
            if s.get("source_baseline_fingerprint")
        ),
        None,
    )
    if a and expected and a["baseline_fingerprint"] != expected:
        raise ValueError("State A provenance mismatch")
    previous = None
    for index, s in enumerate(stages):
        if locations.get(s["previous_snapshot_sha256"], -1) >= index:
            raise ValueError("out-of-order stage")
        linked = (
            previous and s["previous_snapshot_sha256"] == previous["snapshot_sha256"]
        )
        s["linked"] = bool(linked)
        if a:
            s["against_state_a"] = compare(
                a, s["geometry"], Policy.strict(), checkpoint=s["stage"]
            )
        previous = s
    payload = {"stages": stages, "a": a and a["geometry"]}
    data = json.dumps(payload, ensure_ascii=True, allow_nan=False).replace(
        "<", chr(92) + "u003c"
    )
    page = (
        Path(__file__)
        .with_name("report.html")
        .read_text(encoding="utf8")
        .replace("/*DATA*/", data)
    )
    with Path(output).open("x", encoding="utf8", newline="\n") as out:
        out.write(page)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("record")
    for name in ("reference", "input", "stage", "output"):
        r.add_argument("--" + name, required=True)
    r.add_argument(
        "--format",
        required=True,
        choices=[
            "baseline",
            "compiled",
            "layout-report",
            "canonical",
            "shell",
            "recipe",
            "layout",
            "blend",
            "glb",
        ],
    )
    for name in (
        "previous",
        "candidate-id",
        "blender",
        "layout-dir",
        "missing-before",
        "manifest",
        "entity-map",
    ):
        r.add_argument("--" + name)
    r.add_argument(
        "--layout-step",
        choices=[
            "original_extracted",
            "invocation_input",
            "raw_proposed",
            "accepted_repaired",
            "final",
        ],
    )
    r.add_argument(
        "--upstream",
        action="store_true",
        help="Exclude a pre-State-B observation from downstream onset tracking",
    )
    h = sub.add_parser("report")
    h.add_argument("--stage", action="append", required=True)
    h.add_argument("--output", required=True)
    h.add_argument("--state-a")
    args = p.parse_args()
    if args.command == "record":
        if bool(args.layout_step) != (args.format == "layout-report"):
            r.error("--layout-step is required only with --format layout-report")
        body = record(args)
        print(
            json.dumps(
                {
                    "snapshot_sha256": body["snapshot_sha256"],
                    "blockers": len(body["against_state_b"]["blocking_violations"]),
                    "coverage": body["against_state_b"]["verification_coverage"],
                    "validator_passed": body["against_state_b"]["passed"],
                    "cache_observations": body.get("layout_cache", {}).get(
                        "issues", []
                    ),
                }
            )
        )
    else:
        report(args.stage, args.output, args.state_a)


if __name__ == "__main__":
    main()
