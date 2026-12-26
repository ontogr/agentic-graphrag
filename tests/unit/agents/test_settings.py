"""Tests for AgentLLMSettings.

Covers ``from_openai_compatible_env`` reading ``AGENT_LLM_*`` env vars and its
fallback to the shared ``LLM_*`` vars when the agent-specific ones are unset.
Also covers validation errors leaving out values read from
``.env``.
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from agrag.agents.settings import AgentLLMSettings


class TestAgentLLMSettings:
    """AgentLLMSettings loads from env and from_openai_compatible_env."""

    @pytest.mark.parametrize("prefix", ["AGENT_LLM_", "LLM_"])
    def test_from_openai_compatible_env(
        self, monkeypatch: pytest.MonkeyPatch, prefix: str
    ) -> None:
        """Agent-specific variables, or the shared ones, configure one client."""
        for name in ("BASE_URL", "API_KEY", "MODEL_NAME"):
            monkeypatch.delenv(f"AGENT_LLM_{name}", raising=False)
        monkeypatch.setenv(f"{prefix}BASE_URL", "http://localhost:8080")
        monkeypatch.setenv(f"{prefix}API_KEY", "test-key")
        monkeypatch.setenv(f"{prefix}MODEL_NAME", "gpt-4o")

        [client] = AgentLLMSettings.from_openai_compatible_env().clients

        assert client.provider == "openai-generic"
        assert client.model == "gpt-4o"
        assert client.base_url == "http://localhost:8080"
        assert client.api_key is not None
        assert client.api_key.get_secret_value() == "test-key"

    @staticmethod
    def test_reads_dotenv_from_the_working_directory(
        monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Agent-specific values in the working directory configure its model."""
        for name in (
            "AGENT_LLM_BASE_URL",
            "AGENT_LLM_API_KEY",
            "AGENT_LLM_MODEL_NAME",
            "LLM_BASE_URL",
            "LLM_API_KEY",
            "LLM_MODEL_NAME",
        ):
            monkeypatch.setenv(name, "placeholder")
            monkeypatch.delenv(name)
        (tmp_path / ".env").write_text(
            "AGENT_LLM_BASE_URL=http://localhost:4000/v1\n"
            "AGENT_LLM_MODEL_NAME=from-dotenv\n"
        )
        monkeypatch.chdir(tmp_path)

        settings = AgentLLMSettings.from_openai_compatible_env()

        assert settings.clients[0].model == "from-dotenv"

    def test_missing_clients_error_omits_env_file_secrets(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A missing-field error leaves out the secrets that .env holds."""
        (tmp_path / ".env").write_text("NEO4J_PASSWORD=pw-3e7a\n")
        monkeypatch.chdir(tmp_path)

        with pytest.raises(ValidationError) as exc_info:
            AgentLLMSettings()

        assert "pw-3e7a" not in str(exc_info.value)
