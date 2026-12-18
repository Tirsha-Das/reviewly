"""The Test-coverage agent: write tests for the PR's untested code, proven useful in the sandbox.

1. Plain code runs the tests with coverage and finds the changed lines no test runs, and the
   functions they sit in.
2. The LLM writes new test files in a loop with three tools: read_file, write_file (new test
   files only) and run_tests.
3. Plain code decides when the tests are good enough. They must:
   - pass, and break no test that passed before;
   - raise the coverage of the PR's changed lines;
   - fail on a mutant: a copy of each newly tested function with its comparisons flipped,
     `+`/`-` swapped and its return values replaced by None. A test that still passes on
     broken code runs the code but checks nothing.
"""

import ast
import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from reviewly.agents.fixer import (
    READ_FILE,
    RUN_TESTS,
    is_test_file,
    newly_failing,
    read_tool,
    verified,
)
from reviewly.agents.tool_loop import function_tool, run_tools
from reviewly.llm import LLM
from reviewly.paths import inside
from reviewly.sandbox.runner import SandboxError, TestRun, run_tests

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
MAX_TURNS = 20  # model replies in one run; stops a model that reads and writes forever
MAX_MUTANTS = 3  # functions mutated per check: each mutant costs one sandbox run
MAX_TARGETS = 10  # functions named in the prompt; keeps the prompt small on big PRs
TOOL_OUTPUT_LIMIT = 2000  # characters of test output sent back to the model

SYSTEM_PROMPT = """You are the test writer of Reviewly, a code review bot for GitHub pull requests.

A pull request changed some functions and no test runs them. Write pytest tests for them.

Tools:
- read_file(path): read a file of the repository.
- write_file(path, content): create a NEW test file, e.g. tests/test_orders_reviewly.py.
  You can't change existing files, only the test files you created.
- run_tests(): run all tests with coverage in a sandbox without network. You have 3 runs.

Rules:
- Follow the style of the repository's existing tests: read one first (imports, fixtures,
  naming, plain asserts or classes).
- Tests run from the repository root with the root and src/ on the import path.
- Assert on results, not only that the code runs: your tests also have to fail when the
  function is broken on purpose (comparisons flipped, return values replaced by None).
- Don't test private details, sleep, or use the network.

Call run_tests after writing. You are done when it says the tests are verified. If you
can't write useful tests, reply with one sentence saying why, without calling a tool."""

TOOLS = [
    READ_FILE,
    function_tool(
        "write_file",
        "Create a new test file, or replace one you created. Other files can't be written.",
        {"path": "e.g. tests/test_orders_reviewly.py", "content": "the whole file"},
    ),
    RUN_TESTS,
]

# Each operator and the one that means the opposite: the mutation flips one into the other.
FLIPPED_COMPARE = {
    ast.Eq: ast.NotEq, ast.NotEq: ast.Eq, ast.Lt: ast.GtE, ast.GtE: ast.Lt,
    ast.Gt: ast.LtE, ast.LtE: ast.Gt, ast.In: ast.NotIn, ast.NotIn: ast.In,
    ast.Is: ast.IsNot, ast.IsNot: ast.Is,
}  # fmt: skip
FLIPPED_MATH = {ast.Add: ast.Sub, ast.Sub: ast.Add}


@dataclass
class Target:
    """A function with changed lines that no test runs."""

    file: str
    name: str
    line_start: int  # the `def` line
    line_end: int
    uncovered: list[int]  # its changed lines that no test ran

    def still_untested(self, run: TestRun) -> list[int]:
        """The target's uncovered lines that the run still didn't execute."""
        return sorted(set(self.uncovered) & run.missing.get(self.file, set()))

    @property
    def label(self) -> str:
        """e.g. 'app/orders.py:total'."""
        return f"{self.file}:{self.name}"


