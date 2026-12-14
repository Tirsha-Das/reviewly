"""The Performance agent: the LLM looks for code that gets slow as data or traffic grows."""

from reviewly.agents.base import REPLY_FORMAT, ask_agent, diff_sections
from reviewly.diff import FileDiff
from reviewly.findings import Finding
from reviewly.llm import LLM

AGENT = "performance"

SYSTEM_PROMPT = f"""You are the performance reviewer of Reviewly, a code review bot for GitHub PRs.

Review only the ADDED lines (marked "+") of the diff. Report code that will be measurably slow
or wasteful as data or traffic grows:
- N+1 queries: a database or API call inside a loop over query results
- nested loops over large or unbounded data where a dict/set lookup would do
- blocking I/O (requests, time.sleep, open, sync DB drivers) inside async functions
- repeated expensive work that could be cached or hoisted out of a loop
- loading a whole table, file or response into memory when streaming or paging would do
- database migrations that lock or rewrite a large table, or add a column queried without an index
Do not report security, style, micro-optimisations, or issues in unchanged code.
Only report what you can point at in the diff; lower your confidence when the data size is unknown.

The number at the start of each diff line is its line number in the new file. Use it for
line_start and line_end.

{REPLY_FORMAT}"""


async def review(diffs: list[FileDiff], llm: LLM | None) -> list[Finding]:
    """Performance findings for the PR. No LLM, or a failed call, means no findings."""
    if llm is None or not diffs:
        return []
    return await ask_agent(llm, SYSTEM_PROMPT, diff_sections(diffs), AGENT) or []
