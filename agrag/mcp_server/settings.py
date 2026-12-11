"""Trusted settings for the local MCP server.

Scope comes from these settings only. No tool argument can widen it. Settings
restrict access; they never enable a tool.
"""

from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agrag.common.data_models.scope import parse_document_scope
from agrag.graphdb import DEFAULT_GRAPH_STORE, GraphStoreName


class McpServerSettings(BaseSettings):
    """Scope, limits and safety gates of the MCP server.

    Every tool is registered for every client. The document scope and
    ``read_only`` can only restrict what a registered tool does. The server
    starts with all documents in scope and writes enabled.

    Attributes:
        graph_store: The graph store the server reads and writes. Choose
            ``neo4j``, ``falkordb``, or ``relate``. Env: ``MCP_GRAPH_STORE``.
        vector_store: Optional exclusive vector index. None keeps graph-native
            placement. Env: ``MCP_VECTOR_STORE``.
        scope_document_keys: Comma-separated document keys the server may read.
            An entry is an exact key, a folder prefix ending in ``/``, or ``*``
            for every document. Env: ``MCP_SCOPE_DOCUMENT_KEYS``.
        ingest_roots: Comma-separated directories outside the working directory
            that file tools may read. Env: ``MCP_INGEST_ROOTS``.
        source_link_roots: Local directory prefixes mapped to HTTP(S) URL prefixes.
            Env: ``MCP_SOURCE_LINK_ROOTS`` as a JSON object.
        max_hits: The most hits one search returns. Env: ``MCP_MAX_HITS``.
        max_snippet_chars: A second cap that can only shorten the search preview
            of up to 1,200 characters. Env: ``MCP_MAX_SNIPPET_CHARS``.
        max_fetch_chars: The most characters returned for each fetched id. Env:
            ``MCP_MAX_FETCH_CHARS``.
        max_fetch_ids: The most evidence ids one fetch or citation check takes.
            It can only lower the shared cap of 20. Env:
            ``MCP_MAX_FETCH_IDS``.
        max_response_chars: The most characters of one result as sent. Most
            tools send JSON once beside a short text block. Search, fetch, and
            citation-check tools send JSON twice. Env:
            ``MCP_MAX_RESPONSE_CHARS``.
        request_deadline_seconds: The server-side timeout for each tool
            operation. Env: ``MCP_REQUEST_DEADLINE_SECONDS``.
        project_id: Trusted project scope for task and decision operations. Env:
            ``MCP_PROJECT_ID``.
        agent_id: Trusted author for task and decision writes. Env:
            ``MCP_AGENT_ID``.
        read_only: Whether mutation tools refuse every call. Env:
            ``MCP_READ_ONLY``.

    Raises:
        ValueError: The document scope names no document key, or writes are
            enabled with a blank project or agent id.
    """

    model_config = SettingsConfigDict(
        env_prefix="MCP_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    graph_store: GraphStoreName = DEFAULT_GRAPH_STORE
    vector_store: Literal["qdrant", "milvus", "weaviate"] | None = None
    scope_document_keys: str = "*"
    ingest_roots: str = ""
    source_link_roots: dict[str, str] = Field(default_factory=dict)
    max_hits: int = Field(default=10, ge=1)
    max_snippet_chars: int = Field(default=1200, ge=1)
    max_fetch_chars: int = Field(default=4000, ge=1)
    max_fetch_ids: int = Field(default=20, ge=1, le=20)
    max_response_chars: int = Field(default=60000, ge=1)
    request_deadline_seconds: float = Field(default=30.0, gt=0)
    project_id: str = "default"
    agent_id: str = "default"
    read_only: bool = False

    @model_validator(mode="after")
    def _require_scope(self) -> "McpServerSettings":
        """Reject a scope that names no document key."""
        if not self.scope:
            raise ValueError("scope_document_keys must list at least one document key")
        return self

    @model_validator(mode="after")
    def _require_identities_for_writes(self) -> "McpServerSettings":
        """Reject blank trusted identities while writes are enabled."""
        if not self.read_only and (
            not self.project_id.strip() or not self.agent_id.strip()
        ):
            raise ValueError("project_id and agent_id must not be blank")
        return self

    @property
    def scope(self) -> frozenset[str]:
        """The document keys in scope, without blank entries or surrounding spaces."""
        return frozenset(
            key.strip() for key in self.scope_document_keys.split(",") if key.strip()
        )

    def allows_document(self, document_key: str) -> bool:
        """Report whether a document key is visible under the configured scope."""
        parsed = parse_document_scope(self.scope)
        return (
            parsed.all_documents
            or document_key in parsed.keys
            or any(document_key.startswith(prefix) for prefix in parsed.prefixes)
        )

    @property
    def roots(self) -> frozenset[str]:
        """The configured ingestion directories, without blanks or spaces."""
        return frozenset(
            root.strip() for root in self.ingest_roots.split(",") if root.strip()
        )
