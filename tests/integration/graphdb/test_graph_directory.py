"""Graph location selection from project and explicit settings."""

import subprocess
from pathlib import Path

import pytest

from agrag.graphdb.location import resolve_graph_dir


def _is_git_ignored(repo: Path, relative_path: str) -> bool:
    """Return whether git leaves an untracked file out of the repository status.

    ``git check-ignore`` reports a file matched by a negated pattern as matched,
    so the check asks git for the untracked files that are not ignored instead.
    """
    listed = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.splitlines()
    return relative_path not in listed


@pytest.mark.parametrize(
    ("file_name", "ignored"),
    [
        pytest.param("config.toml", False, id="project-settings-shared"),
        pytest.param("graph.db", True, id="graph-data-local"),
    ],
)
def test_new_graph_folder_ignores_data_but_shares_config(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, file_name: str, ignored: bool
) -> None:
    """A new graph folder ignores graph data but shares config.toml."""
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    monkeypatch.chdir(repo)
    monkeypatch.delenv("AGRAG_GRAPH_DIR", raising=False)
    graph_dir = resolve_graph_dir()
    (graph_dir / file_name).write_text("", encoding="utf-8")

    assert _is_git_ignored(repo, f"{graph_dir.name}/{file_name}") is ignored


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


def test_graph_directory_rejects_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A bare home directory does not silently become a graph project."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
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
