#!/usr/bin/env python3
"""Compare pytest JUnit reports by node ID while retaining failure detail."""
from __future__ import annotations

import argparse
import json
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import Any


def load_junit(path: Path) -> dict[str, dict[str, Any]]:
    root = ET.parse(path).getroot()
    cases: dict[str, dict[str, Any]] = {}
    for case in root.iter("testcase"):
        nodeid = case.attrib.get("name", "")
        classname = case.attrib.get("classname", "")
        if classname and not nodeid.startswith(classname):
            nodeid = f"{classname}::{nodeid}"
        children = list(case)
        state = "passed"
        detail = ""
        for child in children:
            if child.tag == "failure":
                state, detail = "failed", child.attrib.get("message", "") + "\n" + (child.text or "")
            elif child.tag == "error":
                state, detail = "error", child.attrib.get("message", "") + "\n" + (child.text or "")
            elif child.tag == "skipped":
                detail = child.attrib.get("message", "") + "\n" + (child.text or "")
                if "xfail" in detail.lower():
                    state = "xfailed"
                elif "xpass" in detail.lower():
                    state = "xpassed"
                else:
                    state = "skipped"
        if nodeid in cases:
            raise ValueError(f"duplicate pytest identity in {path}: {nodeid}")
        cases[nodeid] = {"status": state, "detail": detail.strip()}
    return cases


def failing(case: dict[str, Any] | None) -> bool:
    return bool(case and case["status"] in {"failed", "error"})


def compare(reports: dict[str, dict[str, dict[str, Any]]]) -> dict[str, Any]:
    required = ("A", "B", "C", "D")
    if any(key not in reports for key in required):
        raise ValueError("four reports A, B, C, and D are required")
    ids = sorted(set().union(*(set(reports[k]) for k in required)))
    rows = {node: {k: reports[k].get(node, {"status": "not-collected", "detail": ""}) for k in required} for node in ids}
    sets = {
        "passing_in_all": [n for n, r in rows.items() if all(r[k]["status"] == "passed" for k in required)],
        "failing_in_pristine_upstream": [n for n, r in rows.items() if failing(r["A"])],
        "newly_failing_on_room_twin_main": [n for n, r in rows.items() if r["A"]["status"] != "not-collected" and r["B"]["status"] != "not-collected" and not failing(r["A"]) and failing(r["B"])],
        "newly_failing_on_pr56_vs_main": [n for n, r in rows.items() if r["B"]["status"] != "not-collected" and r["C"]["status"] != "not-collected" and not failing(r["B"]) and failing(r["C"])],
        "previously_failing_now_passing_on_main": [n for n, r in rows.items() if failing(r["A"]) and r["B"]["status"] == "passed"],
        "previously_failing_now_passing_on_pr56": [n for n, r in rows.items() if failing(r["B"]) and r["C"]["status"] == "passed"],
        "not_collected_on_main": [n for n, r in rows.items() if r["A"]["status"] != "not-collected" and r["B"]["status"] == "not-collected"],
        "not_collected_on_pr56": [n for n, r in rows.items() if r["B"]["status"] != "not-collected" and r["C"]["status"] == "not-collected"],
        "newly_added_to_main": [n for n, r in rows.items() if r["A"]["status"] == "not-collected" and r["B"]["status"] != "not-collected"],
        "newly_added_to_pr56": [n for n, r in rows.items() if r["B"]["status"] == "not-collected" and r["C"]["status"] != "not-collected"],
        "newly_failing_after_corrections": [n for n, r in rows.items() if not failing(r["A"]) and failing(r["D"])],
    }
    counts = {k: dict(Counter(case["status"] for case in report.values())) for k, report in reports.items()}
    return {"counts": counts, "sets": sets, "tests": rows}


def main() -> None:
    parser = argparse.ArgumentParser()
    for name in ("A", "B", "C", "D"):
        parser.add_argument(f"--{name.lower()}", required=True, type=Path, help=f"Environment {name} JUnit XML")
    parser.add_argument("--json", required=True, type=Path, help="write machine-readable comparison")
    parser.add_argument("--summary", type=Path, help="also write a Markdown summary")
    args = parser.parse_args()
    reports = {name: load_junit(getattr(args, name.lower())) for name in ("A", "B", "C", "D")}
    result = compare(reports)
    args.json.parent.mkdir(parents=True, exist_ok=True)
    args.json.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    lines = ["# Pytest identity comparison", "", "| Environment | Passed | Failed | Error | Skipped | XFailed | XPassed | Not collected |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for name in ("A", "B", "C", "D"):
        c = result["counts"].get(name, {})
        lines.append("| " + " | ".join([name, *(str(c.get(s, 0)) for s in ("passed", "failed", "error", "skipped", "xfailed", "xpassed")), str(sum(1 for r in result["tests"].values() if r[name]["status"] == "not-collected"))]) + " |")
    for key, nodeids in result["sets"].items():
        lines += ["", f"## {key.replace('_', ' ').title()}", ""]
        lines.extend(f"- `{nodeid}`" for nodeid in nodeids)
        if not nodeids:
            lines.append("- None")
    summary = "\n".join(lines) + "\n"
    if args.summary:
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        args.summary.write_text(summary, encoding="utf-8")
    print(summary, end="")


if __name__ == "__main__":
    main()
