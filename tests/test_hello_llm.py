"""Tests for scripts/hello_llm.py's provider settings (no real LLM calls)."""

import importlib.util
from pathlib import Path

import pytest

from reviewly.llm import PROVIDERS

SCRIPT = Path(__file__).parent.parent / "scripts" / "hello_llm.py"
spec = importlib.util.spec_from_file_location("hello_llm", SCRIPT)
hello_llm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hello_llm)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch) -> None:
    """Start each test with no LLM_* variables set."""
    for name in ("LLM_PROVIDER", "LLM_API_KEY", "LLM_MODEL", "LLM_BASE_URL"):
        monkeypatch.delenv(name, raising=False)


def test_defaults_to_gemini() -> None:
    client, model = hello_llm.make_client()
    assert "generativelanguage.googleapis.com" in str(client.base_url)
    assert model == PROVIDERS["gemini"][1]


def test_env_overrides_provider_model_and_url(monkeypatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    monkeypatch.setenv("LLM_MODEL", "llama-3.3-70b-versatile")
    monkeypatch.setenv("LLM_BASE_URL", "http://example.test/v1")
    client, model = hello_llm.make_client()
    assert str(client.base_url).startswith("http://example.test/v1")
    assert model == "llama-3.3-70b-versatile"


def test_unknown_provider_exits(monkeypatch) -> None:
    monkeypatch.setenv("LLM_PROVIDER", "nope")
    with pytest.raises(SystemExit):
        hello_llm.make_client()
