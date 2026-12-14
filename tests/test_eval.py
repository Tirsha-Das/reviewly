import asyncio
import json

import run_eval
from run_eval import Bug, fake_pr_files, load_cases, matches, metrics, score

from reviewly.diff import parse_pr_files
from reviewly.findings import Finding

BUG = Bug(file="app.py", line_start=10, line_end=12, category="sql-injection")


def finding(line: int, file: str = "app.py", confidence: float = 0.9) -> Finding:
    return Finding(
        agent="security",
        file=file,
        line_start=line,
        line_end=line,
        severity="high",
        category="x",
        title="t",
        explanation="e",
        confidence=confidence,
    )


def make_case(root, name: str, before: str, after: str, bugs: list[dict]) -> None:
    case = root / name
    (case / "before").mkdir(parents=True)
    (case / "after").mkdir()
    (case / "before" / "app.py").write_text(before)
    (case / "after" / "app.py").write_text(after)
    (case / "case.json").write_text(
        json.dumps({"source": "test", "fix_commit": "https://x.test", "bugs": bugs})
    )


def test_match_uses_tolerance_and_file() -> None:
    assert matches(finding(13), BUG, tolerance=1)
    assert not matches(finding(14), BUG, tolerance=1)
    assert matches(finding(7), BUG, tolerance=3)
    assert not matches(finding(11, file="other.py"), BUG, tolerance=3)


def test_score_counts_findings_and_caught_bugs_separately() -> None:
    # Two findings on the same bug are both true, but the bug is caught once.
    assert score([finding(10), finding(11), finding(50)], [BUG], tolerance=0) == (2, 1)


def test_metrics_and_confidence_threshold() -> None:
    case = {
        "bugs": [BUG.model_dump()],
        "findings": [finding(10).model_dump(), finding(50, confidence=0.2).model_dump()],
        "tokens": 100,
        "seconds": 1.0,
    }
    clean = {"bugs": [], "findings": [], "tokens": 0, "seconds": 3.0}
    m = metrics([case, clean], tolerance=0, min_confidence=0.0)
    assert (m["precision"], m["recall"], m["tokens_per_pr"], m["seconds_per_pr"]) == (
        0.5,
        1.0,
        50,
        2.0,
    )
    assert metrics([case, clean], tolerance=0, min_confidence=0.5)["precision"] == 1.0


def test_no_findings_means_precision_undefined() -> None:
    m = metrics([{"bugs": [BUG.model_dump()], "findings": [], "tokens": 0, "seconds": 0}], 0, 0)
    assert m["precision"] is None and m["f1"] == 0.0


def test_fake_pr_adds_only_the_changed_lines(tmp_path) -> None:
    make_case(tmp_path, "c", "a\nb\nc\n", "a\nB\nc\nd\n", [])
    files = fake_pr_files(tmp_path / "c")
    assert [f["filename"] for f in files] == ["app.py"]
    assert parse_pr_files(files)[0].added_lines == {2, 4}


def test_shipped_dataset_labels_point_at_added_lines() -> None:
    # A label outside the fake PR's added lines could never be caught.
    for case in load_cases():
        diffs = {d.path: d for d in parse_pr_files(fake_pr_files(run_eval.DATASET / case.id))}
        for bug in case.bugs:
            lines = set(range(bug.line_start, bug.line_end + 1))
            assert lines & diffs[bug.file].added_lines, case.id
    assert any(not c.bugs for c in load_cases()), "need at least one clean case"


def test_evaluate_end_to_end_without_llm(tmp_path, monkeypatch) -> None:
    make_case(tmp_path, "clean", "x = 1\n", "x = 1\npassword = 'hunter2'\n", [])
    make_case(tmp_path, "sql", "", "q = 1\n", [{**BUG.model_dump(), "line_start": 1}])

    async def fake_find_issues(diffs, root, llm, config):
        assert (root / "app.py").exists()  # scans a copy of after/
        return [finding(1)] if "q = 1" in (root / "app.py").read_text() else []

    monkeypatch.setattr(run_eval, "find_issues", fake_find_issues)
    monkeypatch.setenv("LLM_PROVIDER", "none")
    result = asyncio.run(run_eval.evaluate("security", [None], 3, 0.0, dataset=tmp_path))
    m = result["runs"][0]["metrics"]
    assert result["runs"][0]["provider"] == "none"
    assert (m["precision"], m["recall"], m["bugs_caught"]) == (1.0, 1.0, 1)


def test_report_compares_saved_runs(tmp_path) -> None:
    run = {"provider": "none", "model": None, "metrics": metrics([], 3, 0.0), "cases": []}
    for name in ("2026-01-01_a", "2026-01-02_b"):
        result = {"min_confidence": 0.0, "runs": [run]}
        (tmp_path / f"{name}.json").write_text(json.dumps(result))
    text = run_eval.write_report(tmp_path).read_text()
    assert "2026-01-01_a" in text and "2026-01-02_b" in text


def test_one_agent_runs_alone_and_is_scored_on_its_own_bugs(tmp_path, monkeypatch) -> None:
    perf_bug = {**BUG.model_dump(), "line_start": 1, "line_end": 1, "agent": "performance"}
    make_case(tmp_path, "mixed", "", "q = 1\n", [{**BUG.model_dump(), "line_start": 1}, perf_bug])
    seen = []

    async def fake_find_issues(diffs, root, llm, config):
        seen.append({a for a in run_eval.AGENTS if config.enabled(a)})
        return []

    monkeypatch.setattr(run_eval, "find_issues", fake_find_issues)
    [case] = load_cases(tmp_path)
    result = asyncio.run(run_eval.run_case(case, None, tmp_path, "performance"))
    assert seen == [{"performance"}]
    assert [b["agent"] for b in result["bugs"]] == ["performance"]
