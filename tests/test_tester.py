import asyncio
import json

import pytest
from openai.types.chat import ChatCompletionMessage
from test_fixer import FakeLLM, call
from test_sandbox import docker_works

from reviewly.agents import tester
from reviewly.agents.tester import (
    Target,
    changed_coverage,
    fill_unreported,
    mutate,
    uncovered_functions,
)
from reviewly.sandbox.runner import TestRun, read_coverage

SHOP = (
    "RATE = 2\n"  # 1
    "\n"
    "\n"
    "def total(a, b):\n"  # 4
    "    if a > 0:\n"  # 5
    "        return a + b\n"  # 6
    "    return b\n"  # 7
    "\n"
    "\n"
    "def noop():\n"  # 10
    "    pass\n"  # 11
)
CHANGED = {"shop.py": {4, 5, 6, 7, 10, 11}}
STOP = ChatCompletionMessage(role="assistant", content="I give up")
GOOD_TEST = "from shop import total\n\n\ndef test_total():\n    assert total(1, 2) == 3\n"


def coverage_run(executed: set[int], missing: set[int], code: int = 0) -> TestRun:
    return TestRun(code, [], "1 passed in 0.1s", executed={"shop.py": executed},
                   missing={"shop.py": missing})  # fmt: skip


def test_changed_coverage_counts_only_statements() -> None:
    run = coverage_run({1, 4, 10, 11}, {5, 6, 7})
    assert changed_coverage(run, {"shop.py": {3, 4, 5, 6, 7}}) == (1, 4)  # 3 is blank
    assert changed_coverage(run, {"other.py": {1}}) == (0, 0)


def test_a_module_no_test_imports_counts_as_untested(tmp_path) -> None:
    (tmp_path / "shop.py").write_text(SHOP)
    run = TestRun(5, [], "no tests ran")
    fill_unreported(tmp_path, run, CHANGED)
    assert run.missing["shop.py"] == {1, 4, 5, 6, 7, 10, 11}
    assert changed_coverage(run, CHANGED) == (0, 6)


def test_uncovered_lines_map_to_their_function(tmp_path) -> None:
    (tmp_path / "shop.py").write_text(SHOP)
    [target] = uncovered_functions(tmp_path, coverage_run({1, 4, 5, 7, 10, 11}, {6}), CHANGED)
    assert (target.label, target.line_start, target.line_end, target.uncovered) == (
        "shop.py:total", 4, 7, [6]
    )  # fmt: skip


def test_mutant_flips_comparisons_math_and_returns() -> None:
    mutant = mutate(SHOP.encode(), Target("shop.py", "total", 4, 7, [6]))
    assert "if a <= 0:" in mutant and "return None" in mutant and "a + b" not in mutant
    assert "RATE = 2" in mutant  # the rest of the module is untouched
    assert mutate(SHOP.encode(), Target("shop.py", "noop", 10, 11, [11])) is None


def test_read_coverage_rejects_links_and_junk(tmp_path) -> None:
    report = tmp_path / "cov.json"
    report.write_text(json.dumps({"files": {"/work/a.py": {"executed_lines": [1],
                                                           "missing_lines": [2]}}}))  # fmt: skip
    assert read_coverage(report) == ({"a.py": {1}}, {"a.py": {2}})
    link = tmp_path / "link.json"
    link.symlink_to(report)
    assert read_coverage(link) == ({}, {})
    report.write_text('{"files": [1]}')
    assert read_coverage(report) == ({}, {})


def sandbox(monkeypatch, *runs: TestRun) -> list[tuple]:
    """Make the sandbox return these runs in order; record each call and the code it saw."""
    queue, calls = list(runs), []

    def fake(repo, timeout, coverage=False, paths=None):
        calls.append((coverage, paths, (repo / "shop.py").read_text()))
        return queue.pop(0)

    monkeypatch.setattr(tester, "run_tests", fake)
    return calls


def run_agent(tmp_path, llm):
    (tmp_path / "shop.py").write_text(SHOP)
    return asyncio.run(tester.add_tests(CHANGED, tmp_path, llm, timeout=60))


