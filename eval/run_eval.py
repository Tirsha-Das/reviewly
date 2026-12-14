"""Measure a Reviewly agent against labeled bugs: precision, recall, F1, tokens and time per PR.

    python eval/run_eval.py --agent security                  # one agent; provider from .env
    python eval/run_eval.py --agent all                       # every agent together (default)
    python eval/run_eval.py --provider none gemini groq       # compare providers in one table
    python eval/run_eval.py --min-confidence 0.5              # try a confidence threshold

Each case in eval/dataset/ becomes a fake PR (before/ -> after/), goes through the same
review code as a real PR, and is scored against the case's labeled bug lines. Every run is
saved to eval/results/, and eval/results/report.md compares all saved runs.
"""

import argparse
import asyncio
import difflib
import json
import logging
import os
import shutil
import subprocess  # noqa: S404  # fixed git command, never a shell
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel

from reviewly.config import LLMSettings
from reviewly.diff import parse_pr_files
from reviewly.findings import Finding
from reviewly.llm import make_llm
from reviewly.orchestrator import find_issues
from reviewly.repo_config import AGENTS, RepoConfig

EVAL_DIR = Path(__file__).parent
DATASET = EVAL_DIR / "dataset"
RESULTS = EVAL_DIR / "results"


class Bug(BaseModel):
    """One labeled bug: the file and the lines of the "after" version where it lives,
    and the agent whose job it is to catch it."""

    file: str
    line_start: int
    line_end: int
    category: str
    agent: str = "security"


class Case(BaseModel):
    """One eval case, read from eval/dataset/<id>/case.json. A clean case has no bugs."""

    id: str = ""  # the folder name, filled in by load_cases
    source: str
    fix_commit: str = ""  # empty for a synthetic case
    bugs: list[Bug]


def load_cases(dataset: Path = DATASET) -> list[Case]:
    """Every case under dataset, sorted by id. Raises ValidationError on a malformed case.json."""
    return [
        Case.model_validate({**json.loads(path.read_text()), "id": path.parent.name})
        for path in sorted(dataset.glob("*/case.json"))
    ]


def fake_pr_files(case_dir: Path) -> list[dict]:
    """The case as GitHub's "list PR files" API would return it: one patch per file.

    before/ is the PR's base and after/ its head. Files only in before/ are ignored.
    """
    files = []
    for after in sorted(p for p in (case_dir / "after").rglob("*") if p.is_file()):
        path = after.relative_to(case_dir / "after").as_posix()
        before = case_dir / "before" / path
        old = before.read_text().splitlines() if before.exists() else []
        new = after.read_text().splitlines()
        lines = list(difflib.unified_diff(old, new, n=3, lineterm=""))[2:]  # drop ---/+++
        if lines:
            changes = sum(line[:1] in "+-" for line in lines if not line.startswith("@@"))
            status = "modified" if before.exists() else "added"
            files.append(
                {"filename": path, "status": status, "patch": "\n".join(lines), "changes": changes}
            )
    return files


def matches(finding: Finding, bug: Bug, tolerance: int) -> bool:
    """True if the finding is in the bug's file and within tolerance lines of its range."""
    return (
        finding.file == bug.file
        and finding.line_start <= bug.line_end + tolerance
        and finding.line_end >= bug.line_start - tolerance
    )


def score(findings: list[Finding], bugs: list[Bug], tolerance: int) -> tuple[int, int]:
    """(findings that hit a labeled bug, labeled bugs hit by at least one finding)."""
    true_findings = sum(any(matches(f, b, tolerance) for b in bugs) for f in findings)
    caught = sum(any(matches(f, b, tolerance) for f in findings) for b in bugs)
    return true_findings, caught


