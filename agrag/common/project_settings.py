"""Project settings from the graph folder's ``config.toml``.

The file pins the settings that decide how a project's graph is built and
searched, so every session that opens the graph uses the same values.

Precedence for each setting the file defines:

1. A value set explicitly on the settings object the caller passes.
2. The file.
3. The class default.

An environment variable or ``.env`` value for the same setting is a session
value. When it differs from the file, the resolution raises
``ProjectSettingsConflictError`` instead of choosing one silently.
"""

import tomllib
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field
from pydantic_settings import BaseSettings

from agrag.embedding.settings import EmbeddingSettings
from agrag.ingestion.settings import ExtractionSettings
from agrag.retrieval.settings import RetrievalSettings


PROJECT_SETTINGS_FILE = "config.toml"

_SettingsT = TypeVar("_SettingsT", bound=BaseSettings)


class ProjectSettingsConflictError(ValueError):
    """A session value disagrees with the project settings file."""


class _ExtractionSection(BaseModel):
    """The ``[extraction]`` table."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: Literal["gliner", "hybrid", "llm"] | None = None


class _EmbeddingSection(BaseModel):
    """The ``[embedding]`` table."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    model_name: str | None = Field(default=None, alias="model")
    cache_folder: str | None = None


class _RetrievalSection(BaseModel):
    """The ``[retrieval]`` table, which holds the reranker settings."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    rerank_enabled: bool | None = None
    cross_encoder_model: str | None = None


class ProjectSettings(BaseModel):
    """Values read from a project settings file. A missing key keeps its default.

    Attributes:
        extraction: The ``[extraction]`` table.
        embedding: The ``[embedding]`` table.
        retrieval: The ``[retrieval]`` table.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    extraction: _ExtractionSection = _ExtractionSection()
    embedding: _EmbeddingSection = _EmbeddingSection()
    retrieval: _RetrievalSection = _RetrievalSection()


def load_project_settings(graph_dir: Path) -> ProjectSettings:
    """Read ``config.toml`` from a graph folder.

    Args:
        graph_dir: The resolved graph folder.

    Returns:
        The file's values. Every value is unset when the file does not exist.

    Raises:
        tomllib.TOMLDecodeError: The file is not valid TOML.
        pydantic.ValidationError: The file has an unknown table or key, or a value
            of the wrong type or outside its allowed choices.
    """
    path = graph_dir / PROJECT_SETTINGS_FILE
    if not path.is_file():
        return ProjectSettings()
    with path.open("rb") as handle:
        return ProjectSettings.model_validate(tomllib.load(handle))


def resolve_extraction_settings(
    project: ProjectSettings, explicit: ExtractionSettings | None = None
) -> ExtractionSettings:
    """Combine explicit settings, the project file and the session.

    Args:
        project: The values read from the project file.
        explicit: Settings the caller built. Fields it sets win over the file.

    Returns:
        The settings for the graph.

    Raises:
        ProjectSettingsConflictError: A session value differs from the file.
    """
    return _resolve(ExtractionSettings, "extraction", project.extraction, explicit)


def resolve_embedding_settings(
    project: ProjectSettings, explicit: EmbeddingSettings | None = None
) -> EmbeddingSettings:
    """Combine explicit embedder settings, the project file and the session.

    Args:
        project: The values read from the project file.
        explicit: Settings the caller built. Fields it sets win over the file.

    Returns:
        The embedder settings.

    Raises:
        ProjectSettingsConflictError: A session value differs from the file.
    """
    return _resolve(EmbeddingSettings, "embedding", project.embedding, explicit)


def resolve_retrieval_settings(
    project: ProjectSettings, explicit: RetrievalSettings | None = None
) -> RetrievalSettings:
    """Combine explicit retrieval settings, the project file and the session.

    Args:
        project: The values read from the project file.
        explicit: Settings the caller built. Fields it sets win over the file.

    Returns:
        The retrieval and reranker settings.

    Raises:
        ProjectSettingsConflictError: A session value differs from the file.
    """
    return _resolve(RetrievalSettings, "retrieval", project.retrieval, explicit)


def _resolve(
    settings_type: type[_SettingsT],
    section: str,
    table: BaseModel,
    explicit: _SettingsT | None,
) -> _SettingsT:
    """Apply one file table to a settings class, checking the session first."""
    values = table.model_dump(exclude_none=True)
    session = settings_type()
    session_values = session.model_dump(include=set(values))
    env_prefix = settings_type.model_config.get("env_prefix", "")
    for name, file_value in values.items():
        if name in session.model_fields_set and session_values[name] != file_value:
            env_name = f"{env_prefix}{name.upper()}"
            file_key = type(table).model_fields[name].alias or name
            raise ProjectSettingsConflictError(
                f"{env_name} is {session_values[name]!r} for this session, but "
                f"the project settings file sets {section}.{file_key} to "
                f"{file_value!r}. Unset {env_name} or change the file."
            )
    base: _SettingsT = explicit if explicit is not None else session
    explicit_fields = explicit.model_fields_set if explicit is not None else set()
    overrides: dict[str, Any] = {
        name: value for name, value in values.items() if name not in explicit_fields
    }
    return base.model_copy(update=overrides) if overrides else base
