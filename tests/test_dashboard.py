"""The dashboard's numbers come from the database and its page is safe to open."""

import asyncio

from reviewly import cli, db
from reviewly.config import get_settings
from reviewly.dashboard import render
from reviewly.findings import Finding
from reviewly.llm import Usage


def finding(category: str, severity: str) -> Finding:
    return Finding(
        agent="security", file="a.py", line_start=1, line_end=1, severity=severity,
        category=category, title="t", explanation="e", confidence=0.9,
    )  # fmt: skip


def save(engine, pr, sha, found=(), attempts=(), skipped=None, tokens=0, cost=0.0) -> None:
    usage = Usage(prompt_tokens=tokens, cost_usd=cost)
    asyncio.run(
        db.save_review(
            engine, "octo/play", pr, sha, skipped, list(found), list(attempts), usage, 1500
        )
    )


def fill(engine) -> None:
    """Two commits of PR 1, one of PR 2, and PR 3 skipped as too big."""
    save(engine, 1, "aaaaaaaaaa", [finding("sql-injection", "critical")] * 2,
         [db.Attempt("fix", "t", True), db.Attempt("fix", "t", False, "tests failed")],
         tokens=1000, cost=0.02)  # fmt: skip
    save(engine, 1, "bbbbbbbbbb", [finding("n-plus-one", "medium")],
         [db.Attempt("tests", "f", True)], tokens=500)  # fmt: skip
    save(engine, 2, "cccccccccc", tokens=500, cost=0.02)
    save(engine, 3, "dddddddddd", skipped="too many files")


def test_stats_add_up(engine) -> None:
    fill(engine)
    stats = asyncio.run(db.load_stats(engine, recent=2))
    assert stats.prs == 2  # two commits of one PR count once; the skipped PR doesn't count
    assert (stats.tokens, stats.cost_usd) == (2000, 0.04)
    assert stats.by_category == {"sql-injection": 2, "n-plus-one": 1}
    assert stats.by_severity == {"critical": 2, "medium": 1}
    assert stats.attempts == {"fix": (1, 2), "tests": (1, 1)}
    assert [(r["pr_number"], r["findings"]) for r in stats.recent] == [(3, 0), (2, 0)]


def test_page_shows_the_numbers(engine) -> None:
    fill(engine)
    page = render(asyncio.run(db.load_stats(engine)))
    assert "<b>50%</b>" in page and "fixes verified (1 of 2)" in page
    assert "$0.0200" in page and "1,000" in page  # per PR, over 2 PRs
    assert "https://github.com/octo/play/pull/1" in page
    assert "skipped (too big)" in page


def test_empty_database_still_renders(engine) -> None:
    page = render(asyncio.run(db.load_stats(engine)))
    assert "none yet" in page and "No findings yet." in page


def test_names_from_the_llm_are_escaped(engine) -> None:
    save(engine, 1, "a", [finding("<script>alert(1)</script>", "low")])
    assert "<script>" not in render(asyncio.run(db.load_stats(engine)))


def test_dashboard_command_prints_the_page(app_env, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path / 'd.db'}")
    get_settings.cache_clear()
    cli.main(["dashboard"])
    assert capsys.readouterr().out.startswith("<!DOCTYPE html>")
