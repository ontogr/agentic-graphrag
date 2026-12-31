"""Integration tests for the Codex and Claude Code plugin files in the repository.

The plugin bundles a copy of the packaged skills, so these checks keep the copy
equal to the package and keep the pinned server version equal to the package
version.
"""

import importlib.metadata
import json
from pathlib import Path

import pytest

import agrag.mcp_server


_REPO = Path(agrag.mcp_server.__file__).parents[2]
_PLUGIN = _REPO / "plugins" / "agentic-graphrag"
_SKILLS = Path(agrag.mcp_server.__file__).parent / "skills"


def _load_json(path: Path) -> dict[str, object]:
    """Read a JSON manifest from disk."""
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


class TestPluginBundle:
    """The plugin ships the packaged skills and starts the pinned server."""

    def test_bundled_skills_match_the_packaged_skills_byte_for_byte(self) -> None:
        """Every packaged skill file is present in the plugin with equal bytes."""
        packaged = {
            path.relative_to(_SKILLS).as_posix(): path.read_bytes()
            for path in _SKILLS.rglob("*")
            if path.is_file()
        }
        bundled = {
            path.relative_to(_PLUGIN / "skills").as_posix(): path.read_bytes()
            for path in (_PLUGIN / "skills").rglob("*")
            if path.is_file()
        }

        assert bundled == packaged

    def test_server_is_pinned_to_the_running_package_version(self) -> None:
        """The plugin starts this exact package version with agrag-mcp."""
        version = importlib.metadata.version("agentic-graphrag")
        servers = _load_json(_PLUGIN / ".mcp.json")["mcpServers"]

        assert servers == {
            "agrag": {
                "command": "uvx",
                "args": [
                    "--from",
                    f"agentic-graphrag=={version}",
                    "agrag-mcp",
                ],
            }
        }

    @pytest.mark.parametrize(
        "manifest", [".codex-plugin/plugin.json", ".claude-plugin/plugin.json"]
    )
    def test_manifest_version_matches_the_running_package(self, manifest: str) -> None:
        """Each client manifest reports the same version as the server it starts."""
        version = importlib.metadata.version("agentic-graphrag")

        assert _load_json(_PLUGIN / manifest)["version"] == version

    def test_registry_entry_matches_the_package_and_readme(self) -> None:
        """The MCP Registry accepts the version and the ownership line it checks."""
        version = importlib.metadata.version("agentic-graphrag")
        server = _load_json(_REPO / "server.json")
        readme = (_REPO / "README.md").read_text(encoding="utf-8")
        packages = server["packages"]
        assert isinstance(packages, list)
        [package] = packages

        assert server["version"] == package["version"] == version
        assert f"<!-- mcp-name: {server['name']} -->" in readme.splitlines()

    def test_both_marketplaces_list_the_plugin_folder(self) -> None:
        """Codex and Claude Code marketplaces resolve to the same plugin folder."""
        codex = _load_json(_REPO / ".agents" / "plugins" / "marketplace.json")
        claude = _load_json(_REPO / ".claude-plugin" / "marketplace.json")

        for marketplace in (codex, claude):
            plugins = marketplace["plugins"]
            assert isinstance(plugins, list)
            [entry] = plugins
            assert entry["name"] == "agentic-graphrag"
            source = entry["source"]
            assert isinstance(source, dict | str)
            relative = source["path"] if isinstance(source, dict) else source
            assert (_REPO / relative).resolve() == _PLUGIN.resolve()
