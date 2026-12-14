"""Phase 0: talk to a free LLM and get back JSON that matches a schema.

Run it with:  python scripts/hello_llm.py

Settings come from the environment (or from .env, after
`export $(cat .env | xargs)`):
    LLM_PROVIDER   gemini (default), groq, ollama or claude (paid)
    LLM_API_KEY    your key for that provider (not needed for ollama)
    LLM_MODEL      optional, overrides the provider's default model
    LLM_BASE_URL   optional, any other OpenAI-compatible endpoint

All of them speak the OpenAI API, so one client talks to each. The provider table
lives in reviewly/llm.py, shared with the reviewer agents.

Why this matters for Reviewly: every reviewer agent returns its findings as
structured JSON (the `Finding` schema in reviewly/findings.py). Here we practise the same trick
on a tiny example, so the pattern is familiar before it carries real weight.
"""

from typing import Literal

from openai import OpenAI
from pydantic import BaseModel, Field

from reviewly.config import LLMSettings
from reviewly.llm import resolve_provider


class CodeOpinion(BaseModel):
    """The shape we want the model's answer to have. Pydantic checks it for us."""

    verdict: Literal["looks_good", "has_problems"]
    problems: list[str] = Field(description="One short sentence per problem found")
    confidence: float = Field(ge=0.0, le=1.0)


SNIPPET = """
def get_user(cursor, user_id):
    cursor.execute(f"SELECT * FROM users WHERE id={user_id}")
    return cursor.fetchone()
"""


def make_client() -> tuple[OpenAI, str]:
    """Build a client for LLM_PROVIDER and return it with the model name to use."""
    try:
        resolved = resolve_provider(LLMSettings())
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
    if resolved is None:
        raise SystemExit("LLM_PROVIDER=none: there is no LLM to call")
    base_url, model, api_key = resolved
    return OpenAI(base_url=base_url, api_key=api_key), model


def main() -> None:
    """Ask the model to review SNIPPET and print its validated answer."""
    client, model = make_client()
    response = client.chat.completions.parse(
        model=model,
        messages=[
            {
                "role": "user",
                "content": f"Review this Python function briefly:\n```python\n{SNIPPET}\n```",
            }
        ],
        response_format=CodeOpinion,
    )

    message = response.choices[0].message
    if message.refusal:
        print(f"The model declined this request: {message.refusal}")
        return

    opinion = message.parsed  # already validated against the schema
    print(opinion.model_dump_json(indent=2))
    if response.usage:
        print(
            f"\nTokens used: {response.usage.prompt_tokens} in, "
            f"{response.usage.completion_tokens} out"
        )


if __name__ == "__main__":
    main()