def metrics(cases: list[dict], tolerance: int, min_confidence: float) -> dict:
    """Precision, recall, F1, tokens and seconds per PR over all case results of one run.

    Each case result holds its labeled "bugs" and raw "findings"; findings below
    min_confidence are dropped first. Precision is None when there are no findings at all.
    """
    found = labeled = true_findings = caught = 0
    for case in cases:
        bugs = [Bug.model_validate(b) for b in case["bugs"]]
        findings = [Finding.model_validate(f) for f in case["findings"]]
        findings = [f for f in findings if f.confidence >= min_confidence]
        hits, got = score(findings, bugs, tolerance)
        found, labeled = found + len(findings), labeled + len(bugs)
        true_findings, caught = true_findings + hits, caught + got
    precision = true_findings / found if found else None
    recall = caught / labeled if labeled else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision and recall else 0.0
    n = len(cases) or 1
    return {
        "findings": found,
        "true_findings": true_findings,
        "bugs": labeled,
        "bugs_caught": caught,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "tokens_per_pr": sum(c["tokens"] for c in cases) / n,
        "seconds_per_pr": sum(c["seconds"] for c in cases) / n,
    }


def settings_for(provider: str | None) -> LLMSettings:
    """LLM settings for one --provider value; None means the provider in .env, as configured.

    Another provider uses its default model and URL, and its key from <PROVIDER>_API_KEY
    (environment or .env), so several providers can be compared in one run.
    """
    configured = LLMSettings()
    if provider is None or provider == configured.llm_provider.lower():
        return configured
    env = {**dotenv_values(".env"), **os.environ}
    return LLMSettings(
        llm_provider=provider,
        llm_api_key=env.get(f"{provider.upper()}_API_KEY"),
        llm_model=None,
        llm_base_url=None,
    )


def config_for(agent: str) -> RepoConfig:
    """A repo config that turns on only this agent, or every agent for "all"."""
    if agent == "all":
        return RepoConfig()
    return RepoConfig(agents={a: a == agent for a in AGENTS})


async def run_case(case: Case, llm, dataset: Path, agent: str = "all") -> dict:
    """Review one case's fake PR with one agent (or all) and return its labels, raw findings,
    tokens and seconds. Only the bugs that agent should catch count as labels."""
    case_dir = dataset / case.id
    diffs = parse_pr_files(fake_pr_files(case_dir))
    tokens_before = llm.prompt_tokens + llm.completion_tokens if llm else 0
    started = time.perf_counter()
    # Scan a copy in a temp dir, as a real review does, so this repo's config can't leak in.
    with tempfile.TemporaryDirectory(prefix="reviewly-eval-") as tmp:
        root = Path(tmp) / "pr"
        shutil.copytree(case_dir / "after", root)
        findings = await find_issues(diffs, root, llm, config_for(agent))
    bugs = [b for b in case.bugs if agent in ("all", b.agent)]
    return {
        "case": case.id,
        "bugs": [b.model_dump() for b in bugs],
        "findings": [f.model_dump() for f in findings],
        "tokens": (llm.prompt_tokens + llm.completion_tokens if llm else 0) - tokens_before,
        "seconds": round(time.perf_counter() - started, 2),
    }


async def run_provider(
    provider: str | None,
    cases: list[Case],
    tolerance: int,
    min_confidence: float,
    dataset: Path,
    agent: str = "all",
) -> dict:
    """Run every case on one provider and return the provider, model, metrics and case results."""
    settings = settings_for(provider)
    llm = make_llm(settings)
    results = [await run_case(case, llm, dataset, agent) for case in cases]
    run = {
        "provider": settings.llm_provider.lower(),
        "model": llm.model if llm else None,
        "metrics": metrics(results, tolerance, min_confidence),
        "cases": results,
    }
    if llm and run["metrics"]["tokens_per_pr"] == 0:
        # The agent falls back to static tools when the LLM fails, so say so loudly.
        logging.warning("%s used no tokens: check its key; these are static-tool numbers", provider)
    return run


