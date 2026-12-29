import asyncio
import json
from types import SimpleNamespace

import pytest

from reviewly.config import LLMSettings
from reviewly.llm import (
    LLM,
    BudgetExceeded,
    Usage,
    ask_for_findings,
    extract_json,
    make_llm,
    parse_findings,
    pr_usage,
)

GOOD = {
    "file": "app.py",
    "line_start": 3,
    "line_end": 3,
    "severity": "high",
    "category": "sql-injection",
    "title": "SQL injection",
    "explanation": "f-string in SQL",
    "suggested_fix": None,
    "confidence": 0.9,
}


class FakeLLM:
    """Returns canned replies in order and records the conversation it was sent."""

    def __init__(self, *replies: str) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    async def complete(self, messages: list[dict], agent: str = "") -> str:
        self.calls.append(list(messages))
        return self.replies.pop(0)


def ask(llm: FakeLLM):
    return asyncio.run(ask_for_findings(llm, "system", "user", "security"))  # type: ignore[arg-type]


def test_provider_table_picks_url_and_model() -> None:
    llm = make_llm(LLMSettings(llm_provider="groq", llm_api_key="k"))
    assert llm is not None
    assert str(llm.client.base_url).startswith("https://api.groq.com/openai/v1")
    assert llm.model == "openai/gpt-oss-120b"


def test_env_overrides_model_and_url() -> None:
    llm = make_llm(
        LLMSettings(llm_provider="custom", llm_base_url="http://x.test/v1", llm_model="m")
    )
    assert llm is not None and llm.model == "m"


def test_none_provider_means_no_llm() -> None:
    assert make_llm(LLMSettings(llm_provider="none")) is None


def test_unknown_provider_is_rejected() -> None:
    with pytest.raises(ValueError, match="Unknown LLM_PROVIDER"):
        make_llm(LLMSettings(llm_provider="nope"))


def test_extract_json_strips_code_fences() -> None:
    assert extract_json('Sure!\n```json\n{"findings": []}\n```') == {"findings": []}


def test_agent_name_comes_from_us_not_the_model() -> None:
    reply = json.dumps({"findings": [{**GOOD, "agent": "x"}]})
    findings, errors = parse_findings(reply, "security")
    assert errors == []
    assert findings is not None and findings[0].agent == "security"


def test_valid_reply_needs_one_call() -> None:
    llm = FakeLLM(json.dumps({"findings": [GOOD]}))
    assert len(ask(llm)) == 1
    assert len(llm.calls) == 1


def test_retries_once_with_the_errors() -> None:
    llm = FakeLLM("not json at all", json.dumps({"findings": [GOOD]}))
    assert len(ask(llm)) == 1
    assert "did not match the schema" in llm.calls[1][-1]["content"]


def test_drops_invalid_items_after_retry() -> None:
    bad = {**GOOD, "severity": "apocalyptic"}
    llm = FakeLLM(*[json.dumps({"findings": [GOOD, bad]})] * 2)
    findings = ask(llm)
    assert findings is not None and len(findings) == 1
    assert len(llm.calls) == 2


def test_gives_up_with_none_when_never_json() -> None:
    assert ask(FakeLLM("nope", "still nope")) is None


class FakeCompletions:
    """Stands in for client.chat.completions: replies "ok" and reports fixed token usage."""

    def __init__(self) -> None:
        self.calls = 0

    async def create(self, **kwargs):
        self.calls += 1
        return SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=100, completion_tokens=50),
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
        )


def priced_llm() -> tuple[LLM, FakeCompletions]:
    completions = FakeCompletions()
    client = SimpleNamespace(chat=SimpleNamespace(completions=completions))
    return LLM(client=client, model="m", input_price=2.0, output_price=10.0), completions


def test_usage_adds_up_and_budget_stops_calls(caplog) -> None:
    llm, completions = priced_llm()

    async def go() -> Usage:
        usage = Usage(max_tokens=300)
        pr_usage.set(usage)
        await llm.complete([{"role": "user", "content": "hi"}], "security")
        await llm.complete([{"role": "user", "content": "hi"}], "style")
        with pytest.raises(BudgetExceeded):  # 300 tokens used: the third call never happens
            await llm.complete([{"role": "user", "content": "hi"}], "style")
        return usage

    with caplog.at_level("INFO", logger="reviewly.llm"):
        usage = asyncio.run(go())
    assert (usage.prompt_tokens, usage.completion_tokens, usage.calls) == (200, 100, 2)
    assert usage.cost_usd == pytest.approx(2 * (100 * 2.0 + 50 * 10.0) / 1_000_000)
    assert completions.calls == 2
    trace = caplog.records[0]
    assert (trace.agent, trace.model, trace.prompt_tokens, trace.prompt_chars) == (
        "security",
        "m",
        100,
        2,
    )


def test_no_budget_outside_a_job() -> None:
    llm, completions = priced_llm()
    for _ in range(3):
        asyncio.run(llm.complete([{"role": "user", "content": "hi"}]))
    assert completions.calls == 3 and llm.prompt_tokens == 300
