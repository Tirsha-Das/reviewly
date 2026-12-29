import asyncio
import json

from openai import OpenAIError

from reviewly.agents import performance, style
from reviewly.diff import parse_pr_files

PATCH = "@@ -0,0 +1,3 @@\n+async def f(ids):\n+    for i in ids:\n+        requests.get(i)"
DIFFS = parse_pr_files([{"filename": "app.py", "status": "added", "patch": PATCH}])
REPLY = json.dumps(
    {
        "findings": [
            {
                "file": "app.py",
                "line_start": 3,
                "line_end": 3,
                "severity": "medium",
                "category": "blocking-io-in-async",
                "title": "Blocking HTTP call in async code",
                "explanation": "requests.get blocks the event loop",
                "suggested_fix": "use httpx.AsyncClient",
                "confidence": 0.8,
            }
        ]
    }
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


def test_performance_agent_tags_its_findings() -> None:
    llm = FakeLLM(REPLY)
    [finding] = asyncio.run(performance.review(DIFFS, llm))
    assert finding.agent == "performance"
    assert "    3 +        requests.get(i)" in llm.prompt


def test_style_agent_sees_repo_rules() -> None:
    llm = FakeLLM(REPLY)
    [finding] = asyncio.run(style.review(DIFFS, llm, ["Use httpx, never requests"]))
    assert finding.agent == "style"
    assert "- Use httpx, never requests" in llm.prompt


def test_llm_agents_find_nothing_without_a_working_llm() -> None:
    assert asyncio.run(performance.review(DIFFS, None)) == []
    assert asyncio.run(style.review(DIFFS, None, [])) == []
    assert asyncio.run(performance.review(DIFFS, FakeLLM(OpenAIError("429")))) == []
    assert asyncio.run(style.review(DIFFS, FakeLLM("not json"), [])) == []
