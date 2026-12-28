import json
import math
import os
import struct
import subprocess
from pathlib import Path

import pytest

from spatial_fidelity.core import Policy, compare, from_shell

from .extract import extract
from .stages import sha


@pytest.mark.skipif(not os.getenv("LR_BLENDER_BIN"), reason="requires LR_BLENDER_BIN")
def test_serialization(tmp_path):
    subprocess.run(
        [
            os.environ["LR_BLENDER_BIN"],
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "--python",
            str(Path(__file__).with_name("fixture.py").resolve()),
            "--",
            str(tmp_path),
        ],
        check=True,
        cwd=tmp_path,
    )
    base = from_shell(json.loads((tmp_path / "shell.json").read_text()))
    previous = base
    for kind in ("blend", "glb"):
        source = tmp_path / ("fixture." + kind)
        before = sha(source)
        result = extract(source, kind, base)
        assert before == sha(source)
        assert not (tmp_path / "executed").exists()
        (tmp_path / (kind + ".json")).write_text(json.dumps(result, indent=2))
        assert not result["extraction"]["unassigned_meshes"]
        for group in ("objects", "walls", "openings"):
            assert set(base[group]) == set(result[group])
        for obj in ("Chair0", "Chair1"):
            row = result["objects"][obj]
            assert len(row["mesh_hierarchy"]) == 2
            assert math.dist(row["origin"], row["position"]) > 0.49
        for reference in (base, previous):
            report = compare(reference, result, Policy.strict())
            assert report["passed"], report["blocking_violations"]
            for row in report["measurements"]:
                assert row.get("total_displacement_m", 0) < 1e-6
                assert row.get("endpoint_displacement_m", 0) < 1e-6
                assert abs(row.get("wall_relative_offset_change_m", 0)) < 1e-6
                assert all(
                    abs(d["absolute_m"]) < 1e-6
                    for d in row.get("dimension_changes", [])
                )
        if kind == "glb":
            delta = max(
                abs(x - y)
                for group in ("objects", "walls", "openings")
                for key, item in result[group].items()
                for side in ("min", "max")
                for x, y in zip(
                    item["measured_world_bounds"][side],
                    previous[group][key]["measured_world_bounds"][side],
                )
            )
            maxima = result["extraction"]["import_maxima"]
            print("max world bounds delta m", delta, "GLB import", maxima)
            assert maxima["import_origin_delta_m"] < 1e-6
            assert maxima["import_bounds_max_delta_m"] < 1e-6
            assert delta < 1e-6
        previous = result

    production = extract(tmp_path / "production.glb", "glb", base)
    check = compare(base, production, Policy.strict())
    assert check["passed"] and check["verification_coverage"] == "complete", (
        check["blocking_violations"],
        check["unresolved_mappings"],
        check["evidence_gaps"],
    )
    for group in ("objects", "walls", "openings"):
        assert set(production[group]) == set(base[group])
    assert production["extraction"]["conventions"]

    raw = (tmp_path / "production.glb").read_bytes()
    size = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20 : 20 + size])
    nodes = {n["name"]: n for n in doc["nodes"]}
    nodes["Chair1"]["name"] = "Chair0"
    parent = nodes["TableParent"]
    parent.pop("translation")
    parent["matrix"] = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0.35, 0.02, -0.1, 1]
    chunk = json.dumps(doc).encode()
    chunk += b" " * (-len(chunk) % 4)
    tail = raw[20 + size :]
    path = tmp_path / "broken.glb"
    path.write_bytes(
        struct.pack(
            "<4sIII4s", b"glTF", 2, 20 + len(chunk) + len(tail), len(chunk), b"JSON"
        )
        + chunk
        + tail
    )
    altered = extract(path, "glb", base)
    assert "Chair0" in altered["extraction"]["ambiguous"]
    assert not {"Chair0", "Chair1"} & altered["objects"].keys()
    assert altered["objects"]["Table1"]["position"] == pytest.approx(
        [0.90, 0.90, 0.395], abs=1e-6
    )
    codes = {
        v["code"]
        for v in compare(base, altered, Policy.strict())["blocking_violations"]
    }
    assert {
        "horizontal_displacement",
        "vertical_displacement",
        "missing_identity",
        "ambiguous_identity",
    } <= codes
