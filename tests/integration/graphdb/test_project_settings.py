"""Project settings file: file values apply, explicit settings win, conflicts raise."""

from pathlib import Path

import pytest

from agrag.common.project_settings import (
    ProjectSettingsConflictError,
    load_project_settings,
    resolve_embedding_settings,
    resolve_extraction_settings,
    resolve_retrieval_settings,
)
from agrag.embedding import FastEmbedEmbedder
from agrag.ingestion import Graph
from agrag.ingestion.settings import ExtractionSettings


CONFIG = """
[extraction]
mode = "gliner"

[embedding]
cache_folder = "/shared/models"

[retrieval]
rerank_enabled = true
"""


@pytest.fixture(autouse=True)
def _clean_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Keep the working directory and the session variables free of settings."""
    monkeypatch.chdir(tmp_path)
    for name in (
        "AGRAG_GRAPH_DIR",
        "EXTRACTION_MODE",
        "EMBEDDING_CACHE_FOLDER",
        "RETRIEVAL_RERANK_ENABLED",
    ):
        monkeypatch.delenv(name, raising=False)


def _write_config(graph_dir: Path) -> Path:
    """Write the test config.toml into a graph folder and return the folder."""
    graph_dir.mkdir(parents=True)
    (graph_dir / "config.toml").write_text(CONFIG, encoding="utf-8")
    return graph_dir


class TestProjectSettingsFile:
    """The project file supplies values that the session does not set."""

    def test_file_values_apply_when_the_session_is_silent(self, tmp_path: Path) -> None:
        """Extraction, embedding and reranker values come from the file."""
        project = load_project_settings(_write_config(tmp_path / "graph"))

        assert resolve_extraction_settings(project).mode == "gliner"
        assert resolve_embedding_settings(project).cache_folder == "/shared/models"
        assert resolve_retrieval_settings(project).rerank_enabled is True

    def test_explicit_setting_overrides_the_file(self, tmp_path: Path) -> None:
        """An explicit settings object keeps the value it sets, not the file's."""
        project = load_project_settings(_write_config(tmp_path / "graph"))

        resolved = resolve_extraction_settings(project, ExtractionSettings(mode="llm"))

        assert resolved.mode == "llm"

    def test_session_value_that_disagrees_with_the_file_raises(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """An environment value that differs from the file names both values."""
        project = load_project_settings(_write_config(tmp_path / "graph"))
        monkeypatch.setenv("EXTRACTION_MODE", "llm")

        with pytest.raises(ProjectSettingsConflictError) as error:
            resolve_extraction_settings(project)

        message = str(error.value)
        assert "llm" in message
        assert "gliner" in message

    async def test_graph_open_rejects_a_disagreeing_session_before_connecting(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Graph.open reads the file in the graph folder and refuses the conflict."""
        graph_dir = _write_config(tmp_path / "graph")
        monkeypatch.setenv("AGRAG_GRAPH_DIR", str(graph_dir))
        monkeypatch.setenv("EXTRACTION_MODE", "llm")

        with pytest.raises(ProjectSettingsConflictError, match="gliner"):
            await Graph.open(schema="default", embedder=FastEmbedEmbedder())
