import asyncio
import json

from openai import OpenAIError

from reviewly.agents import security
from reviewly.diff import parse_pr_files
from reviewly.findings import Finding, rank

PATCH = '@@ -0,0 +1,2 @@\n+def f(c, uid):\n+    c.execute(f"SELECT * FROM u WHERE id={uid}")'
DIFFS = parse_pr_files([{"filename": "app.py", "status": "added", "patch": PATCH}])
TOOL_HIT = Finding(
    agent="security",
    file="app.py",
    line_start=2,
    line_end=2,
    severity="medium",
    category="hardcoded-sql-expressions",
    title="Bandit B608",
    explanation="string SQL",
    confidence=0.6,
)


class FakeLLM:
    def __init__(self, reply: str | Exception) -> None:
        self.reply = reply
        self.prompt = ""

    async def complete(self, messages: list[dict], agent: str = "") -> str:
        self.prompt = messages[-1]["content"]
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def run(llm) -> list[Finding]:
    return asyncio.run(security.review(DIFFS, [TOOL_HIT], llm))


def test_without_llm_returns_tool_findings() -> None:
    assert run(None) == [TOOL_HIT]


def test_llm_sees_numbered_diff_and_tool_hits() -> None:
    llm = FakeLLM(json.dumps({"findings": []}))
    assert run(llm) == []  # the LLM may drop a false positive
    assert "    2 +    c.execute" in llm.prompt
    assert "hardcoded-sql-expressions" in llm.prompt


def test_llm_failure_falls_back_to_tools() -> None:
    assert run(FakeLLM(OpenAIError("rate limited after all retries"))) == [TOOL_HIT]


def test_rank_puts_critical_first() -> None:
    critical = TOOL_HIT.model_copy(update={"severity": "critical"})
    assert rank([TOOL_HIT, critical]) == [critical, TOOL_HIT]
