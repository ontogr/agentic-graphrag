"""Resolve the project directory used by an embedded graph."""

import os
from pathlib import Path


def ensure_graph_dir(graph_dir: Path | None = None) -> Path:
    """Choose and create the graph directory for the current project.

    An explicit ``RELATE_GRAPH_DIR`` takes precedence over project discovery.
    Otherwise, an existing ancestor graph is preferred to the Git root.

    Args:
        graph_dir: Explicit directory, overriding the environment.

    Raises:
        ValueError: The current directory is the home or a plugin directory.
    """
    configured = graph_dir or os.environ.get("RELATE_GRAPH_DIR")
    if configured:
        directory = Path(configured).expanduser().resolve()
    else:
        current = Path.cwd().resolve()
        if current == Path.home().resolve():
            raise ValueError("cannot create a graph in the home directory")
        ancestors = (current, *current.parents)
        if any(
            (parent / ".codex-plugin").is_dir() or (parent / "plugin.json").is_file()
            for parent in ancestors
        ):
            raise ValueError("cannot create a graph in a plugin directory")
        existing = next(
            (parent / ".agrag" for parent in ancestors if (parent / ".agrag").is_dir()),
            None,
        )
        root = next(
            (parent for parent in ancestors if (parent / ".git").exists()), current
        )
        directory = existing or root / ".agrag"
    directory.mkdir(parents=True, exist_ok=True)
    gitignore = directory / ".gitignore"
    if not gitignore.exists():
        # Graph data stays local. config.toml holds settings a team can share.
        gitignore.write_text("*\n!config.toml\n", encoding="utf-8")
    return directory
