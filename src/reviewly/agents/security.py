"""The Security agent: static tools find candidates; the LLM confirms them and adds misses."""

import json

from reviewly.agents.base import REPLY_FORMAT, ask_agent, diff_sections
from reviewly.diff import FileDiff
from reviewly.findings import Finding
from reviewly.llm import LLM

AGENT = "security"

SYSTEM_PROMPT = f"""You are the security reviewer of Reviewly, a code review bot for GitHub PRs.

Review only the ADDED lines (marked "+") of the diff. Report real, exploitable security problems:
injection (SQL, command, template), XSS, path traversal, SSRF, unsafe deserialization,
broken authentication or access control, weak cryptography, and hardcoded secrets.
Do not report style, performance, or issues in unchanged code.

You are also given findings from static tools (Semgrep, Bandit, gitleaks).
1. Keep each tool finding that is a real problem; drop false positives.
2. Add real problems the tools missed.

The number at the start of each diff line is its line number in the new file. Use it for
line_start and line_end. Never repeat the value of a secret in your answer.

{REPLY_FORMAT}"""


def build_prompt(
    diffs: list[FileDiff], tool_findings: list[Finding], focus: list[str] | None = None
) -> str:
    """The user message: the numbered diffs, the files to check hardest, the tools' findings.

    focus lists files the orchestrator routed as authentication code (high priority).
    """
    parts = [diff_sections(diffs)]
    if focus:
        parts.append(
            "### High priority\nThese files handle authentication, sessions or secrets; "
            "check them hardest: " + ", ".join(focus)
        )
    hits = [f.model_dump(exclude={"agent"}) for f in tool_findings]
    parts.append("### Static tool findings\n" + json.dumps(hits, indent=1))
    return "\n\n".join(parts)


async def review(
    diffs: list[FileDiff],
    tool_findings: list[Finding],
    llm: LLM | None,
    focus: list[str] | None = None,
) -> list[Finding]:
    """Security findings for the PR. Falls back to the tool findings if the LLM is off or fails."""
    if llm is None or not diffs:
        return tool_findings
    findings = await ask_agent(llm, SYSTEM_PROMPT, build_prompt(diffs, tool_findings, focus), AGENT)
    return tool_findings if findings is None else findings
