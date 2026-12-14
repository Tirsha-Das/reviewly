"""The Fixer agent: turn one finding into a patch that is proven by the repo's own tests.

The LLM works in a loop with three tools: read_file, write_file and run_tests. Plain code
keeps the rules, not the model:

- the tests run once *before* any change (the baseline), so tests that already fail are
  never blamed on the fix;
- a fix is verified only if no test that passed before fails now, and everything passes
  when the baseline passed;
- at most MAX_ATTEMPTS test runs; the model may not edit tests, .git or paths outside the repo.
"""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from openai import BadRequestError, OpenAIError

from reviewly.findings import Finding
from reviewly.llm import LLM
from reviewly.paths import inside
from reviewly.sandbox.runner import SandboxError, TestRun, run_tests

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
MAX_TURNS = 20  # model replies in one fix; stops a model that reads and writes forever
TOOL_OUTPUT_LIMIT = 2000  # characters of test output sent back to the model

SYSTEM_PROMPT = """You are the fixer of Reviewly, a code review bot for GitHub pull requests.

You get one problem a reviewer found and the file it is in. Change the code so the problem
is gone and everything else behaves the same. Make the smallest change that does it.

Tools:
- read_file(path): read a file of the repository.
- write_file(path, content): replace a file's whole content. Tests can't be changed.
- run_tests(): run the repository's tests in a sandbox. You have 3 runs.

Call run_tests after your change. When the tests pass you are done. If they fail, read the
output, fix your change and run them again. If you can't fix the problem, reply with one
sentence saying why, without calling a tool."""

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Read a file of the repository.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string", "description": "e.g. app/users.py"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Replace a file's whole content. Test files can't be written.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_tests",
            "description": "Run the repository's tests in the sandbox and get the result.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]


@dataclass
class FixResult:
    """What happened to one finding: fixed or not, why, and the test runs that prove it."""

    finding: Finding
    fixed: bool = False
    reason: str = ""
    baseline: TestRun | None = None
    final: TestRun | None = None  # the last test run after a change
    attempts: int = 0  # test runs the model asked for
    changed: list[str] = field(default_factory=list)  # files the model wrote


def is_test_file(path: str) -> bool:
    """True for files a fix must not touch: tests, conftest.py and anything under tests/."""
    p = PurePosixPath(path)
    return (
        p.name == "conftest.py"
        or p.name.startswith("test_")
        or p.stem.endswith("_test")
        or bool({"test", "tests"} & set(p.parts[:-1]))
    )


def newly_failing(baseline: TestRun, after: TestRun) -> list[str]:
    """Tests that fail now but didn't fail in the baseline run."""
    return [t for t in after.failed if t not in set(baseline.failed)]


def verified(baseline: TestRun, after: TestRun) -> bool:
    """True if the fix broke nothing: tests ran to the end and no new test fails.

    If the baseline passed, every test must pass. If it already had failures (exit code 1),
    those may keep failing: they aren't the fix's fault.
    """
    if after.timed_out or after.exit_code not in (0, 1) or newly_failing(baseline, after):
        return False
    return after.exit_code == 0 or baseline.exit_code == 1


def numbered(text: str) -> str:
    """Text with line numbers in front, so the model can match the finding's lines."""
    return "\n".join(f"{n:>5} {line}" for n, line in enumerate(text.splitlines(), 1))


def first_message(finding: Finding, source: str) -> str:
    """The user message: the finding as JSON and the file it points at."""
    return (
        "Fix this finding:\n"
        + finding.model_dump_json(indent=1)
        + f"\n\n### {finding.file}\n```\n{numbered(source)}\n```"
    )


async def _run_tests(repo: Path, timeout: int) -> TestRun:
    """run_tests in a worker thread, so the event loop keeps serving webhooks meanwhile."""
    return await asyncio.to_thread(run_tests, repo, timeout)


def _read(repo: Path, args: dict) -> str:
    """The read_file tool: a file's content, or an error the model can act on."""
    path = inside(repo, args["path"])
    if not path.is_file():
        return f"Error: {args['path']} does not exist."
    return path.read_text()


