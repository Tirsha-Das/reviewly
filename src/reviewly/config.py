"""Settings loaded from environment variables (or a local .env file).

Secrets live outside the code so they never end up in Git.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    github_app_id: str
    github_private_key_path: Path
    github_webhook_secret: SecretStr
    github_api_url: str = "https://api.github.com"

    def private_key(self) -> str:
        return self.github_private_key_path.read_text()


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
