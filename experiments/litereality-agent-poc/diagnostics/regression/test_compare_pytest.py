from pathlib import Path

import pytest

from compare_pytest import compare, load_junit


def test_junit_reader_preserves_failure_stack_and_categories(tmp_path: Path):
    report = tmp_path / "suite.xml"
    report.write_text(
        '<testsuite><testcase classname="pkg.test_x" name="test_a"><failure message="assertion">stack</failure></testcase>'
        '<testcase classname="pkg.test_x" name="test_b"><skipped message="xfail: known"/></testcase>'
        '<testcase classname="pkg.test_x" name="test_c"/></testsuite>',
        encoding="utf-8",
    )
    cases = load_junit(report)
    assert cases["pkg.test_x::test_a"]["status"] == "failed"
    assert "stack" in cases["pkg.test_x::test_a"]["detail"]
    assert cases["pkg.test_x::test_b"]["status"] == "xfailed"
    assert cases["pkg.test_x::test_c"]["status"] == "passed"


def test_comparison_distinguishes_main_pr_and_correction_regressions():
    def cases(*statuses: tuple[str, str]):
        return {node: {"status": status, "detail": ""} for node, status in statuses}

    reports = {
        "A": cases(("base_fail", "failed"), ("main_new", "passed"), ("pr_new", "passed"), ("same", "passed")),
        "B": cases(("base_fail", "failed"), ("main_new", "failed"), ("pr_new", "passed"), ("same", "passed"), ("main_added", "passed")),
        "C": cases(("base_fail", "failed"), ("main_new", "failed"), ("pr_new", "failed"), ("same", "passed"), ("main_added", "passed")),
        "D": cases(("base_fail", "failed"), ("main_new", "passed"), ("pr_new", "passed"), ("same", "passed"), ("main_added", "passed")),
    }
    result = compare(reports)
    assert result["sets"]["failing_in_pristine_upstream"] == ["base_fail"]
    assert result["sets"]["newly_failing_on_room_twin_main"] == ["main_new"]
    assert result["sets"]["newly_failing_on_pr56_vs_main"] == ["pr_new"]
    assert result["sets"]["previously_failing_now_passing_on_main"] == []
    assert result["sets"]["newly_failing_after_corrections"] == []
    assert result["sets"]["newly_added_to_main"] == ["main_added"]


def test_reader_rejects_duplicate_node_ids(tmp_path: Path):
    report = tmp_path / "duplicates.xml"
    report.write_text('<testsuite><testcase name="x"/><testcase name="x"/></testsuite>', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate pytest identity"):
        load_junit(report)
