"""Project settings file: file values apply, explicit settings win, conflicts raise."""

from collections.abc import Sequence
from pathlib import Path

import fastembed
import pytest

from agrag.common.project_settings import (
    ProjectSettingsConflictError,
    load_project_settings,
    resolve_embedding_settings,
    resolve_extraction_settings,
    resolve_retrieval_settings,
)
from agrag.embedding import FastEmbedEmbedder
from agrag.embedding.settings import EmbeddingSettings
from agrag.ingestion import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.vectordb.errors import VectorPlacementError
from tests.integration.retrieval.evidence._corpus import (
    NoEntityExtractor,
)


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
        "RELATE_GRAPH_DIR",
        "EXTRACTION_MODE",
        "EMBEDDING_CACHE_FOLDER",
        "EMBEDDING_MODEL_NAME",
        "RETRIEVAL_CROSS_ENCODER_MODEL",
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

    async def test_graph_open_rejects_a_disagreeing_session_before_connecting(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """Graph.open reads the graph folder's file and names both values."""
        graph_dir = _write_config(tmp_path / "graph")
        monkeypatch.setenv("RELATE_GRAPH_DIR", str(graph_dir))
        monkeypatch.setenv("EXTRACTION_MODE", "llm")

        with pytest.raises(ProjectSettingsConflictError) as error:
            await Graph.open(schema="default", embedder=FastEmbedEmbedder())

        message = str(error.value)
        assert "llm" in message
        assert "gliner" in message

    async def test_graph_open_uses_project_model_for_vector_placement(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        """A graph created without an embedder records the project's model."""
        graph_dir = _write_config(tmp_path / "graph")
        (graph_dir / "config.toml").write_text(
            '[embedding]\nmodel = "test/project-model"\n', encoding="utf-8"
        )
        monkeypatch.setenv("RELATE_GRAPH_DIR", str(graph_dir))
        monkeypatch.setattr(fastembed, "TextEmbedding", _ProjectModelTextEmbedding)

        graph = await Graph.open(
            schema="default",
            extractor=NoEntityExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        await graph.close()

        reopened = await Graph.open(
            schema="default",
            embedder=FastEmbedEmbedder(
                settings=EmbeddingSettings(model_name="test/project-model")
            ),
            extractor=NoEntityExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        await reopened.close()

        with pytest.raises(VectorPlacementError, match="test/project-model"):
            await Graph.open(
                schema="default",
                embedder=FastEmbedEmbedder(
                    settings=EmbeddingSettings(model_name="test/other-model")
                ),
                extractor=NoEntityExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )


class _ProjectModelTextEmbedding:
    """Provide deterministic vectors for the project's model without downloads."""

    embedding_size = 4

    def __init__(self, model_name: str, cache_dir: str | None) -> None:
        if model_name not in ("test/project-model", "test/other-model"):
            raise ValueError(f"Unknown test embedding model {model_name}")

    def embed(self, texts: Sequence[str], *, batch_size: int) -> list[list[float]]:
        """Return a fixed nonzero vector for each text."""
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]
