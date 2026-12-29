"""The loop every tool-calling agent shares (Fixer, Tester): the model calls tools until done."""

from collections.abc import Awaitable, Callable

from openai import BadRequestError, OpenAIError

from reviewly.llm import LLM


def function_tool(name: str, description: str, params: dict[str, str] | None = None) -> dict:
    """An OpenAI tool definition whose parameters are all required strings.

    params maps each parameter name to its description, e.g. {"path": "e.g. app/users.py"}.
    """
    properties = {p: {"type": "string", "description": d} for p, d in (params or {}).items()}
    parameters = {"type": "object", "properties": properties, "required": list(properties)}
    return {
        "type": "function",
        "function": {"name": name, "description": description, "parameters": parameters},
    }


async def run_tools(
    llm: LLM,
    messages: list[dict],
    tools: list[dict],
    call_tool: Callable[[str, str], Awaitable[str]],
    done: Callable[[], bool],
    max_turns: int,
    agent: str,
) -> str:
    """Let the model call tools until done() is true, it stops calling tools, or max_turns.

    Args:
        messages: the conversation so far; replies and tool outputs are appended to it.
        call_tool: runs one tool, given its name and raw JSON arguments, and returns its output.
        done: checked after every tool call; the agent's own rules decide when it is finished.
        agent: the agent's name, for the trace of each LLM call.

    Returns "" when done() became true, otherwise the reason the loop stopped.
    """
    for turn in range(max_turns):
        try:
            reply = await llm.respond(messages, tools, agent)
        except BadRequestError as exc:
            # A model without tool support rejects the `tools` field on the first call.
            if turn == 0:
                return f"the model {llm.model} rejected tool calling: {exc.message}"
            return f"the LLM call failed: {exc.message}"
        except OpenAIError as exc:
            return f"the LLM call failed: {exc}"
        # Keep every field (e.g. Gemini's thought signatures): providers need them sent back.
        messages.append(reply.model_dump(exclude_none=True))
        if not reply.tool_calls:
            return f"the model gave up: {reply.content or 'no reason given'}"
        for call in reply.tool_calls:
            if call.type != "function":
                output = "Error: only function tools are available."
            else:
                output = await call_tool(call.function.name, call.function.arguments)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": output})
            if done():
                return ""
    return f"no verified result after {max_turns} model turns"
