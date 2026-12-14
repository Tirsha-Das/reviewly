"""Phase 0: talk to an LLM and get back JSON that matches a schema.

Run it with:  python scripts/hello_llm.py

Set LLM_PROVIDER and LLM_API_KEY in .env (see .env.example). Any provider works:
gemini, groq, ollama or claude. This uses the same client the reviewer agents use.

Why this matters for Reviewly: every reviewer agent returns its findings as JSON that
matches the `Finding` schema. Here we practise the same trick on a tiny example.
"""

import asyncio
from typing import Literal

from pydantic import BaseModel, Field

from reviewly.config import LLMSettings
from reviewly.llm import extract_json, make_llm


class CodeOpinion(BaseModel):
    """The shape we want the answer to have. Pydantic checks it for us."""

    verdict: Literal["looks_good", "has_problems"]
    problems: list[str] = Field(description="One short sentence per problem found")
    confidence: float = Field(ge=0.0, le=1.0)


SNIPPET = """
def get_user(cursor, user_id):
    cursor.execute(f"SELECT * FROM users WHERE id={user_id}")
    return cursor.fetchone()
"""


async def main() -> None:
    llm = make_llm(LLMSettings())
    if llm is None:
        print("LLM_PROVIDER=none: nothing to call.")
        return
    reply = await llm.complete(
        [
            {
                "role": "user",
                "content": f"Review this Python function briefly:\n```python\n{SNIPPET}\n```\n"
                'Reply with only JSON: {"verdict": "looks_good" or "has_problems", '
                '"problems": ["..."], "confidence": 0.0-1.0}',
            }
        ]
    )
    opinion = CodeOpinion.model_validate(extract_json(reply))  # raises if the shape is wrong
    print(f"Model: {llm.model}")
    print(opinion.model_dump_json(indent=2))


if __name__ == "__main__":
    asyncio.run(main())