@dataclass
class TestsResult:
    """What happened: tests added or not, why, and the runs and numbers that prove it."""

    __test__ = False  # not a pytest test class, despite the name

    added: bool = False
    reason: str = ""
    baseline: TestRun | None = None
    final: TestRun | None = None  # the last test run with the new tests
    targets: list[Target] = field(default_factory=list)
    before: tuple[int, int] = (0, 0)  # (covered, coverable) changed lines before the new tests
    after: tuple[int, int] = (0, 0)
    mutants: list[tuple[str, bool]] = field(default_factory=list)  # (function, caught)
    attempts: int = 0  # test runs the model asked for
    written: list[str] = field(default_factory=list)  # the test files the model created

    @property
    def nothing_to_do(self) -> bool:
        """True when every changed line is already tested (or no changed line is code)."""
        return not self.targets and not self.reason


def percent(covered_and_total: tuple[int, int]) -> str:
    """e.g. (3, 4) -> '75% (3/4 lines)'."""
    covered, total = covered_and_total
    share = 100 * covered // total if total else 100
    return f"{share}% ({covered}/{total} lines)"


def changed_coverage(run: TestRun, changed: dict[str, set[int]]) -> tuple[int, int]:
    """(covered, coverable) among the changed lines, from a run with coverage.

    Coverable lines are statements coverage knows about: blank lines, comments and
    `else:` don't count. A file coverage never saw counts as no coverable lines.
    """
    covered = total = 0
    for path, lines in changed.items():
        missing = run.missing.get(path, set())
        statements = lines & (run.executed.get(path, set()) | missing)
        total += len(statements)
        covered += len(statements - missing)
    return covered, total


def _functions(tree: ast.AST) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    """Every function and method in a module, nested ones included."""
    return [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]


def uncovered_functions(repo: Path, run: TestRun, changed: dict[str, set[int]]) -> list[Target]:
    """The functions holding changed lines that the run didn't execute, file by file.

    A line belongs to the innermost function around it. Lines outside any function
    (module level) are left out: they run on import, so they're rarely the untested part.
    """
    targets: list[Target] = []
    for path, lines in sorted(changed.items()):
        uncovered = lines & run.missing.get(path, set())
        if not uncovered:
            continue
        try:
            tree = ast.parse(inside(repo, path).read_bytes())
        except (ValueError, OSError, SyntaxError):  # unsafe path, deleted file, not Python 3
            continue
        found: dict[ast.AST, list[int]] = {}
        for line in sorted(uncovered):
            around = [f for f in _functions(tree) if f.lineno <= line <= (f.end_lineno or 0)]
            if around:
                found.setdefault(max(around, key=lambda f: f.lineno), []).append(line)
        targets += [
            Target(path, f.name, f.lineno, f.end_lineno or f.lineno, sorted(ls))
            for f, ls in sorted(found.items(), key=lambda item: item[0].lineno)  # type: ignore[attr-defined]
        ]
    return targets


class _Mutator(ast.NodeTransformer):
    """Breaks code on purpose: flips comparisons, swaps + and -, and returns None."""

    changed = False

    def visit_Compare(self, node: ast.Compare) -> ast.AST:
        """a < b becomes a >= b, == becomes !=, in becomes not in, and so on."""
        self.generic_visit(node)
        for i, op in enumerate(node.ops):
            if type(op) in FLIPPED_COMPARE:
                node.ops[i] = FLIPPED_COMPARE[type(op)]()
                self.changed = True
        return node

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        """a + b becomes a - b and the other way round."""
        self.generic_visit(node)
        if type(node.op) in FLIPPED_MATH:
            node.op = FLIPPED_MATH[type(node.op)]()
            self.changed = True
        return node

    def visit_Return(self, node: ast.Return) -> ast.AST:
        """return x becomes return None (a bare `return` or `return None` stays)."""
        if node.value is not None and not (
            isinstance(node.value, ast.Constant) and node.value.value is None
        ):
            node.value = ast.Constant(None)
            self.changed = True
        return node


def mutate(source: bytes, target: Target) -> str | None:
    """The module's source with the target function broken, or None if nothing in it can break.

    Comments and formatting are lost (the AST is printed back), which is fine for a mutant
    that only lives for one test run.
    """
    tree = ast.parse(source)
    for func in _functions(tree):
        if func.name == target.name and func.lineno == target.line_start:
            mutator = _Mutator()
            func.body = [mutator.visit(stmt) for stmt in func.body]
            return ast.unparse(tree) if mutator.changed else None
    return None


