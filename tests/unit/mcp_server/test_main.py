"""CLI startup refuses invalid scope."""

import pytest

from agrag.mcp_server.__main__ import main


class TestStartupRefusal:
    """Startup errors are actionable and do not write to the protocol stream."""

    def test_empty_scope_exits_with_settings_error(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        """Reject an empty scope before trying to connect to a graph store."""
        monkeypatch.setenv("MCP_SCOPE_DOCUMENT_KEYS", "")

        with pytest.raises(SystemExit) as raised:
            main()

        captured = capsys.readouterr()
        assert raised.value.code == 2
        assert captured.out == ""
        assert "agrag-mcp: invalid settings:" in captured.err
        assert "at least one document key" in captured.err
