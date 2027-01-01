"""Read existing compiled snapshots only. Run from the experiment directory."""

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
import sys

from spatial_fidelity.core import compare, Policy

STATE_B = "58b3aea22386a8872f8764e2da0c420030b65d37d83bf86db583c4d33f99cac2"


def inspect(scene, backups):
    reference = json.loads((scene / ".litereality/reconciled_layout.json").read_bytes())
    fingerprint = reference.pop("baseline_fingerprint")
    canonical = json.dumps(
        reference, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()
    if fingerprint != STATE_B or sha256(canonical).hexdigest() != STATE_B:
        raise ValueError("Unexpected State B")
    reference["baseline_fingerprint"] = fingerprint
    print("B", fingerprint)
    previews = [scene / "scene_init/scene_stage/room_init/room_preview"]
    previews.extend(
        sorted(backups.glob("*/output/office_room/realism_authoring/room_preview"))
    )
    previews.append(scene / "realism_authoring/room_preview")
    for folder in previews:
        path = folder / "spatial_evidence.json"
        label = (
            folder.parents[3].name if folder in previews[1:-1] else folder.parent.name
        )
        if not path.is_file():
            print(label, "missing")
            continue
        data = json.loads(path.read_bytes())
        expected = {
            "Room.blend": data["artifact"]["sha256"],
            "room_layout.json": data["layout_sha256"],
            "manifest.json": data["manifest_sha256"],
        }
        if data["artifact"]["path"] != "Room.blend":
            raise ValueError("Unexpected compiled artifact")
        stale = [
            name
            for name, digest in expected.items()
            if not (folder / name).is_file()
            or "sha256:" + sha256((folder / name).read_bytes()).hexdigest() != digest
        ]
        if stale:
            print(label, "unbound", stale)
            continue
        result = compare(reference, data["snapshot"], Policy.strict())
        issues = result["blocking_violations"]
        print(
            label,
            expected["Room.blend"],
            result["passed"],
            len(issues),
            Counter(i["code"] for i in issues),
        )


if __name__ == "__main__":
    inspect(*map(Path, sys.argv[1:]))
