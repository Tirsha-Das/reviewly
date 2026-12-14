"""The Security agent: static tools find candidates; the LLM confirms them and adds misses."""

import json
import logging

from openai import OpenAIError

from reviewly.diff import FileDiff, numbered_patch
from reviewly.findings import Finding
from reviewly.llm import LLM, ask_for_findings

log = logging.getLogger(__name__)

AGENT = "security"

SYSTEM_PROMPT = """You are the security reviewer of Reviewly, a code review bot for GitHub PRs.

Review only the ADDED lines (marked "+") of the diff. Report real, exploitable security problems:
injection (SQL, command, template), XSS, path traversal, SSRF, unsafe deserialization,
broken authentication or access control, weak cryptography, and hardcoded secrets.
Do not report style, performance, or issues in unchanged code.

You are also given findings from static tools (Semgrep, Bandit, gitleaks).
1. Keep each tool finding that is a real problem; drop false positives.
2. Add real problems the tools missed.

The number at the start of each diff line is its line number in the new file. Use it for
line_start and line_end. Never repeat the value of a secret in your answer.

Reply with only a JSON object, no prose:
{"findings": [{"file": "path/in/repo.py", "line_start": 12, "line_end": 12,
  "severity": "critical|high|medium|low|info", "category": "sql-injection",
  "title": "short title", "explanation": "why it is exploitable",
  "suggested_fix": "how to fix it, or null", "confidence": 0.0-1.0}]}
Reply {"findings": []} if there is nothing to report."""


def build_prompt(diffs: list[FileDiff], tool_findings: list[Finding]) -> str:
    """The user message: each changed file's numbered diff, then the static tools' findings."""
    parts = []
    for d in diffs:
        ranges = ", ".join(f"{a}-{b}" if a != b else str(a) for a, b in d.changed_ranges())
        diff = numbered_patch(d.patch)
        parts.append(f"### {d.path}\nAdded lines: {ranges or 'none'}\n```diff\n{diff}\n```")
    hits = [f.model_dump(exclude={"agent"}) for f in tool_findings]
    parts.append("### Static tool findings\n" + json.dumps(hits, indent=1))
    return "\n\n".join(parts)


async def review(
    diffs: list[FileDiff], tool_findings: list[Finding], llm: LLM | None
) -> list[Finding]:
    """Security findings for the PR. Falls back to the tool findings if the LLM is off or fails."""
    if llm is None or not diffs:
        return tool_findings
    try:
        findings = await ask_for_findings(
            llm, SYSTEM_PROMPT, build_prompt(diffs, tool_findings), AGENT
        )
    except OpenAIError:
        log.exception("LLM call failed; posting static tool findings only")
        return tool_findings
    if findings is None:
        log.warning("LLM never returned usable JSON; posting static tool findings only")
        return tool_findings
    return findings
