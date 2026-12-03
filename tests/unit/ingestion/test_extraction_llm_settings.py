"""Tests for extraction LLM settings readers.

Covers building a single openai-generic client from ``LLM_BASE_URL``,
``LLM_API_KEY``, and ``LLM_MODEL_NAME``, and the shared lookup that chooses
between extraction settings and the global endpoint. Uses
``monkeypatch.setenv``/``delenv`` for environment variables and a temporary
working directory so no repository ``.env`` is read.
"""

import json

import pytest
from pydantic_settings import SettingsError

from agrag.ingestion.extract import (
    ExtractionLLMSettings,
    load_extraction_llm_settings,
)


class TestFromOpenAICompatibleEnv:
    """from_openai_compatible_env reads LLM_* env vars into one generic client."""

    def test_builds_generic_client_from_env(self, monkeypatch) -> None:
        """The three LLM_* vars become one openai-generic client."""
        monkeypatch.setenv("LLM_BASE_URL", "http://localhost:4000/v1")
        monkeypatch.setenv("LLM_API_KEY", "key")
        monkeypatch.setenv("LLM_MODEL_NAME", "local-model")
        monkeypatch.setattr("agrag.ingestion.extract.load_dotenv", lambda **kw: None)
        settings = ExtractionLLMSettings.from_openai_compatible_env()
        assert len(settings.clients) == 1
        client = settings.clients[0]
        assert client.provider == "openai-generic"
        assert client.model == "local-model"
        assert client.base_url == "http://localhost:4000/v1"
        assert client.api_key is not None
        assert client.api_key.get_secret_value() == "key"

    def test_raises_when_vars_absent(self, monkeypatch) -> None:
        """Missing LLM_BASE_URL/LLM_MODEL_NAME is a clear error, not a silent None."""
        monkeypatch.delenv("LLM_BASE_URL", raising=False)
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        monkeypatch.delenv("LLM_MODEL_NAME", raising=False)
        monkeypatch.setattr("agrag.ingestion.extract.load_dotenv", lambda **kw: None)
        with pytest.raises(RuntimeError):
            ExtractionLLMSettings.from_openai_compatible_env()

    @staticmethod
    def test_reads_dotenv_from_the_working_directory(
        monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """The working directory .env supplies the shared LLM model."""
        for name in ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL_NAME"):
            monkeypatch.setenv(name, "placeholder")
            monkeypatch.delenv(name)
        (tmp_path / ".env").write_text(
            "LLM_BASE_URL=http://localhost:4000/v1\nLLM_MODEL_NAME=from-dotenv\n"
        )
        monkeypatch.chdir(tmp_path)

        settings = ExtractionLLMSettings.from_openai_compatible_env()

        assert settings.clients[0].model == "from-dotenv"


class TestLoadExtractionLLMSettings:
    """The shared lookup prefers extraction clients over the global endpoint."""

    def test_extraction_clients_take_precedence(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """A configured extraction client wins over global LLM_* variables."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv(
            "EXTRACTION_LLM_CLIENTS",
            json.dumps(
                [
                    {
                        "name": "extraction",
                        "provider": "openai-generic",
                        "model": "extraction-model",
                        "base_url": "http://127.0.0.1:9/v1",
                    }
                ]
            ),
        )
        monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:10/v1")
        monkeypatch.setenv("LLM_MODEL_NAME", "global-model")

        settings = load_extraction_llm_settings()

        assert settings is not None
        assert settings.clients[0].model == "extraction-model"

    def test_falls_back_to_global_endpoint(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """Without extraction clients the global LLM_* variables are used."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("EXTRACTION_LLM_CLIENTS", raising=False)
        monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:10/v1")
        monkeypatch.setenv("LLM_MODEL_NAME", "global-model")
        monkeypatch.setenv("LLM_API_KEY", "key")

        settings = load_extraction_llm_settings()

        assert settings is not None
        assert settings.clients[0].model == "global-model"

    def test_invalid_extraction_clients_raise_without_fallback(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """A set but invalid client list does not fall back to LLM_*."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("EXTRACTION_LLM_CLIENTS", "not-json")
        monkeypatch.setenv("LLM_BASE_URL", "http://127.0.0.1:10/v1")
        monkeypatch.setenv("LLM_MODEL_NAME", "global-model")

        with pytest.raises(SettingsError):
            load_extraction_llm_settings()

    def test_returns_none_when_nothing_is_configured(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path
    ) -> None:
        """No endpoint in either source gives None, not a default client."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.delenv("EXTRACTION_LLM_CLIENTS", raising=False)
        monkeypatch.delenv("LLM_BASE_URL", raising=False)
        monkeypatch.delenv("LLM_MODEL_NAME", raising=False)

        assert load_extraction_llm_settings() is None
