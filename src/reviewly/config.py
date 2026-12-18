"""Settings loaded from environment variables (or a local .env file).

Secrets live outside the code so they never end up in Git.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class LLMSettings(BaseSettings):
    """Which model to talk to. Kept separate so scripts can use an LLM without GitHub settings."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    llm_provider: str = "gemini"  # gemini | groq | ollama | claude | none
    llm_api_key: SecretStr | None = None
    llm_model: str | None = None  # empty means the provider's default model
    llm_base_url: str | None = None  # empty means the provider's default URL


class Settings(LLMSettings):
    """Everything the app needs: LLM, GitHub App credentials, budgets, Fixer and test agent."""

    github_app_id: str
    github_private_key_path: Path
    github_webhook_secret: SecretStr
    github_api_url: str = "https://api.github.com"

    # Budget limits: bigger PRs are skipped with a polite comment instead of burning LLM quota.
    max_files: int = 50
    max_diff_lines: int = 2000
    # Inline comments go on the top N findings only; the summary table lists them all.
    max_inline_comments: int = 10

    # Fixer: how many of the top findings per PR get a fix attempt. 0 turns the Fixer off.
    # It needs Docker on the machine running Reviewly and an LLM that supports tool calling.
    max_fixes_per_pr: int = 0
    sandbox_timeout_seconds: int = 300  # wall-clock limit for one test run in the sandbox

    # Test-coverage agent: write tests for untested changed code and open them as a PR.
    # Off by default; needs Docker and a tool-calling LLM, like the Fixer.
    write_tests: bool = False

    def private_key(self) -> str:
        """The GitHub App private key (PEM text) read from github_private_key_path."""
        return self.github_private_key_path.read_text()


@lru_cache
def get_settings() -> Settings:
    """Settings loaded once and cached; tests reset it with get_settings.cache_clear()."""
    return Settings()  # type: ignore[call-arg]  # values come from the environment