def test_verified_tests_pass_cover_and_catch_the_mutant(tmp_path, monkeypatch) -> None:
    calls = sandbox(
        monkeypatch,
        TestRun(5, [], "no tests ran"),  # baseline: the repo has no tests yet
        coverage_run({1, 4, 5, 6, 7, 10, 11}, set()),
        TestRun(1, ["tests/test_shop_reviewly.py::test_total"], "1 failed"),  # the mutant
    )
    llm = FakeLLM(
        call("write_file", path="tests/test_shop_reviewly.py", content=GOOD_TEST),
        call("run_tests"),
    )
    result = run_agent(tmp_path, llm)
    assert result.added, result.reason
    assert (result.before, result.after) == ((0, 6), (6, 6))
    assert result.mutants == [("shop.py:total", True)]  # noop has nothing to break
    assert calls[2][:2] == (False, ["tests/test_shop_reviewly.py"])  # only the new tests
    assert "return None" in calls[2][2]  # they ran against the mutant ...
    assert (tmp_path / "shop.py").read_text() == SHOP  # ... and the code is restored
    assert "shop.py:total" in llm.calls[0][1]["content"]


def test_tests_that_miss_the_mutant_are_not_verified(tmp_path, monkeypatch) -> None:
    covered = coverage_run({1, 4, 5, 6, 7, 10, 11}, set())
    survived = TestRun(0, [], "1 passed")
    sandbox(monkeypatch, TestRun(5, [], ""), *[covered, survived] * 3)
    write = call("write_file", path="tests/test_shop_reviewly.py", content="def test_x(): pass")
    result = run_agent(tmp_path, FakeLLM(write, *[call("run_tests")] * 3))
    assert not result.added and result.attempts == 3
    assert "still pass when these functions are broken: shop.py:total" in result.reason


def test_coverage_must_go_up(tmp_path, monkeypatch) -> None:
    sandbox(monkeypatch, TestRun(5, [], ""), coverage_run({1}, {4, 5, 6, 7, 10, 11}))
    write = call("write_file", path="tests/test_shop_reviewly.py", content="def test_x(): pass")
    llm = FakeLLM(write, call("run_tests"), STOP)
    result = run_agent(tmp_path, llm)
    assert not result.added and result.reason == "the model gave up: I give up"
    assert "didn't go up: still 0% (0/6 lines)" in llm.calls[-1][-1]["content"]


def test_only_new_test_files_can_be_written(tmp_path, monkeypatch) -> None:
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_old.py").write_text("def test_old(): pass\n")
    sandbox(monkeypatch, TestRun(5, [], ""))
    llm = FakeLLM(
        call("write_file", path="shop.py", content="x"),
        call("write_file", path="tests/test_old.py", content="x"),
        call("write_file", path="tests/conftest.py", content="x"),
        call("write_file", path="../outside_test.py", content="x"),
        STOP,
    )
    result = run_agent(tmp_path, llm)
    outputs = [m["content"] for m in llm.calls[-1] if m["role"] == "tool"]
    assert "is not a test file" in outputs[0]
    assert "already exists" in outputs[1]
    assert "is not a test file" in outputs[2]
    assert "escapes the repository" in outputs[3]
    assert result.written == [] and (tmp_path / "shop.py").read_text() == SHOP


def test_fully_tested_code_needs_nothing(tmp_path, monkeypatch) -> None:
    sandbox(monkeypatch, coverage_run({1, 4, 5, 6, 7, 10, 11}, set()))
    result = run_agent(tmp_path, FakeLLM())
    assert result.nothing_to_do and result.before == (6, 6)


def test_broken_baseline_stops_before_the_llm(tmp_path, monkeypatch) -> None:
    sandbox(monkeypatch, TestRun(2, [], "1 error in 0.1s"))
    result = run_agent(tmp_path, FakeLLM())
    assert result.reason == "the tests can't run on this branch (1 error in 0.1s)"


@pytest.mark.skipif(not docker_works(), reason="Docker is not available")
def test_real_sandbox_measures_coverage_and_kills_the_mutant(tmp_path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "shop.py").write_text(SHOP)
    changed = {"src/shop.py": set(range(1, 12))}
    llm = FakeLLM(
        call("write_file", path="tests/test_shop_reviewly.py", content=GOOD_TEST),
        call("run_tests"),
    )
    result = asyncio.run(tester.add_tests(changed, tmp_path, llm, timeout=120))
    assert result.added, (result.reason, result.final and result.final.output)
    assert result.before == (0, 7)  # no tests yet: the module was never imported
    assert result.after[0] > 0
    assert result.mutants == [("src/shop.py:total", True)]
    assert (tmp_path / "src" / "shop.py").read_text() == SHOP
