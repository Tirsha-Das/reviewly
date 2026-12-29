"""Cheap, reliable scanners that run before the LLM: Semgrep, Bandit and gitleaks.

Each tool is optional. If it isn't installed, it is skipped with a log line, so the
review still works with whatever is available. Each one only *reads* the files;
none of them runs the PR's code.
"""

import json
import logging
import os
import re
import shutil
import subprocess  # noqa: S404  # fixed argument lists, never a shell
from collections.abc import Callable
from pathlib import Path

from reviewly.findings import Finding

log = logging.getLogger(__name__)

TOOL_TIMEOUT_SECONDS = 300
AGENT = "security"


def _norm(path: str) -> str:
    """Tools print './app/x.py' or 'app/x.py'; GitHub uses 'app/x.py'."""
    return os.path.normpath(path).replace(os.sep, "/")


def parse_bandit(output: str) -> list[Finding]:
    """Findings from Bandit's JSON report, with hardcoded passwords redacted."""
    severity = {"HIGH": "high", "MEDIUM": "medium", "LOW": "low"}
    confidence = {"HIGH": 0.9, "MEDIUM": 0.6, "LOW": 0.3}
    findings = []
    for r in json.loads(output).get("results", []):
        text = r["issue_text"]
        if r["test_id"] in {"B105", "B106", "B107"}:  # hardcoded-password checks quote the secret
            text = re.sub(r"'[^']*'", "'<redacted>'", text)
        lines = r.get("line_range") or [r["line_number"]]
        findings.append(
            Finding(
                agent=AGENT,
                file=_norm(r["filename"]),
                line_start=min(lines),
                line_end=max(lines),
                severity=severity.get(r["issue_severity"], "low"),  # type: ignore[arg-type]
                category=r["test_name"].replace("_", "-"),
                title=f"Bandit {r['test_id']}: {r['test_name'].replace('_', ' ')}",
                explanation=text,
                confidence=confidence.get(r["issue_confidence"], 0.5),
            )
        )
    return findings


def parse_semgrep(output: str) -> list[Finding]:
    """Findings from Semgrep's JSON report."""
    severity = {"ERROR": "high", "WARNING": "medium", "INFO": "low"}
    findings = []
    for r in json.loads(output).get("results", []):
        rule = r["check_id"].rsplit(".", 1)[-1]
        findings.append(
            Finding(
                agent=AGENT,
                file=_norm(r["path"]),
                line_start=r["start"]["line"],
                line_end=r["end"]["line"],
                severity=severity.get(r["extra"].get("severity", ""), "medium"),  # type: ignore[arg-type]
                category=rule,
                title=f"Semgrep: {rule.replace('-', ' ')}",
                explanation=r["extra"].get("message", ""),
                confidence=0.7,
            )
        )
    return findings


def parse_gitleaks(output: str) -> list[Finding]:
    """Critical hardcoded-secret findings from gitleaks' JSON report."""
    # Never copy Match/Secret into a finding: comments on a PR can be public.
    return [
        Finding(
            agent=AGENT,
            file=_norm(r["File"]),
            line_start=r["StartLine"],
            line_end=r["EndLine"],
            severity="critical",
            category="hardcoded-secret",
            title=f"Possible secret committed ({r['RuleID']})",
            explanation=r["Description"],
            suggested_fix="Remove the secret from the code, rotate it, and load it from an "
            "environment variable or a secret manager.",
            confidence=0.8,
        )
        for r in json.loads(output)  # a clean scan prints []; no output means gitleaks failed
    ]


# (executable, command run inside the scanned folder, parser for its stdout)
TOOLS: list[tuple[str, list[str], Callable[[str], list[Finding]]]] = [
    (
        "semgrep",
        [
            "semgrep",
            "scan",
            "--config",
            "p/security-audit",
            "--json",
            "--quiet",
            "--metrics",
            "off",
            ".",
        ],
        parse_semgrep,
    ),
    # B101 (assert used) only flagged tests in the eval: 4 of 5 findings, all false alarms.
    ("bandit", ["bandit", "-r", ".", "-f", "json", "-q", "--skip", "B101"], parse_bandit),
    (
        "gitleaks",
        [
            "gitleaks",
            "dir",
            ".",
            "--report-format",
            "json",
            "--report-path",
            "-",
            "--no-banner",
            "--redact",
            "--exit-code",
            "0",
        ],
        parse_gitleaks,
    ),
]


def run_static_tools(root: Path) -> list[Finding]:
    """Run every installed scanner on the files under root and collect their findings."""
    findings: list[Finding] = []
    for name, command, parse in TOOLS:
        if shutil.which(name) is None:
            log.info("%s is not installed; skipping it", name)
            continue
        try:
            result = subprocess.run(  # noqa: S603  # fixed command, no shell
                command, cwd=root, capture_output=True, text=True, timeout=TOOL_TIMEOUT_SECONDS
            )
            found = parse(result.stdout)
        except subprocess.TimeoutExpired:
            log.warning("%s timed out after %ss; skipping it", name, TOOL_TIMEOUT_SECONDS)
            continue
        except (ValueError, KeyError, TypeError):  # bad JSON or an unexpected shape
            log.warning("Could not read %s output: %s", name, result.stderr[-500:])
            continue
        log.info("%s found %d issue(s)", name, len(found))
        findings.extend(found)
    return findings
