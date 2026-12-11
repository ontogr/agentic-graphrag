"""Integration tests for the guide tool over an in-memory MCP client.

The guides ship as files in the package. Each test reads the expected text from
those files, so a change to the shipped text cannot pass by changing the code
that serves it.
"""

import re
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.server import MCPServer
from mcp.types import TextResourceContents

import agrag.mcp_server
from agrag.mcp_server.guidance import SERVER_INSTRUCTIONS, register_guide_tool
from agrag.mcp_server.packaged_skills import load_packaged_skills
from agrag.mcp_server.server import build_server
from agrag.mcp_server.sessions import SessionRegistry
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

    async def test_guidance_names_registered_tools(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Every tool named in guidance and descriptions is discoverable."""
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), McpServerSettings(_env_file=None)
        )
        async with Client(server) as client:
            listing = await client.list_tools()
            retrieval = await client.call_tool(
                "agrag_guide", {"topic": "agrag-retrieval"}
            )

        names = {tool.name for tool in listing.tools}
        assert names and all(name.startswith("agrag_") for name in names)
        descriptions = [tool.description or "" for tool in listing.tools]
        skills = [path.read_text(encoding="utf-8") for path in _SKILLS.rglob("*.md")]
        guidance = "\n".join([SERVER_INSTRUCTIONS, *descriptions, *skills])
        mentions = set(re.findall(r"\bagrag_[a-z][a-z_]*\b", guidance))
        assert mentions
        assert mentions <= names, mentions - names
        old_names = {name.removeprefix("agrag_") for name in names} - {"guide"}
        words = set(re.findall(r"\b[a-z][a-z_]*\b", guidance))
        assert not old_names & words, old_names & words
        assert not retrieval.is_error, retrieval.content
        assert _text(retrieval) == (_SKILLS / "agrag-retrieval" / "SKILL.md").read_text(
            encoding="utf-8"
        )

    async def test_guide_without_topic_returns_the_index(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """No topic returns the index skill exactly as shipped."""
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), McpServerSettings(_env_file=None)
        )
        async with Client(server) as client:
            result = await client.call_tool("agrag_guide", {})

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
                result = await client.call_tool("agrag_guide", {"topic": topic})
                assert not result.is_error, result.content
                expected = (_SKILLS / topic / "SKILL.md").read_text(encoding="utf-8")
                assert _text(result) == expected

    async def test_guide_reference_returns_its_file_and_refuses_other_paths(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A reference name returns its file; a path or unknown name is refused."""
        server = build_server(
            evidence_env.store, BagOfWordsEmbedder(), McpServerSettings(_env_file=None)
        )
        async with Client(server) as client:
            result = await client.call_tool(
                "agrag_guide",
                {"topic": "agrag-retrieval", "reference": "references/citations.md"},
            )
            escaped = await client.call_tool(
                "agrag_guide",
                {"topic": "agrag-retrieval", "reference": "../../server.py"},
            )
            missing = await client.call_tool(
                "agrag_guide", {"topic": "agrag-retrieval", "reference": "absent.md"}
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
            result = await client.call_tool("agrag_guide", {"topic": "not-a-guide"})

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
                result = await client.call_tool("agrag_guide", {"topic": topic})

                assert not result.is_error, result.content
                assert len(_text(result).encode("utf-8")) < 60000

    async def test_guide_reports_a_too_large_topic_with_a_smaller_route(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A guide over the cap names routes that the server really serves."""
        settings = McpServerSettings(_env_file=None, max_response_chars=100)
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            result = await client.call_tool("agrag_guide", {"topic": "agrag-retrieval"})
            assert result.is_error
            message = _text(result)
            assert "reference" in message.lower()
            match = re.search(r"skill://\S+", message)
            assert match is not None
            uri = match.group(0)
            resources = await client.list_resources()
            assert any(str(item.uri) == uri for item in resources.resources)
            page = await client.read_resource(uri)

        [resource] = page.contents
        if not isinstance(resource, TextResourceContents):
            pytest.fail("The skill must be served as text")
        assert (
            resource.text.encode("utf-8")
            == (_SKILLS / "agrag-retrieval" / "SKILL.md").read_bytes()
        )

    async def test_guide_does_not_advertise_an_unregistered_resource(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Without served resources, an oversized guide names no resource URI."""
        settings = McpServerSettings(_env_file=None, max_response_chars=100)
        sessions = SessionRegistry(evidence_env.store, settings)
        server = MCPServer(name="guide-only")
        register_guide_tool(server, load_packaged_skills(), sessions)

        async with Client(server) as client:
            result = await client.call_tool("agrag_guide", {"topic": "agrag-mcp"})

        assert result.is_error
        assert "skill://" not in _text(result)
