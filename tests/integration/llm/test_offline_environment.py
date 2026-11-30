"""Integration runs do not inherit model clients from a working directory."""

import pytest
from pydantic import ValidationError

from agrag.agents.settings import AgentLLMSettings
from agrag.ingestion.extract import ExtractionLLMSettings


def test_provider_clients_are_not_loaded_from_the_launch_directory() -> None:
    """Provider settings require explicit configuration inside a test."""
    with pytest.raises(ValidationError):
        AgentLLMSettings()
    with pytest.raises(ValidationError):
        ExtractionLLMSettings()
