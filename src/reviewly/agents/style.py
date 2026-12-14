"""The Style/Architecture agent: the LLM checks readability, structure and the repo's own rules."""

from reviewly.agents.base import REPLY_FORMAT, ask_agent, diff_sections
from reviewly.diff import FileDiff
from reviewly.findings import Finding
from reviewly.llm import LLM

AGENT = "style"

SYSTEM_PROMPT = f"""You are the style and architecture reviewer of Reviewly, a code review bot for
GitHub PRs.

Review only the ADDED lines (marked "+") of the diff. Report problems that make the code hard to
read, change or trust:
- unclear or misleading names
- duplicated logic that already exists elsewhere in the diff
- oversized functions that do several unrelated things
- layer violations, e.g. HTTP or database code inside a pure helper, or a lower layer importing
  a higher one
- breaking any of the repo's own rules, if given (quote the rule in the explanation)
Do not report security or performance problems, formatting a linter would fix, or issues in
unchanged code. Use "low" or "info" severity unless the problem will clearly cause bugs.

The number at the start of each diff line is its line number in the new file. Use it for
line_start and line_end.

{REPLY_FORMAT}"""


def build_prompt(diffs: list[FileDiff], rules: list[str]) -> str:
    """The user message: the numbered diffs, then the repo's rules from .reviewly.yml, if any."""
    prompt = diff_sections(diffs)
    if rules:
        prompt += "\n\n### This repo's rules\n" + "\n".join(f"- {r}" for r in rules)
    return prompt


async def review(diffs: list[FileDiff], llm: LLM | None, rules: list[str]) -> list[Finding]:
    """Style and architecture findings for the PR. No LLM, or a failed call, means no findings."""
    if llm is None or not diffs:
        return []
    return await ask_agent(llm, SYSTEM_PROMPT, build_prompt(diffs, rules), AGENT) or []
