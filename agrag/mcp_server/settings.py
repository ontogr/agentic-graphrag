"""Trusted settings for the local MCP server.

Scope comes from these settings only. No tool argument can widen it. Settings
restrict access; they never enable a tool.
"""

from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agrag.common.data_models.scope import parse_document_scope
from agrag.evidence.contract import (
    DEFAULT_REPLY_BYTES,
    DEFAULT_REQUEST_DEADLINE_SECONDS,
)
from agrag.graphdb import DEFAULT_GRAPH_STORE, GraphStoreName


McpProfile = Literal["full", "ingestion", "retrieval-memory"]


class McpServerSettings(BaseSettings):
    """Scope, limits and safety gates of the MCP server.

    The profile decides which tools a client gets. The document scope and
    ``read_only`` can only restrict what a registered tool does. The server
    starts with every tool of its profile, all documents in scope and writes
    enabled.

    Attributes:
        profile: ``full`` serves every tool. ``ingestion`` serves the tools that
            import and maintain documents, the schema and the graph.
            ``retrieval-memory`` serves the tools that answer questions and keep
            tasks and decisions. Both of the narrow profiles accept writes. Env:
            ``MCP_PROFILE``.
        graph_store: The graph store the server reads and writes. Choose
            ``neo4j``, ``falkordb``, or ``relate``. Env: ``MCP_GRAPH_STORE``.
        vector_store: Optional exclusive vector index. None keeps graph-native
            placement. Env: ``MCP_VECTOR_STORE``.
        scope_document_keys: Comma-separated document keys the server may read.
            An entry is an exact key, a folder prefix ending in ``/``, or ``*``
            for every document. Env: ``MCP_SCOPE_DOCUMENT_KEYS``.
        ingest_roots: Comma-separated directories outside the working directory
            that file tools may read. Env: ``MCP_INGEST_ROOTS``.
        max_hits: The most hits a theme search or decision search returns. Env:
            ``MCP_MAX_HITS``.
        max_reply_bytes: The most bytes of one text reply of the retrieval
            tools, as JSON sends it. A longer answer comes in several replies.
            Env: ``MCP_MAX_REPLY_BYTES``.
        max_response_chars: The size limit of one result. A result arrives as
            structured content and as text, so it can take about twice this.
            Most tools limit the UTF-8 bytes of one JSON copy. Env:
            ``MCP_MAX_RESPONSE_CHARS``.
        request_deadline_seconds: The server-side timeout. For the five read
            tools it applies to each store read. For other tools it applies to
            the whole operation. Env: ``MCP_REQUEST_DEADLINE_SECONDS``.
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

    profile: McpProfile = "full"
    graph_store: GraphStoreName = DEFAULT_GRAPH_STORE
    vector_store: Literal["qdrant", "milvus", "weaviate"] | None = None
    scope_document_keys: str = "*"
    ingest_roots: str = ""
    max_hits: int = Field(default=10, ge=1)
    max_response_chars: int = Field(default=1000000, ge=1)
    # Some clients keep only the ends of a printout above 40,000 bytes, and the
    # printout can hold two replies. The lower bound leaves room for four groups.
    max_reply_bytes: int = Field(default=DEFAULT_REPLY_BYTES, ge=4000)
    request_deadline_seconds: float = Field(
        default=DEFAULT_REQUEST_DEADLINE_SECONDS, gt=0
    )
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
