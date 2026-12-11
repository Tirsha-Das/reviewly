"""Phase 0: talk to Claude and get back JSON that matches a schema.

Run it with:  python scripts/hello_llm.py

Credentials: set ANTHROPIC_API_KEY in your environment (or in .env and
`export $(cat .env | xargs)`), or sign in once with `ant auth login`.

Why this matters for Reviewly: every reviewer agent will return its findings as
structured JSON (a `Finding` schema in Phase 2). Here we practise the same trick
on a tiny example, so the pattern is familiar before it carries real weight.
"""

from typing import Literal

import anthropic
from pydantic import BaseModel, Field

MODEL = "claude-opus-5-5"


class CodeOpinion(BaseModel):
    """The shape we want Claude's answer to have. Pydantic checks it for us."""

    verdict: Literal["looks_good", "has_problems"]
    problems: list[str] = Field(description="One short sentence per problem found")
    confidence: float = Field(ge=0.0, le=1.0)


SNIPPET = """
def get_user(cursor, user_id):
    cursor.execute(f"SELECT * FROM users WHERE id={user_id}")
    return cursor.fetchone()
"""


def main() -> None:
    client = anthropic.Anthropic()  # reads ANTHROPIC_API_KEY or your `ant auth login` profile
    response = client.messages.parse(
        model=MODEL,
        max_tokens=16000,
        messages=[
            {
                "role": "user",
                "content": f"Review this Python function briefly:\n```python\n{SNIPPET}\n```",
            }
        ],
        output_format=CodeOpinion,
    )

    if response.stop_reason == "refusal":
        print("Claude declined this request.")
        return

    opinion: CodeOpinion = response.parsed_output  # already validated against the schema
    print(opinion.model_dump_json(indent=2))
    print(f"\nTokens used: {response.usage.input_tokens} in, {response.usage.output_tokens} out")


if __name__ == "__main__":
    main()
