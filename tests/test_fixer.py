import asyncio
import json

import httpx
import openai
from openai.types.chat import ChatCompletionMessage
from openai.types.chat.chat_completion_message_function_tool_call import (
    ChatCompletionMessageFunctionToolCall,
    Function,
)

from reviewly.agents import fixer
from reviewly.agents.fixer import is_test_file, newly_failing, verified
from reviewly.findings import Finding
from reviewly.sandbox.runner import TestRun

FINDING = Finding(
    agent="security",
    file="app.py",
    line_start=2,
    line_end=2,
    severity="critical",
    category="sql-injection",
    title="SQL injection",
    explanation="user_id goes into SQL",
    confidence=0.9,
)
BAD = 'def get(c, uid):\n    c.execute(f"SELECT * FROM u WHERE id={uid}")\n'
GOOD = 'def get(c, uid):\n    c.execute("SELECT * FROM u WHERE id=%s", (uid,))\n'
PASS = TestRun(0, [], "3 passed in 0.1s")


def call(name: str, **args) -> ChatCompletionMessage:
    """A model reply that calls one tool."""
    tool = ChatCompletionMessageFunctionToolCall(
        id=f"call_{name}", type="function", function=Function(name=name, arguments=json.dumps(args))
    )
    return ChatCompletionMessage(role="assistant", tool_calls=[tool])


class FakeLLM:
    """Replays canned replies and records every conversation it was sent."""

    model = "fake-model"

    def __init__(self, *replies) -> None:
        self.replies = list(replies)
        self.calls: list[list[dict]] = []

    async def respond(self, messages: list[dict], tools=None, agent="") -> ChatCompletionMessage:
        self.calls.append(list(messages))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def sandbox(monkeypatch, *runs: TestRun) -> list[TestRun]:
    """Make the sandbox return these runs in order (the first one is the baseline)."""
    queue = list(runs)

    async def fake(repo, timeout):
        return queue.pop(0)

    monkeypatch.setattr(fixer, "_run_tests", fake)
    return queue


def run_fix(tmp_path, llm):
    (tmp_path / "app.py").write_text(BAD)
    return asyncio.run(fixer.fix(FINDING, tmp_path, llm, timeout=60))


def test_verified_fix(tmp_path, monkeypatch) -> None:
    sandbox(monkeypatch, PASS, PASS)
    llm = FakeLLM(call("write_file", path="app.py", content=GOOD), call("run_tests"))
    result = run_fix(tmp_path, llm)
    assert result.fixed and result.attempts == 1 and result.changed == ["app.py"]
    assert (tmp_path / "app.py").read_text() == GOOD
    assert "id={uid}" in llm.calls[0][1]["content"]  # the model saw the file with the bug


def test_tests_and_paths_outside_repo_cannot_be_written(tmp_path, monkeypatch) -> None:
    sandbox(monkeypatch, PASS)
    llm = FakeLLM(
        call("write_file", path="tests/test_app.py", content=""),
        call("write_file", path="../evil.py", content=""),
        ChatCompletionMessage(role="assistant", content="I give up"),
    )
    result = run_fix(tmp_path, llm)
    assert not result.fixed and result.reason == "the model gave up: I give up"
    outputs = [m["content"] for m in llm.calls[-1] if m["role"] == "tool"]
    assert "can't be changed" in outputs[0]
    assert "escapes the repository" in outputs[1]
    assert not (tmp_path.parent / "evil.py").exists()


def test_running_tests_before_any_change_costs_no_attempt(tmp_path, monkeypatch) -> None:
    sandbox(monkeypatch, PASS, PASS)
    llm = FakeLLM(
        call("run_tests"), call("write_file", path="app.py", content=GOOD), call("run_tests")
    )
    result = run_fix(tmp_path, llm)
    assert result.fixed and result.attempts == 1


def test_gives_up_after_three_failed_runs(tmp_path, monkeypatch) -> None:
    broken = TestRun(1, ["tests/test_app.py::test_get"], "1 failed in 0.1s")
    sandbox(monkeypatch, PASS, broken, broken, broken)
    llm = FakeLLM(
        call("write_file", path="app.py", content="oops"),
        *[call("run_tests")] * 3,
    )
    result = run_fix(tmp_path, llm)
    assert not result.fixed and result.attempts == 3
    assert "still fail after 3 attempts" in result.reason
    assert "tests/test_app.py::test_get" in result.reason


def test_model_without_tool_support_is_skipped_with_a_reason(tmp_path, monkeypatch) -> None:
    sandbox(monkeypatch, PASS)
    request = httpx.Request("POST", "http://x.test")
    error = openai.BadRequestError(
        "tools not supported", response=httpx.Response(400, request=request), body=None
    )
    result = run_fix(tmp_path, FakeLLM(error))
    assert "fake-model rejected tool calling" in result.reason


def test_broken_baseline_stops_before_the_llm(tmp_path, monkeypatch) -> None:
    sandbox(monkeypatch, TestRun(2, [], "1 error in 0.1s"))
    llm = FakeLLM()
    result = run_fix(tmp_path, llm)
    assert "can't run on this branch (1 error in 0.1s)" in result.reason
    assert llm.calls == []


def test_tests_that_already_failed_are_not_blamed() -> None:
    before = TestRun(1, ["t::old"], "")
    assert verified(before, TestRun(1, ["t::old"], ""))
    assert not verified(before, TestRun(1, ["t::old", "t::new"], ""))
    assert newly_failing(before, TestRun(1, ["t::new"], "")) == ["t::new"]
    assert not verified(PASS, TestRun(1, ["t::old"], ""))  # was green, must stay green
    assert not verified(PASS, TestRun(0, [], "", timed_out=True))
    assert not verified(PASS, TestRun(5, [], "no tests ran"))


def test_is_test_file() -> None:
    assert all(map(is_test_file, ["tests/a.py", "pkg/test_a.py", "a_test.py", "conftest.py"]))
    assert not any(map(is_test_file, ["app.py", "testing_utils.py", "src/contest.py"]))