def existing_test_files(repo: Path, limit: int = 30) -> list[str]:
    """Up to limit existing test files, so the model can pick one to copy the style of."""
    found = []
    for folder, dirs, files in os.walk(repo):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for name in sorted(files):
            rel = (Path(folder) / name).relative_to(repo).as_posix()
            if name.endswith(".py") and is_test_file(rel) and name != "conftest.py":
                found.append(rel)
                if len(found) >= limit:
                    return found
    return found


def first_message(repo: Path, targets: list[Target]) -> str:
    """The user message: each untested function with numbered source, and the existing tests."""
    parts = ["These functions were changed in the pull request and no test runs them:"]
    for t in targets[:MAX_TARGETS]:
        lines = inside(repo, t.file).read_text().splitlines()[t.line_start - 1 : t.line_end]
        source = "\n".join(f"{n:>5} {line}" for n, line in enumerate(lines, t.line_start))
        uncovered = ", ".join(map(str, t.uncovered))
        parts.append(f"### {t.label} (untested lines: {uncovered})\n```python\n{source}\n```")
    existing = existing_test_files(repo)
    parts.append(
        "Existing test files: " + (", ".join(existing) if existing else "none yet (use tests/).")
    )
    return "\n\n".join(parts)


def statement_lines(source: bytes) -> set[int]:
    """The line each statement starts on: roughly what coverage counts as coverable."""
    return {n.lineno for n in ast.walk(ast.parse(source)) if isinstance(n, ast.stmt)}


def fill_unreported(repo: Path, run: TestRun, changed: dict[str, set[int]]) -> None:
    """Count changed files the coverage report left out as wholly untested.

    coverage.py only reports files that were imported (or sit in a package), so a new
    module no test imports is missing from the report; its statements all count as missing.
    """
    for path in changed:
        if path in run.executed or path in run.missing:
            continue
        try:
            run.missing[path] = statement_lines(inside(repo, path).read_bytes())
        except (ValueError, OSError, SyntaxError):  # unsafe path, deleted file, not Python 3
            continue


async def _run_tests(repo: Path, timeout: int, paths: list[str] | None = None) -> TestRun:
    """run_tests in a worker thread, so the event loop keeps serving webhooks meanwhile."""
    return await asyncio.to_thread(run_tests, repo, timeout, False, paths)


async def _coverage_run(repo: Path, timeout: int, changed: dict[str, set[int]]) -> TestRun:
    """All tests with coverage, with unreported changed files counted as untested."""
    run = await asyncio.to_thread(run_tests, repo, timeout, True)
    fill_unreported(repo, run, changed)
    return run


def _write(repo: Path, args: dict, result: TestsResult) -> str:
    """The write_file tool: new test files only, so the code and existing tests stay as they are.

    conftest.py is refused too: its fixtures and hooks apply to every test, old ones included.
    """
    path = inside(repo, args["path"])
    rel = path.relative_to(repo.resolve()).as_posix()
    p = PurePosixPath(rel)
    if p.suffix != ".py" or not is_test_file(rel) or p.name == "conftest.py" or rel[0] == ".":
        return f"Error: {rel} is not a test file. Name it like tests/test_<module>_reviewly.py."
    if path.exists() and rel not in result.written:
        return f"Error: {rel} already exists. Create a new test file instead."
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(args["content"])
    if rel not in result.written:
        result.written.append(rel)
    return f"Wrote {rel}."


async def check_mutants(repo: Path, result: TestsResult, after: TestRun, timeout: int) -> None:
    """Break each newly tested function in turn and record whether the new tests notice.

    The file is restored byte for byte after each run, so the checkout stays commit-ready.
    """
    result.mutants = []
    newly_tested = [t for t in result.targets if t.still_untested(after) != t.uncovered]
    for target in newly_tested[:MAX_MUTANTS]:
        path = inside(repo, target.file)
        original = path.read_bytes()
        mutant = mutate(original, target)
        if mutant is None:
            continue
        path.write_text(mutant)
        try:
            run = await _run_tests(repo, timeout, result.written)
        finally:
            path.write_bytes(original)
        # Failing, crashing or hanging all count as caught; exit 5 means no test ran at all.
        result.mutants.append((target.label, not run.passed and run.exit_code != 5))


