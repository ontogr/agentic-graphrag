"""Graph location selection from project and explicit settings."""

from pathlib import Path

import pytest

from agrag.graphdb.location import resolve_graph_dir


def test_graph_directory_resolution(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An existing ancestor graph takes precedence over the Git root."""
    project = tmp_path / "project"
    nested = project / "nested" / "child"
    nested.mkdir(parents=True)
    (project / ".git").mkdir()
    monkeypatch.chdir(nested)
    monkeypatch.delenv("AGRAG_GRAPH_DIR", raising=False)
    assert resolve_graph_dir() == project / ".agrag"
    existing = project / "nested" / ".agrag"
    existing.mkdir()
    assert resolve_graph_dir() == existing
    explicit = tmp_path / "chosen"
    monkeypatch.setenv("AGRAG_GRAPH_DIR", str(explicit))
    assert resolve_graph_dir() == explicit
    assert (explicit / ".gitignore").read_text() == "*\n"


def test_graph_directory_rejects_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A bare home directory does not silently become a graph project."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("AGRAG_GRAPH_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ValueError, match="home"):
        resolve_graph_dir()


def test_graph_directory_rejects_plugin_subdirectory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A plugin's working directory does not become a graph project."""
    plugin = tmp_path / "plugin"
    nested = plugin / "server"
    nested.mkdir(parents=True)
    (plugin / ".codex-plugin").mkdir()
    monkeypatch.chdir(nested)
    monkeypatch.delenv("AGRAG_GRAPH_DIR", raising=False)
    with pytest.raises(ValueError, match="plugin"):
        resolve_graph_dir()
