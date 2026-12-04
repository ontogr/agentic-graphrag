"""Unit tests for the scope parsing of the MCP server settings.

The settings read only their own arguments here, so the tests run with no
environment variables and no .env file.
"""

import pytest
from pydantic import ValidationError

from agrag.mcp_server.settings import McpServerSettings


class TestMcpServerSettingsScope:
    """The scope of the settings is the set of keys that the server may read."""

    def test_defaults_to_relate_graph_store(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Use Relate with every document in scope and writes available."""
        monkeypatch.delenv("MCP_GRAPH_STORE", raising=False)
        settings = McpServerSettings(_env_file=None)

        assert settings.graph_store == "relate"
        assert settings.scope == frozenset({"*"})
        assert settings.read_only is False
        assert settings.project_id == "default"
        assert settings.agent_id == "default"

    def test_ingest_roots_holds_each_trimmed_non_blank_directory_once(self) -> None:
        """Keep each configured ingestion root once and drop blank entries."""
        settings = McpServerSettings(
            ingest_roots=" /data/a , /data/b , , /data/a ", _env_file=None
        )

        assert settings.roots == frozenset({"/data/a", "/data/b"})

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("privacy_qa/Keep.txt", {"privacy_qa/Keep.txt"}),
            (" a/one.txt , b/two.txt ,", {"a/one.txt", "b/two.txt"}),
            ("a/one.txt,a/one.txt", {"a/one.txt"}),
        ],
    )
    def test_scope_holds_each_trimmed_non_blank_key_once(
        self, raw: str, expected: set[str]
    ) -> None:
        """Keep each trimmed key once and drop blank entries."""
        settings = McpServerSettings(scope_document_keys=raw, _env_file=None)

        assert settings.scope == frozenset(expected)

    @pytest.mark.parametrize("raw", ["", "   ", " , ,"])
    def test_refuses_a_scope_that_names_no_key(self, raw: str) -> None:
        """Refuse a scope with no document key, so the server cannot start open."""
        with pytest.raises(ValidationError, match="at least one document key"):
            McpServerSettings(scope_document_keys=raw, _env_file=None)

    def test_missing_scope_variable_uses_all_documents(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Use the all-documents default when no scope variable is set."""
        monkeypatch.delenv("MCP_SCOPE_DOCUMENT_KEYS", raising=False)

        assert McpServerSettings(_env_file=None).scope == frozenset({"*"})

    def test_read_only_still_accepts_default_identities(self) -> None:
        """Default identities let a read-only server register history tools."""
        settings = McpServerSettings(read_only=True, _env_file=None)

        assert settings.read_only is True
        assert settings.project_id == "default"

    @pytest.mark.parametrize(
        ("field", "raw"),
        [("project_id", ""), ("project_id", "  "), ("agent_id", ""), ("agent_id", " ")],
    )
    def test_refuses_a_blank_identity_when_writes_are_enabled(
        self, field: str, raw: str
    ) -> None:
        """Refuse a blank project or agent id, so no write is recorded under it."""
        with pytest.raises(ValidationError, match="must not be blank"):
            McpServerSettings(**{field: raw}, _env_file=None)
