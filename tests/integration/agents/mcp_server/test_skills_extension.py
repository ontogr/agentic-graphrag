"""Integration tests for the MCP Skills extension over an in-memory client.

Skills are sent as extension methods and as text resources. Expected bytes and
digests are read from the shipped files, so the tests cover the wire result and
the manifest together.
"""

import hashlib
from pathlib import Path
from typing import Any, ClassVar

import pytest
from mcp import Client
from mcp.server import MCPServer
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS, TextResourceContents
from pydantic import BaseModel, TypeAdapter

import agrag.mcp_server
from agrag.mcp_server.packaged_skills import load_packaged_skills
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from agrag.mcp_server.skills_extension import (
    SKILL_CACHE_TTL_MS,
    SKILLS_EXTENSION_ID,
    SkillsExtension,
)
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_SKILLS = Path(agrag.mcp_server.__file__).parent / "skills"


class _RawRequest(BaseModel):
    """A request whose params stay a plain dictionary on the wire."""

    method: str
    params: dict[str, Any] | None = None
    name_param: ClassVar[str | None] = None


async def _request(
    client: Client, method: str, params: dict[str, Any] | None = None
) -> Any:
    """Send an extension request and return the untyped result."""
    return await client.session.send_request(
        _RawRequest(method=method, params=params), TypeAdapter(dict[str, Any])
    )


def _skills_server() -> MCPServer:
    """Build a server that serves only the packaged skills extension."""
    return MCPServer(
        name="skills-test", extensions=[SkillsExtension(load_packaged_skills())]
    )


def _frontmatter(name: str, description: str) -> str:
    """Return a minimal skill entry file for a fixture folder."""
    return f"---\nname: {name}\ndescription: {description}\n---\n\nBody.\n"


class TestSkillsExtension:
    """The extension advertises skills and serves their files to clients."""

    async def test_server_advertises_and_serves_packaged_skills(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A built server lists every skill and reads each manifest file."""
        server = build_server(
            evidence_env.store,
            BagOfWordsEmbedder(),
            McpServerSettings(_env_file=None),
        )
        async with Client(server) as client:
            advertised = client.server_capabilities.extensions
            assert advertised is not None
            assert advertised[SKILLS_EXTENSION_ID] == {}
            listing = await _request(client, "skills/list")
            assert listing["ttlMs"] == SKILL_CACHE_TTL_MS
            assert listing["cacheScope"] == "public"
            entries = {
                entry["frontmatter"]["name"]: entry for entry in listing["skills"]
            }
            expected = sorted(
                folder.name for folder in _SKILLS.iterdir() if folder.is_dir()
            )
            assert sorted(entries) == expected
            for name, entry in entries.items():
                assert entry["uri"] == f"skill://{name}/SKILL.md"
                for resource in entry["resources"]:
                    relative = resource["uri"].removeprefix(f"skill://{name}/")
                    file_bytes = (_SKILLS / name / relative).read_bytes()
                    assert resource["size"] == len(file_bytes)
                    assert resource["digest"] == (
                        f"sha256:{hashlib.sha256(file_bytes).hexdigest()}"
                    )
                    page = await client.read_resource(resource["uri"])
                    [contents] = page.contents
                    if not isinstance(contents, TextResourceContents):
                        pytest.fail("The skill resource must be served as text")
                    assert contents.text.encode("utf-8") == file_bytes

    async def test_cache_fields_are_absent_on_legacy_connections(self) -> None:
        """Legacy clients get skill data without modern cache hints."""
        async with Client(_skills_server(), mode="legacy") as client:
            listing = await _request(client, "skills/list")
            fetched = await _request(
                client, "skills/get", {"uri": "skill://agrag-mcp/SKILL.md"}
            )

        assert "ttlMs" not in listing
        assert "cacheScope" not in listing
        assert "ttlMs" not in fetched
        assert "cacheScope" not in fetched
        assert fetched["skill"]["frontmatter"]["name"] == "agrag-mcp"

    async def test_get_reports_invalid_params_for_an_unknown_uri(self) -> None:
        """An unknown skill URI returns the code and message to the client."""
        async with Client(_skills_server()) as client:
            with pytest.raises(MCPError) as raised:
                await _request(
                    client, "skills/get", {"uri": "skill://missing/SKILL.md"}
                )

        assert raised.value.code == INVALID_PARAMS
        assert "unknown skill" in raised.value.message

    async def test_an_unlisted_fixture_skill_is_hidden_but_still_served(
        self, tmp_path: Path
    ) -> None:
        """An unlisted skill stays out of the list but answers a direct get."""
        for name in ("visible", "hidden"):
            folder = tmp_path / name
            folder.mkdir()
            (folder / "SKILL.md").write_text(
                _frontmatter(name, f"The {name} skill."), encoding="utf-8"
            )
        skills = load_packaged_skills(tmp_path, unlisted=frozenset({"hidden"}))
        server = MCPServer(name="fixture-skills", extensions=[SkillsExtension(skills)])

        async with Client(server) as client:
            listing = await _request(client, "skills/list")
            fetched = await _request(
                client, "skills/get", {"uri": "skill://hidden/SKILL.md"}
            )

        assert [entry["frontmatter"]["name"] for entry in listing["skills"]] == [
            "visible"
        ]
        assert fetched["skill"]["frontmatter"]["name"] == "hidden"