async def _test(repo: Path, changed: dict[str, set[int]], result: TestsResult, timeout: int) -> str:
    """The run_tests tool: run, then apply the three checks. Sets result.added when all pass."""
    if not result.written:
        return "You haven't written a test file yet. Use write_file first."
    assert result.baseline is not None  # add_tests() runs the baseline before the loop
    result.attempts += 1
    after = result.final = await _coverage_run(repo, timeout, changed)
    result.after = changed_coverage(after, changed)
    if not verified(result.baseline, after):
        broken = newly_failing(result.baseline, after) or after.failed
        problem = f"tests failed ({after.summary})" + (
            f": {', '.join(broken[:10])}" if broken else ""
        )
    elif result.after[0] <= result.before[0]:
        problem = f"coverage of the changed lines didn't go up: still {percent(result.after)}"
    else:
        await check_mutants(repo, result, after, timeout)
        survived = [label for label, caught in result.mutants if not caught]
        if not survived:
            result.added = True
            return f"Verified: tests pass and changed-line coverage is {percent(result.after)}."
        problem = "the tests still pass when these functions are broken: " + ", ".join(survived)

    if result.attempts >= MAX_ATTEMPTS:
        result.reason = f"the tests weren't good enough after {MAX_ATTEMPTS} runs: {problem}"
    untested = [
        f"{t.label} lines {lines}" for t in result.targets if (lines := t.still_untested(after))
    ]
    message = f"Not verified: {problem}."
    if untested:
        message += " Still untested: " + "; ".join(untested) + "."
    return message + f"\n\nOutput (end):\n{after.output[-TOOL_OUTPUT_LIMIT:]}"


async def _call_tool(
    name: str,
    raw_args: str,
    repo: Path,
    changed: dict[str, set[int]],
    result: TestsResult,
    timeout: int,
) -> str:
    """Run the tool the model asked for; bad arguments come back as an error it can act on."""
    try:
        args = json.loads(raw_args or "{}")
        if name == "read_file":
            return read_tool(repo, args)
        if name == "write_file":
            return _write(repo, args, result)
        if name == "run_tests":
            return await _test(repo, changed, result, timeout)
        return f"Error: unknown tool {name}."
    except (ValueError, KeyError, TypeError, OSError, SyntaxError) as exc:
        return f"Error: {exc}"


async def add_tests(
    changed: dict[str, set[int]], repo: Path, llm: LLM, timeout: int
) -> TestsResult:
    """Write tests for the untested changed code in the checkout at repo (files added in place).

    Args:
        changed: repo-relative path -> line numbers the PR added, for its non-test Python files.
        repo: a checkout of the PR branch.
        llm: a model that supports tool calling.
        timeout: wall-clock limit in seconds for each test run.

    Returns a TestsResult: added=True only when the new tests passed all three checks;
    nothing_to_do when every changed line was already tested.
    """
    result = TestsResult()
    try:
        result.baseline = baseline = await _coverage_run(repo, timeout, changed)
    except (OSError, SandboxError) as exc:
        result.reason = f"the sandbox could not run: {exc}"
        return result
    # Exit 5 (no tests at all) is fine here: a repo without tests needs them most.
    if baseline.timed_out or baseline.exit_code not in (0, 1, 5):
        result.reason = f"the tests can't run on this branch ({baseline.summary})"
        return result
    result.before = result.after = changed_coverage(baseline, changed)
    result.targets = uncovered_functions(repo, baseline, changed)
    if not result.targets:
        return result

    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": first_message(repo, result.targets)},
    ]
    reason = await run_tools(
        llm,
        messages,
        TOOLS,
        lambda name, args: _call_tool(name, args, repo, changed, result, timeout),
        lambda: result.added or bool(result.reason),
        MAX_TURNS,
        "tester",
    )
    if not result.added and not result.reason:
        result.reason = reason
    return result
