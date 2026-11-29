"""MCP Skills extension backed by the packaged skill files.

The extension advertises the skills methods and serves each skill file as a
read-only text resource. The bytes, digests and sizes come from the same loaded
files that the guide tool uses.
"""

import hashlib
from collections.abc import Sequence
from typing import Any, TypedDict, cast

from mcp.server.context import ServerRequestContext
from mcp.server.extension import Extension, MethodBinding, ResourceBinding
from mcp.server.mcpserver.resources import TextResource
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS, RequestParams
from mcp_types.version import MODERN_PROTOCOL_VERSIONS

from agrag.mcp_server.packaged_skills import PackagedSkill


SKILLS_EXTENSION_ID = "io.modelcontextprotocol/skills"
SKILL_CACHE_TTL_MS = 3_600_000


class SkillFileEntry(TypedDict):
    """One served file in a skill manifest."""

    uri: str
    digest: str
    size: int


class SkillEntry(TypedDict):
    """A skill and the files it serves."""

    uri: str
    frontmatter: dict[str, str]
    resources: list[SkillFileEntry]


class _CacheFields(TypedDict, total=False):
    """Hints sent only to clients on a modern protocol version."""

    ttlMs: int
    cacheScope: str


class ListSkillsResult(_CacheFields):
    """Result of ``skills/list``."""

    skills: list[SkillEntry]


class GetSkillResult(_CacheFields):
    """Result of ``skills/get``."""

    skill: SkillEntry


class GetSkillParams(RequestParams):
    """Parameters of ``skills/get``."""

    uri: str


class SkillsExtension(Extension):
    """Serve packaged skills through the MCP Skills extension methods."""

    identifier = SKILLS_EXTENSION_ID

    def __init__(self, skills: Sequence[PackagedSkill]) -> None:
        """Index the skills and their file URIs.

        Args:
            skills: The loaded packaged skills.
        """
        self._skills = tuple(skills)
        self._by_uri = {
            f"skill://{skill.name}/{path}": skill
            for skill in self._skills
            for path in skill.files
        }

    def settings(self) -> dict[str, Any]:
        """Return the advertised extension settings, which are empty."""
        return {}

    def resources(self) -> Sequence[ResourceBinding]:
        """Return one text resource for every served skill file."""
        bindings: list[ResourceBinding] = []
        for skill in self._skills:
            for path, data in skill.files.items():
                is_entry = path == "SKILL.md"
                bindings.append(
                    ResourceBinding(
                        TextResource(
                            uri=f"skill://{skill.name}/{path}",
                            name=skill.name if is_entry else f"{skill.name} {path}",
                            description=skill.description if is_entry else None,
                            mime_type="text/markdown"
                            if path.endswith(".md")
                            else "application/octet-stream",
                            text=data.decode("utf-8"),
                        )
                    )
                )
        return tuple(bindings)

    def methods(self) -> Sequence[MethodBinding]:
        """Return the ``skills/list`` and ``skills/get`` bindings."""
        return (
            MethodBinding("skills/list", RequestParams, self._list_skills),
            MethodBinding("skills/get", GetSkillParams, self._get_skill),
        )

    async def _list_skills(
        self, ctx: ServerRequestContext[Any, Any], params: RequestParams
    ) -> dict[str, Any]:
        """Return the listed skills and their manifests."""
        result: ListSkillsResult = {
            "skills": [self._entry(skill) for skill in self._skills if skill.listed]
        }
        self._add_cache_fields(result, ctx)
        # The SDK types handler results as plain dicts, which TypedDicts are at runtime.
        return cast("dict[str, Any]", result)

    async def _get_skill(
        self, ctx: ServerRequestContext[Any, Any], params: GetSkillParams
    ) -> dict[str, Any]:
        """Return one skill by its ``skill://`` entry URI."""
        skill = self._by_uri.get(params.uri)
        if skill is None:
            raise MCPError(code=INVALID_PARAMS, message=f"unknown skill: {params.uri}")
        result: GetSkillResult = {"skill": self._entry(skill)}
        self._add_cache_fields(result, ctx)
        # The SDK types handler results as plain dicts, which TypedDicts are at runtime.
        return cast("dict[str, Any]", result)

    @staticmethod
    def _add_cache_fields(
        result: _CacheFields, ctx: ServerRequestContext[Any, Any]
    ) -> None:
        """Add cache hints for modern clients only."""
        if ctx.protocol_version in MODERN_PROTOCOL_VERSIONS:
            result["ttlMs"] = SKILL_CACHE_TTL_MS
            result["cacheScope"] = "public"

    @staticmethod
    def _entry(skill: PackagedSkill) -> SkillEntry:
        """Build a skill manifest from its loaded files."""
        return {
            "uri": skill.uri,
            "frontmatter": {
                "name": skill.name,
                "description": skill.description,
            },
            "resources": [
                {
                    "uri": f"skill://{skill.name}/{path}",
                    "digest": f"sha256:{hashlib.sha256(data).hexdigest()}",
                    "size": len(data),
                }
                for path, data in skill.files.items()
            ],
        }