def _write(repo: Path, args: dict, result: FixResult) -> str:
    """The write_file tool. Refuses tests and .git, so a fix can't pass by changing the checks."""
    rel = args["path"]
    path = inside(repo, rel)
    rel = path.relative_to(repo.resolve()).as_posix()
    if rel.split("/")[0] == ".git" or is_test_file(rel):
        return f"Error: {rel} can't be changed. Fix the code, not the tests."
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(args["content"])
    if rel not in result.changed:
        result.changed.append(rel)
    return f"Wrote {rel}."


async def _test(repo: Path, result: FixResult, timeout: int) -> str:
    """The run_tests tool. Sets result.fixed when verified, or the reason after the last try."""
    if not result.changed:
        return "You haven't changed any file yet. Fix the code with write_file first."
    assert result.baseline is not None  # fix() runs the baseline before the loop
    result.attempts += 1
    after = result.final = await _run_tests(repo, timeout)
    if verified(result.baseline, after):
        result.fixed = True
        return f"Tests pass: {after.summary}."
    broken = newly_failing(result.baseline, after) or after.failed
    if result.attempts >= MAX_ATTEMPTS:
        result.reason = f"the tests still fail after {MAX_ATTEMPTS} attempts ({after.summary})" + (
            f": {', '.join(broken[:5])}" if broken else ""
        )
    message = f"Tests failed ({after.summary})."
    if broken:
        message += " Failing because of your change: " + ", ".join(broken[:20]) + "."
    if result.baseline.failed:
        message += " Already failing before your change: " + ", ".join(result.baseline.failed[:20])
    return message + f"\n\nOutput (end):\n{after.output[-TOOL_OUTPUT_LIMIT:]}"


async def _call_tool(name: str, raw_args: str, repo: Path, result: FixResult, timeout: int) -> str:
    """Run the tool the model asked for and return the text it gets back.

    Bad arguments or paths come back as an error message, so the model can correct itself.
    """
    try:
        args = json.loads(raw_args or "{}")
        if name == "read_file":
            return _read(repo, args)
        if name == "write_file":
            return _write(repo, args, result)
        if name == "run_tests":
            return await _test(repo, result, timeout)
        return f"Error: unknown tool {name}."
    except (ValueError, KeyError, TypeError, OSError) as exc:  # JSONDecodeError is a ValueError
        return f"Error: {exc}"


async def fix(finding: Finding, repo: Path, llm: LLM, timeout: int) -> FixResult:
    """Try to fix finding in the checkout at repo. The files are changed in place.

    Args:
        finding: the problem to fix; its file must exist in repo.
        repo: a checkout of the PR branch, without the fix.
        llm: a model that supports tool calling.
        timeout: wall-clock limit in seconds for each test run.

    Returns a FixResult: fixed=True only when the change passed the verification rules.
    """
    result = FixResult(finding=finding)
    try:
        source = inside(repo, finding.file).read_text()
        result.baseline = await _run_tests(repo, timeout)
    except (ValueError, OSError, SandboxError) as exc:
        result.reason = f"the sandbox could not run: {exc}"
        return result
    if result.baseline.timed_out or result.baseline.exit_code not in (0, 1):
        result.reason = f"the tests can't run on this branch ({result.baseline.summary})"
        return result

    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": first_message(finding, source)},
    ]
    for turn in range(MAX_TURNS):
        try:
            reply = await llm.respond(messages, TOOLS)
        except BadRequestError as exc:
            # A model without tool support rejects the `tools` field on the first call.
            if turn == 0:
                result.reason = f"the model {llm.model} rejected tool calling: {exc.message}"
            else:
                result.reason = f"the LLM call failed: {exc.message}"
            return result
        except OpenAIError as exc:
            result.reason = f"the LLM call failed: {exc}"
            return result
        # Keep every field (e.g. Gemini's thought signatures): providers need them sent back.
        messages.append(reply.model_dump(exclude_none=True))
        if not reply.tool_calls:
            result.reason = f"the model gave up: {reply.content or 'no reason given'}"
            return result
        for call in reply.tool_calls:
            if call.type != "function":
                output = "Error: only function tools are available."
            else:
                fn = call.function
                output = await _call_tool(fn.name, fn.arguments, repo, result, timeout)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": output})
            if result.fixed or result.reason:
                return result
    result.reason = f"no verified fix after {MAX_TURNS} model turns"
    return result
