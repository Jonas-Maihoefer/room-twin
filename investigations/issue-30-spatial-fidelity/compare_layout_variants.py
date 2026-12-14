"""Controlled deterministic solver replay for one semantic shell per scan."""

from __future__ import annotations

import copy
import importlib.util
import json
import math
import sys
import types
from pathlib import Path


HERE = Path(__file__).resolve().parent
DIAGNOSTICS = HERE / "diagnostics"
SCANS = {
    "kitchen": DIAGNOSTICS / "kitchen-room-twin-final.json",
    "tea_room": DIAGNOSTICS / "tea-room-twin-final.json",
}
PINNED = Path(__file__).resolve().parents[2] / ".issue30-upstream-original" / "src" / "litereality_agent" / "pipeline" / "scene_init" / "layout"


def load_layout(root: Path, label: str):
    prefix = f"_issue30_{label}"
    package_names = [prefix, f"{prefix}.pipeline", f"{prefix}.pipeline.scene_init",
                     f"{prefix}.pipeline.scene_init.layout"]
    paths = [root.parents[3], root.parents[2], root.parents[1], root]
    for name, path in zip(package_names, paths):
        module = types.ModuleType(name)
        module.__path__ = [str(path)]
        sys.modules[name] = module
    package = package_names[-1]

    def load(name):
        fullname = f"{package}.{name}"
        spec = importlib.util.spec_from_file_location(fullname, root / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[fullname] = module
        spec.loader.exec_module(module)
        return module

    shell, graph = load("shell"), load("graph")
    adjust, repair = load("adjust"), load("repair")
    agent = types.ModuleType(f"{package}.agent")
    agent.apply_proposals = lambda current, _proposals: (current, [])
    agent.propose = lambda *_args, **_kwargs: None
    sys.modules[agent.__name__] = agent
    converge = load("converge")
    return shell, graph, adjust, repair, converge


def clamp_candidate(candidate, baseline, max_horizontal=0.59):
    originals = dict(baseline["objects"])
    for obj in baseline["objects"].values():
        originals.update(obj.get("merged_members", {}))
    for name, obj in candidate["objects"].items():
        old = originals.get(name)
        if old is None:
            continue
        dx = obj["center"][0] - old["center"][0]
        dy = obj["center"][1] - old["center"][1]
        distance = math.hypot(dx, dy)
        if distance > max_horizontal:
            ratio = max_horizontal / distance
            obj["center"][0] = round(old["center"][0] + dx * ratio, 4)
            obj["center"][1] = round(old["center"][1] + dy * ratio, 4)
    return candidate


def object_snapshot(shell):
    return {name: {key: obj[key] for key in ("center", "size", "yaw", "category") if key in obj}
            for name, obj in sorted(shell["objects"].items())}


def run_variant(path, label, source_shell, with_clamp):
    _, _, adjust, repair, converge = load_layout(path, label)
    baseline = copy.deepcopy(source_shell)
    shell = copy.deepcopy(source_shell)
    original_repair = repair.repair
    raw_deterministic = None

    def replay_repair(candidate):
        nonlocal raw_deterministic
        proposed, moves, log = original_repair(candidate)
        raw_deterministic = copy.deepcopy(proposed)
        if with_clamp:
            proposed = clamp_candidate(proposed, baseline)
        return proposed, moves, log

    repair.repair = replay_repair

    errors_before = [str(v) for v in adjust.check(shell) if v.severity == "error"]
    repaired, moves, decisions, progress = converge.solve(shell, baseline, use_agent=False)
    errors_after = [str(v) for v in adjust.check(repaired) if v.severity == "error"]
    return {
        "solver": "pinned upstream deterministic repair; model-assisted proposals disabled",
        "clamp_enabled": with_clamp,
        "violations_before": errors_before,
        "violations_after": errors_after,
        "repair_moves": [str(move) for move in moves],
        "repair_decisions": decisions,
        "fidelity_errors_after": progress["fidelity_errors"],
        "stop_reason": progress["stop_reason"],
        "original_objects": object_snapshot(source_shell),
        "raw_deterministic_objects": object_snapshot(raw_deterministic or repaired),
        "accepted_objects": object_snapshot(repaired),
        "final_objects": object_snapshot(repaired),
    }


def main():
    result = {
        "upstream_pin": "28ffe1fd4a1b03c93f1877a33a8bc9b806f72fe1",
        "coordinate_convention": "ARKit (x,y,z) to Blender (x,-z,y); shell plan is XY and Z is up; metres",
        "notes": [
            "Both solver variants receive the same Room Twin mesh-bounds shell as input.",
            "The only per-variant change is whether the PR #47 clamp is applied immediately after deterministic repair.",
            "Floor-surface correction is held constant and independent of this solver comparison.",
        ],
        "scans": {},
    }
    for name, scan_path in SCANS.items():
        source_shell = json.loads(scan_path.read_text(encoding="utf-8"))
        # Load in isolated module namespaces so both copies can be compared in one process.
        result["scans"][name] = {
            "upstream": run_variant(path=PINNED, label=f"{name}_upstream", source_shell=source_shell,
                                    with_clamp=False),
            "room_twin_before_fix": run_variant(path=PINNED, label=f"{name}_room_twin",
                                                 source_shell=source_shell, with_clamp=True),
        }
    output = DIAGNOSTICS / "layout_comparison.json"
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