def git_sha() -> str:
    """The short commit SHA of this checkout, with "-dirty" if it has uncommitted changes."""

    def git(*args: str) -> str:
        """Output of one git command run in the eval folder."""
        return subprocess.run(  # noqa: S603  # fixed git command, no shell
            ["git", *args],  # noqa: S607  # git from PATH, as a developer runs it
            cwd=EVAL_DIR,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    try:
        # Saved runs and the report change on every run, so they don't make a checkout dirty.
        changed = git("status", "--porcelain", "-uno", "--", ":/", ":(top,exclude)eval/results")
        dirty = "-dirty" if changed else ""
        return git("rev-parse", "--short", "HEAD") + dirty
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def fmt(value: float | None) -> str:
    """A metric as 0.00, or "n/a" when it is undefined."""
    return "n/a" if value is None else f"{value:.2f}"


def table(rows: list[tuple[str, dict, dict]]) -> str:
    """A Markdown table with one row per (run name, run settings, provider run)."""
    out = [
        "| Run | Agent | Provider | Model | Min conf. | Precision | Recall | F1 | Bugs caught "
        "| True / all findings | Tokens/PR | Sec/PR |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for name, result, run in rows:
        m = run["metrics"]
        out.append(
            f"| {name} | {result.get('agent', 'security')} | {run['provider']} "
            f"| {run['model'] or '-'} | {result['min_confidence']} "
            f"| {fmt(m['precision'])} | {fmt(m['recall'])} | {fmt(m['f1'])} "
            f"| {m['bugs_caught']}/{m['bugs']} | {m['true_findings']}/{m['findings']} "
            f"| {m['tokens_per_pr']:.0f} | {m['seconds_per_pr']:.1f} |"
        )
    return "\n".join(out)


def write_report(results_dir: Path = RESULTS) -> Path:
    """Write report.md: one table comparing every saved run, oldest first. Returns its path."""
    rows = []
    for path in sorted(results_dir.glob("*.json")):
        result = json.loads(path.read_text())
        rows += [(path.stem, result, run) for run in result["runs"]]
    report = results_dir / "report.md"
    report.write_text(
        "# Reviewly eval report\n\n"
        "Generated by `eval/run_eval.py` from the runs in this folder. "
        "A finding counts as true when it is in the labeled file within the run's "
        "tolerance of the labeled lines.\n\n" + table(rows) + "\n"
    )
    return report


async def evaluate(
    agent: str,
    providers: list[str | None],
    tolerance: int,
    min_confidence: float,
    dataset: Path = DATASET,
) -> dict:
    """Run every case on every provider and return the whole run, ready to save."""
    cases = load_cases(dataset)
    return {
        "date": datetime.now(UTC).isoformat(timespec="seconds"),
        "git_sha": git_sha(),
        "agent": agent,
        "tolerance": tolerance,
        "min_confidence": min_confidence,
        "runs": [
            await run_provider(p, cases, tolerance, min_confidence, dataset, agent)
            for p in providers
        ],
    }


def main(argv: list[str] | None = None) -> None:
    """Entry point: run the eval, print the table, save the run and refresh report.md."""
    parser = argparse.ArgumentParser(description="Measure Reviewly against labeled bugs")
    parser.add_argument(
        "--agent",
        choices=[*AGENTS, "all"],
        default="all",
        help="score one agent on its own labeled bugs, or all agents together (default)",
    )
    parser.add_argument(
        "--provider", nargs="+", help="providers to compare, e.g. none gemini (default: .env)"
    )
    parser.add_argument(
        "--tolerance", type=int, default=3, help="lines a finding may be off by (default 3)"
    )
    parser.add_argument(
        "--min-confidence", type=float, default=0.0, help="ignore findings below this confidence"
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING)
    result = asyncio.run(
        evaluate(args.agent, args.provider or [None], args.tolerance, args.min_confidence)
    )
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d-%H%M%S")
    saved = RESULTS / f"{stamp}_{result['git_sha']}.json"
    saved.write_text(json.dumps(result, indent=1) + "\n")
    print(table([(saved.stem, result, run) for run in result["runs"]]))
    print(f"\nSaved {saved.relative_to(EVAL_DIR.parent)}; report: {write_report()}")


if __name__ == "__main__":
    main()
