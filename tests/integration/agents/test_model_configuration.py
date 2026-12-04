"""Agent model selection without an external model service."""

from pathlib import Path

import pytest

from agrag.agents.settings import AgentLLMSettings


def test_agent_requires_a_configured_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A missing model is reported before an agent can contact a provider."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("AGENT_LLM_MODEL_NAME", raising=False)
    monkeypatch.delenv("LLM_MODEL_NAME", raising=False)

    with pytest.raises(ValueError, match="AGENT_LLM_MODEL_NAME.*LLM_MODEL_NAME"):
        AgentLLMSettings.from_openai_compatible_env()
