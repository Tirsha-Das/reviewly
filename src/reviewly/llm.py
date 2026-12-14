"""One client for every LLM provider.

Gemini, Groq, Ollama and Claude all offer an OpenAI-compatible endpoint, so one
`openai` client works for all of them. The provider is picked in .env, never in code.
"""

import json
import logging
import re
from dataclasses import dataclass

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletionMessage
from pydantic import ValidationError

from reviewly.config import LLMSettings
from reviewly.findings import Finding

log = logging.getLogger(__name__)

# provider -> (OpenAI-compatible base URL, default model). Add a provider by adding a row.
PROVIDERS: dict[str, tuple[str, str]] = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "gemini-3.8-flash"),
    "groq": ("https://api.groq.com/openai/v1", "openai/gpt-oss-120b"),
    "ollama": ("http://localhost:11434/v1", "llama3.2"),
    "claude": ("https://api.anthropic.com/v1/", "claude-opus-5-5"),
}
# The SDK already waits and retries on 429 (honouring Retry-After) and 5xx, with backoff.
# Free tiers rate-limit often, so allow more attempts than the default 2.
MAX_RETRIES = 6


@dataclass
class LLM:
    """An OpenAI-compatible async client, the model to use, and the tokens it has used so far."""

    client: AsyncOpenAI
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0

    async def respond(
        self, messages: list[dict], tools: list[dict] | None = None
    ) -> ChatCompletionMessage:
        """Send chat messages (and tools the model may call), add the token usage to the totals,
        and return the model's message, which holds text and/or tool calls.

        Usage is skipped if the provider doesn't report it.
        """
        response = await self.client.chat.completions.create(
            model=self.model,
            messages=messages,  # type: ignore[arg-type]
            **({"tools": tools} if tools else {}),  # type: ignore[arg-type]
        )
        if response.usage:
            self.prompt_tokens += response.usage.prompt_tokens
            self.completion_tokens += response.usage.completion_tokens
        return response.choices[0].message

    async def complete(self, messages: list[dict]) -> str:
        """Send chat messages and return the reply text, or "" if the model sent none."""
        return (await self.respond(messages)).content or ""


def resolve_provider(settings: LLMSettings) -> tuple[str, str, str] | None:
    """(base_url, model, api_key) for the configured provider, or None for LLM_PROVIDER=none.

    LLM_BASE_URL and LLM_MODEL override the provider's defaults.
    Raises ValueError for an unknown provider without both overrides.
    """
    provider = settings.llm_provider.lower()
    if provider == "none":
        return None
    default_url, default_model = PROVIDERS.get(provider, ("", ""))
    base_url = settings.llm_base_url or default_url
    model = settings.llm_model or default_model
    if not base_url or not model:
        raise ValueError(
            f"Unknown LLM_PROVIDER {provider!r}: use one of {sorted(PROVIDERS)} or 'none', "
            "or set both LLM_BASE_URL and LLM_MODEL"
        )
    # Ollama needs no key, but the client insists on a non-empty one.
    key = settings.llm_api_key.get_secret_value() if settings.llm_api_key else "not-needed"
    return base_url, model, key


def make_llm(settings: LLMSettings) -> LLM | None:
    """The configured LLM, or None when LLM_PROVIDER=none (static tools only)."""
    resolved = resolve_provider(settings)
    if resolved is None:
        return None
    base_url, model, key = resolved
    client = AsyncOpenAI(base_url=base_url, api_key=key, max_retries=MAX_RETRIES)
    return LLM(client=client, model=model)


def extract_json(text: str) -> dict:
    """The JSON object in a model reply, tolerating ```json fences or a sentence around it."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("no JSON object found")
    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("top level is not a JSON object")
    return data


def parse_findings(text: str, agent: str) -> tuple[list[Finding] | None, list[str]]:
    """Valid findings plus one error per invalid item. findings is None if the reply isn't JSON."""
    try:
        items = extract_json(text).get("findings")
    except ValueError as exc:  # json.JSONDecodeError is a ValueError too
        return None, [f"reply is not a JSON object: {exc}"]
    if not isinstance(items, list):
        return None, ['missing "findings" list']

    findings, errors = [], []
    for i, item in enumerate(items):
        try:
            # The agent name comes from us, not the model.
            findings.append(Finding.model_validate({**item, "agent": agent}))
        except (ValidationError, TypeError) as exc:
            errors.append(f"findings[{i}]: {exc}")
    return findings, errors


async def ask_for_findings(llm: LLM, system: str, user: str, agent: str) -> list[Finding] | None:
    """Ask for findings as JSON. Retry once on invalid output, then drop what is still invalid.

    Returns None if the model never produced usable JSON, so the caller can fall back.
    """
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    findings: list[Finding] | None = None
    for attempt in range(2):
        text = await llm.complete(messages)
        findings, errors = parse_findings(text, agent)
        if not errors:
            return findings
        if attempt == 0:
            messages += [
                {"role": "assistant", "content": text},
                {
                    "role": "user",
                    "content": "Your reply did not match the schema:\n"
                    + "\n".join(errors[:10])
                    + "\nReply again with only the corrected JSON object.",
                },
            ]
    log.warning("Dropping invalid LLM output after retry: %s", errors)
    return findings
