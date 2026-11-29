"""Integration tests for the guide tool over an in-memory MCP client.

The guides ship as files in the package. Each test reads the expected text from
those files, so a change to the shipped text cannot pass by changing the code
that serves it.
"""

from pathlib import Path
from typing import Any

from mcp import Client

import agrag.mcp_server
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_SKILLS = Path(agrag.mcp_server.__file__).parent / "skills"


def _text(result: Any) -> str:
    """Return the text of the first content block of a tool result."""
    return result.content[0].text


def _topics() -> list[str]:
    """Return the skill folder names shipped in the package."""
    return sorted(folder.name for folder in _SKILLS.iterdir() if folder.is_dir())


class TestGuideTool:
    """The guide tool serves the packaged workflow files without changing them."""

    async def test_guide_without_topic_returns_the_index(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """No topic returns the index skill exactly as shipped."""
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), McpServerSettings(_env_file=None)
        )
        async with Client(server) as client:
            result = await client.call_tool("guide", {})

        assert not result.is_error, result.content
        expected = (_SKILLS / "agrag-mcp" / "SKILL.md").read_text(encoding="utf-8")
        assert _text(result) == expected

    async def test_guide_returns_every_topic_file_unchanged(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Every named topic returns its file byte for byte as text."""
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), McpServerSettings(_env_file=None)
        )
        async with Client(server) as client:
            for topic in _topics():
                result = await client.call_tool("guide", {"topic": topic})
                assert not result.is_error, result.content
                expected = (_SKILLS / topic / "SKILL.md").read_text(encoding="utf-8")
                assert _text(result) == expected

    async def test_guide_reference_returns_a_manifest_file_only(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A reference name returns its file; a path or unknown name is refused."""
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), McpServerSettings(_env_file=None)
        )
        async with Client(server) as client:
            result = await client.call_tool(
                "guide",
                {"topic": "agrag-retrieval", "reference": "references/citations.md"},
            )
            escaped = await client.call_tool(
                "guide", {"topic": "agrag-retrieval", "reference": "../../server.py"}
            )
            missing = await client.call_tool(
                "guide", {"topic": "agrag-retrieval", "reference": "absent.md"}
            )

        expected = (
            _SKILLS / "agrag-retrieval" / "references" / "citations.md"
        ).read_text(encoding="utf-8")
        assert not result.is_error, result.content
        assert _text(result) == expected
        assert escaped.is_error
        assert missing.is_error

    async def test_guide_rejects_an_unknown_topic(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A topic outside the shipped set returns a tool error."""
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), McpServerSettings(_env_file=None)
        )
        async with Client(server) as client:
            result = await client.call_tool("guide", {"topic": "not-a-guide"})

        assert result.is_error

    async def test_topic_files_fit_the_default_response_limit(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Each shipped guide fits under the default response cap."""
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), McpServerSettings(_env_file=None)
        )
        async with Client(server) as client:
            for topic in _topics():
                result = await client.call_tool("guide", {"topic": topic})

                assert not result.is_error, result.content
                assert len(_text(result).encode("utf-8")) < 60000

    async def test_guide_reports_a_too_large_topic_with_a_smaller_route(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A guide over the cap names the reference route instead of returning it."""
        settings = McpServerSettings(_env_file=None, max_response_chars=100)
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            result = await client.call_tool("guide", {"topic": "agrag-retrieval"})

        assert result.is_error
        assert "reference" in _text(result).lower()
