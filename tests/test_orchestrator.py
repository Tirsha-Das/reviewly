import asyncio

import pytest

from reviewly import orchestrator
from reviewly.diff import FileDiff
from reviewly.findings import Finding
from reviewly.orchestrator import file_kind, find_issues, merge, route, same_issue
from reviewly.repo_config import RepoConfig


def diff(path: str, lines: set[int] | None = None) -> FileDiff:
    return FileDiff(path=path, patch="", added_lines=lines or {1, 2, 3})


def finding(agent="security", category="sql-injection", title="SQL injection", **kw) -> Finding:
    base = dict(
        agent=agent,
        file="app.py",
        line_start=2,
        line_end=2,
        severity="high",
        category=category,
        title=title,
        explanation="x",
        confidence=0.8,
    )
    return Finding(**{**base, **kw})


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("README.md", "docs"),
        ("docs/guide/setup.py", "docs"),
        ("app/migrations/0004_add_index.py", "migration"),
        ("schema.sql", "migration"),
        ("tests/test_app.py", "test"),
        ("test_utils.py", "test"),
        ("pyproject.toml", "config"),
        (".env.example", "config"),
        ("src/app/views.py", "code"),
    ],
)
def test_file_kind(path: str, kind: str) -> None:
    assert file_kind(path) == kind


def test_route_sends_each_kind_to_its_agents() -> None:
    plan = route(
        [diff("README.md"), diff("db/migrations/1.py"), diff("auth/login.py")], RepoConfig()
    )
    names = {agent: [d.path for d in files] for agent, files in plan.files.items()}
    assert names == {
        "security": ["db/migrations/1.py", "auth/login.py"],
        "performance": ["db/migrations/1.py", "auth/login.py"],
        "style": ["README.md", "auth/login.py"],
    }
    assert plan.focus == ["auth/login.py"]  # auth code: security looks hardest


def test_docs_only_pr_skips_security_and_performance() -> None:
    assert set(route([diff("docs/intro.md")], RepoConfig()).files) == {"style"}


def test_route_honours_disabled_agents_and_ignored_paths() -> None:
    config = RepoConfig(agents={"style": False}, ignore_paths=["vendor/*"])
    plan = route([diff("vendor/lib.py"), diff("app.py")], config)
    assert set(plan.files) == {"security", "performance"}
    assert [d.path for d in plan.files["security"]] == ["app.py"]


def test_same_issue_needs_same_place_and_meaning() -> None:
    a = finding()
    assert same_issue(a, finding(agent="performance", title="Possible SQL injection"))
    assert not same_issue(a, finding(line_start=5, line_end=5))  # other lines
    assert not same_issue(a, finding(file="other.py"))
    assert not same_issue(a, finding(category="hardcoded-secret", title="AWS key in source"))


def test_merge_keeps_the_top_ranked_duplicate() -> None:
    weak = finding(confidence=0.3, category="sql")
    strong = finding(severity="critical")
    other = finding(category="n-plus-one", title="Query inside a loop", agent="performance")
    assert merge([weak, other, strong]) == [strong, other]


def test_find_issues_runs_routed_agents_in_parallel_and_filters(monkeypatch) -> None:
    calls = []

    async def fake_perf(diffs, llm):
        calls.append(("performance", [d.path for d in diffs]))
        await asyncio.sleep(0)
        return [finding(agent="performance", category="n-plus-one", title="Loop query")]

    async def fake_style(diffs, llm, rules):
        calls.append(("style", [d.path for d in diffs], rules))
        return [finding(agent="style", category="naming", title="Vague name", severity="low")]

    tool_hits = [finding(), finding(line_start=9, line_end=9)]  # line 9 isn't added
    monkeypatch.setattr(orchestrator, "run_static_tools", lambda root: list(tool_hits))
    monkeypatch.setattr(orchestrator.performance, "review", fake_perf)
    monkeypatch.setattr(orchestrator.style, "review", fake_style)

    config = RepoConfig(min_severity="medium", rules=["r1"])
    found = asyncio.run(find_issues([diff("app.py")], None, None, config))  # type: ignore[arg-type]
    assert [f.agent for f in found] == ["security", "performance"]  # low style finding dropped
    assert ("style", ["app.py"], ["r1"]) in calls
