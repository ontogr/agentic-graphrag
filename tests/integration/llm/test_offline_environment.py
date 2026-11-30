"""Integration runs do not inherit model clients from a working directory."""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from agrag.agents.settings import AgentLLMSettings
from agrag.ingestion.extract import ExtractionLLMSettings


_PROVIDER_KEYS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
)


def test_provider_clients_are_not_loaded_from_the_launch_directory() -> None:
    """Provider settings require explicit configuration inside a test."""
    assert all(name not in os.environ for name in _PROVIDER_KEYS)
    assert "AGRAG_PYTEST_DOTENV_PROBE" not in os.environ
    with pytest.raises(ValidationError):
        AgentLLMSettings()
    with pytest.raises(ValidationError):
        ExtractionLLMSettings()


def test_direct_pytest_does_not_inherit_provider_configuration(tmp_path: Path) -> None:
    """A direct pytest process ignores inherited and dotenv model settings."""
    repo = Path(__file__).resolve().parents[3]
    clients = (
        '[{"name":"synthetic","provider":"openai-generic",'
        '"model":"synthetic","base_url":"http://127.0.0.1:9/v1"}]'
    )
    (tmp_path / ".env").write_text(
        f"EXTRACTION_LLM_CLIENTS={clients}\nAGRAG_PYTEST_DOTENV_PROBE=loaded\n",
        encoding="utf-8",
    )
    environment = {
        "PATH": os.defpath,
        "HOME": str(tmp_path),
        "PYTHONPATH": str(repo),
        **dict.fromkeys(_PROVIDER_KEYS, "synthetic"),
        "AGENT_LLM_CLIENTS": clients,
    }

    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-c",
            str(repo / "pyproject.toml"),
            str(Path(__file__).resolve())
            + "::test_provider_clients_are_not_loaded_from_the_launch_directory",
            "-n",
            "0",
        ],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=90,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
