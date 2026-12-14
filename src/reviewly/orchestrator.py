"""The Orchestrator: route files to agents, run them in parallel, merge and rank what they find.

This is the review itself, without GitHub: review.py feeds it a real PR and the eval harness
feeds it fake ones.
"""

import asyncio
import re
from collections.abc import Awaitable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from reviewly.agents import performance, security, style
from reviewly.diff import FileDiff
from reviewly.findings import Finding, rank
from reviewly.llm import LLM
from reviewly.repo_config import AGENTS, RepoConfig
from reviewly.static_tools import run_static_tools

DOC_SUFFIXES = {".md", ".rst", ".txt", ".adoc"}
CONFIG_SUFFIXES = {".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".env", ".lock"}
# Which agents look at each kind of file. Plain rules: cheaper and more predictable than an LLM.
ROUTES: dict[str, set[str]] = {
    "docs": {"style"},  # prose: no exploits or hot loops to find
    "config": {"security"},  # secrets and unsafe settings live here
    "test": {"security", "style"},  # test speed is not the product's speed
    "migration": {"security", "performance"},  # locks and missing indexes; generated style
    "code": set(AGENTS),
}
AUTH_PATH = re.compile(r"auth|login|session|passw|token|jwt|oauth|crypt|secret|permission", re.I)
WORD = re.compile(r"[a-z]{3,}")


def file_kind(path: str) -> str:
    """One of ROUTES' keys: docs, config, test, migration or code."""
    p = PurePosixPath(path.lower())
    if p.suffix in DOC_SUFFIXES or "docs" in p.parts or p.name.startswith("license"):
        return "docs"
    if "migrations" in p.parts or p.suffix == ".sql":
        return "migration"
    if "tests" in p.parts or "test" in p.parts or p.name.startswith("test_"):
        return "test"
    if p.suffix in CONFIG_SUFFIXES or p.name.startswith(".env"):
        return "config"
    return "code"


@dataclass
class Plan:
    """Which files each agent reviews, and which files are auth code (security looks hardest)."""

    files: dict[str, list[FileDiff]] = field(default_factory=dict)
    focus: list[str] = field(default_factory=list)


def route(diffs: list[FileDiff], config: RepoConfig) -> Plan:
    """Decide which enabled agents run on which files; ignored files go to no agent.

    An agent with no files is left out of the plan, so it doesn't run (or cost tokens).
    """
    plan = Plan()
    for d in diffs:
        if config.ignored(d.path):
            continue
        for agent in sorted(ROUTES[file_kind(d.path)]):
            if config.enabled(agent):
                plan.files.setdefault(agent, []).append(d)
        if AUTH_PATH.search(d.path) and "security" in plan.files:
            plan.focus.append(d.path)
    return plan


def first_changed_line(finding: Finding, diffs: dict[str, FileDiff]) -> int | None:
    """The first line of the finding that this PR added, or None if it only touches old code."""
    diff = diffs.get(finding.file)
    if diff is None:
        return None
    return next(
        (n for n in sorted(diff.added_lines) if finding.line_start <= n <= finding.line_end), None
    )


def _words(f: Finding) -> set[str]:
    """The lowercase words (3+ letters) of a finding's category and title."""
    return set(WORD.findall(f"{f.category} {f.title}".lower()))


def same_issue(a: Finding, b: Finding) -> bool:
    """True if two findings describe the same thing: same file, overlapping lines, and the same
    category or at least half of the shorter one's category-and-title words in common.

    shortcut: word overlap misses paraphrases ("SQL injection" vs "unsafe query"); compare
    embeddings if the eval shows duplicates slipping through.
    """
    if a.file != b.file or a.line_start > b.line_end or b.line_start > a.line_end:
        return False
    if a.category == b.category:
        return True
    wa, wb = _words(a), _words(b)
    return bool(wa and wb) and len(wa & wb) * 2 >= min(len(wa), len(wb))


def merge(findings: list[Finding]) -> list[Finding]:
    """Rank the findings, then drop each one that repeats a higher-ranked finding."""
    kept: list[Finding] = []
    for f in rank(findings):
        if not any(same_issue(f, k) for k in kept):
            kept.append(f)
    return kept


async def _security(
    diffs: list[FileDiff], root: Path, llm: LLM | None, focus: list[str]
) -> list[Finding]:
    """Run the static tools over root, then the Security agent on their output."""
    tool_findings = await asyncio.to_thread(run_static_tools, root)
    return await security.review(diffs, tool_findings, llm, focus)


async def find_issues(
    diffs: list[FileDiff], root: Path, llm: LLM | None, config: RepoConfig | None = None
) -> list[Finding]:
    """Review the PR's files (downloaded under root) with every routed agent at once.

    Returns the merged findings, most severe first, keeping only those on lines this PR
    added and at or above the repo's min_severity.
    """
    config = config or RepoConfig()
    plan = route(diffs, config)
    jobs: list[Awaitable[list[Finding]]] = []
    if "security" in plan.files:
        jobs.append(_security(plan.files["security"], root, llm, plan.focus))
    if "performance" in plan.files:
        jobs.append(performance.review(plan.files["performance"], llm))
    if "style" in plan.files:
        jobs.append(style.review(plan.files["style"], llm, config.rules))
    found = [f for agent_findings in await asyncio.gather(*jobs) for f in agent_findings]
    # Only report lines this PR added (old code isn't the author's fault) and not ignored.
    by_path = {d.path: d for d in diffs if not config.ignored(d.path)}
    return merge(
        [
            f
            for f in found
            if first_changed_line(f, by_path) is not None and config.severe_enough(f.severity)
        ]
    )
