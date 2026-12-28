"""Generate a deterministic, synthetic observation chain in a new directory."""

import json
import sys
from argparse import Namespace
from copy import deepcopy
from pathlib import Path

from spatial_fidelity.core import _canonical_hash, from_shell, save_baseline

from .stages import record, report

LONG = "Chair_West_" + "upholstered_with_adjustable_armrests_" * 3 + "04"


def generate(out):
    out.mkdir(parents=True, exist_ok=False)
    shell = {
        "floor_z": 0,
        "ceiling_z": 2.5,
        "floor": {"verts": [[0, 0, 0], [5, 0, 0], [5, 3, 0], [0, 3, 0]]},
        "walls": {
            "Wall0": {
                "start": [0, 0, 1.25],
                "end": [5, 0, 1.25],
                "height": 2.5,
                "thickness": 0.1,
            }
        },
        "openings": {},
        "objects": {},
    }
    for key, x, y in [
        ("Table1", 1, 1),
        ("Chair1", 2, 1),
        ("Chair2", 1, 2),
        ("Lamp", 4, 2),
        (LONG, 3, 1),
    ]:
        shell["objects"][key] = {
            "category": "chair"
            if key.startswith("Chair")
            else ("lamp" if key == "Lamp" else "table"),
            "center": [x, y, 0.5],
            "size": [0.5, 0.5, 1],
            "yaw": 0,
        }
    g = from_shell(shell)
    a = deepcopy(g)
    a["objects"]["Table1"]["position"][0] -= 0.03
    save_baseline(out / "a.json", a)
    reference = {
        "schema": "room-twin-spatial-baseline/v1",
        "reference_type": "validated-reconciled-layout",
        "geometry": g,
    }
    reference["baseline_fingerprint"] = _canonical_hash(reference)
    ref = out / "b.json"
    ref.write_text(json.dumps(reference), encoding="utf8")
    paths = []
    for i, name in enumerate(
        [
            "State A",
            "Accepted B",
            "Seed",
            "Refinement",
            "Materials",
            "QC",
            "Publication input",
            "Published GLB",
        ]
    ):
        if i == 3:
            g["objects"]["Chair1"]["position"][2] += 0.02
        if i == 4:
            g["objects"]["Table1"]["position"][0] += 0.15
            g["objects"]["Table1"]["dimensions"][0] *= 1.1
        if i == 7:
            del g["objects"]["Lamp"]
        source = out / f"{i}-input.json"
        source.write_text(json.dumps(a if i == 0 else g), encoding="utf8")
        path = out / f"{i}.json"
        s = record(
            Namespace(
                reference=ref,
                input=source,
                format="canonical",
                stage=name,
                upstream=i == 0,
                output=path,
                previous=paths[-1] if paths else None,
                candidate_id=f"synthetic-{i}",
                manifest=None,
                entity_map=None,
            )
        )
        # Normalize only fabricated fixture metadata before linking the next observation.
        s.pop("snapshot_sha256")
        s["observed_at_utc"] = f"2000-01-01T00:0{i}:00+00:00"
        for item in s["sources"].values():
            item["path"] = Path(item["path"]).name
        s["snapshot_sha256"] = _canonical_hash(s)
        path.write_text(json.dumps(s, sort_keys=True), encoding="utf8")
        paths.append(path)
    report(paths, out / "report.html", out / "a.json")
    return out / "report.html"


if __name__ == "__main__":
    print(generate(Path(sys.argv[1])))
