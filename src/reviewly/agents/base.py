"""What every LLM reviewer agent shares: the numbered diff it reads and the guarded LLM call."""

import logging

from openai import OpenAIError

from reviewly.diff import FileDiff, numbered_patch
from reviewly.findings import Finding
from reviewly.llm import LLM, ask_for_findings

log = logging.getLogger(__name__)

# The reply format every reviewer prompt ends with; parse_findings validates it.
REPLY_FORMAT = """Reply with only a JSON object, no prose:
{"findings": [{"file": "path/in/repo.py", "line_start": 12, "line_end": 12,
  "severity": "critical|high|medium|low|info", "category": "short-kebab-case",
  "title": "short title", "explanation": "why it is a problem",
  "suggested_fix": "how to fix it, or null", "confidence": 0.0-1.0}]}
Reply {"findings": []} if there is nothing to report."""


def diff_sections(diffs: list[FileDiff]) -> str:
    """Each changed file as a Markdown section: its added line ranges and its numbered diff."""
    parts = []
    for d in diffs:
        ranges = ", ".join(f"{a}-{b}" if a != b else str(a) for a, b in d.changed_ranges())
        diff = numbered_patch(d.patch)
        parts.append(f"### {d.path}\nAdded lines: {ranges or 'none'}\n```diff\n{diff}\n```")
    return "\n\n".join(parts)


async def ask_agent(llm: LLM, system: str, user: str, agent: str) -> list[Finding] | None:
    """The agent's findings from the LLM, or None if the call failed or never gave usable JSON.

    The error is logged here, so each agent only decides what to fall back to.
    """
    try:
        findings = await ask_for_findings(llm, system, user, agent)
    except OpenAIError:
        log.exception("%s agent: LLM call failed", agent)
        return None
    if findings is None:
        log.warning("%s agent: LLM never returned usable JSON", agent)
    return findings
