"""Phase 0: talk to a free LLM and get back JSON that matches a schema.

Run it with:  python scripts/hello_llm.py

Settings come from the environment (or from .env, after
`export $(cat .env | xargs)`):
    LLM_PROVIDER   gemini (default), groq or ollama
    LLM_API_KEY    your key for that provider (not needed for ollama)
    LLM_MODEL      optional, overrides the provider's default model
    LLM_BASE_URL   optional, any other OpenAI-compatible endpoint

All three providers speak the OpenAI API, so one client talks to each of them.

Why this matters for Reviewly: every reviewer agent will return its findings as
structured JSON (a `Finding` schema in Phase 2). Here we practise the same trick
on a tiny example, so the pattern is familiar before it carries real weight.
"""

import os
from typing import Literal

from openai import OpenAI
from pydantic import BaseModel, Field

# provider: (OpenAI-compatible base URL, default model)
# shortcut: the provider table lives in this script, move it to reviewly/llm.py in Phase 2.
PROVIDERS = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-3.8-flash"),
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-120b"),
    "ollama": ("http://localhost:11434/v1", "llama3.2"),
}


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
    provider = os.environ.get("LLM_PROVIDER", "gemini")
    if provider not in PROVIDERS:
        raise SystemExit(f"Unknown LLM_PROVIDER {provider!r}; pick one of {', '.join(PROVIDERS)}")
    base_url, model = PROVIDERS[provider]
    client = OpenAI(
        base_url=os.environ.get("LLM_BASE_URL", base_url),
        # ollama ignores the key, but the client refuses an empty one
        api_key=os.environ.get("LLM_API_KEY", "ollama"),
    )
    return client, os.environ.get("LLM_MODEL", model)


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
