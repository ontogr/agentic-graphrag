"""Settings, working directory and approvals of each MCP session.

A proxy declares its settings and working directory in one request header. The
registry keeps one state per MCP session id, so two sessions on one server see
only their own scope, identity, limits and approvals. Requests without an HTTP
session, such as stdio and in-memory clients, share the state built from the
settings the server was given.
"""

import base64
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import anyio
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ValidationError

from agrag.common.data_models.evidence import FetchOutcome
from agrag.decisions import DecisionTraces
from agrag.evidence import EvidenceView
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory, HistoryRetention
from agrag.mcp_server.settings import McpProfile, McpServerSettings


OWNER_SESSION_HEADER = "x-agrag-session"
MCP_SESSION_HEADER = "mcp-session-id"
_INVALID_DECLARATION = "the session declaration is not valid"
_NO_DECLARATION = "the client declared no session settings"


class SessionDeclaration(BaseModel):
    """The settings and working directory that a proxy sends for its session.

    Attributes:
        settings: The proxy's own settings, validated on the proxy side.
        cwd: The proxy's working directory, against which relative paths resolve.
    """

    settings: McpServerSettings
    cwd: str


def encode_declaration(settings: McpServerSettings, cwd: Path) -> str:
    """Return the header value that declares one session.

    The value is URL-safe base64 of the JSON form, so any path or text fits in
    an ASCII header.
    """
    body = SessionDeclaration(settings=settings, cwd=str(cwd)).model_dump_json()
    return base64.urlsafe_b64encode(body.encode("utf-8")).decode("ascii")


def _decode_declaration(value: str) -> SessionDeclaration:
    """Parse a header value written by ``encode_declaration``."""
    try:
        body = base64.urlsafe_b64decode(value.encode("ascii"))
        return SessionDeclaration.model_validate_json(body)
    except (ValueError, ValidationError):
        raise ToolError(_INVALID_DECLARATION) from None


@dataclass
class SessionState:
    """The settings and approvals that one MCP session holds.

    Attributes:
        settings: Scope, identity, read-only policy and output limits.
        cwd: The directory that relative paths resolve against.
        history: Task history for this session's project and author.
        decisions: Decision traces for this session's project and author.
        retention: History retention for this session's project and author.
        read_document_keys: Keys of the documents that the replies of this
            session showed. Every task write of the session records them on
            its task. The keys stay after the view is replaced.
        read_decision_ids: Ids of the decisions that decision reads of this
            session delivered. Every task write of the session records them on
            its task.
        read_event_refs: Task name and sequence of the events that event reads
            of this session delivered. Every task write of the session records
            the documents behind them on its task.
        read_source_decision_ids: Ids of the decisions that this session read
            in a way that cites their documents, such as a search or a lookup.
            Every task write of the session records the documents behind them.
        fetched_evidence: Complete fetch outcomes used by history and decision
            citation checks. Original text that ``agrag_open`` delivered whole
            adds its outcomes here.
        consulted_evidence: Text-bearing fetch outcomes used to track sources
            read without making them citation-eligible.
        confirmations: Unconsumed approvals for destructive calls, keyed by
            token or call digest. They expire and do not survive a restart.
        consumed_states: Digests of used approvals with their expiry times, so
            they cannot be replayed before they expire.
        evidence_view: The view that gave this session its short ids, or None
            before its first retrieval call. No other session can use it.
        evidence_lock: Held while the view is opened or replaced.
    """

    settings: McpServerSettings
    cwd: Path
    history: ConversationHistory
    decisions: DecisionTraces
    retention: HistoryRetention
    read_document_keys: set[str] = field(default_factory=set)
    read_decision_ids: set[str] = field(default_factory=set)
    read_event_refs: set[tuple[str, int]] = field(default_factory=set)
    read_source_decision_ids: set[str] = field(default_factory=set)
    fetched_evidence: dict[str, Any] = field(default_factory=dict)
    consulted_evidence: dict[tuple[str, int | None], FetchOutcome] = field(
        default_factory=dict
    )
    confirmations: dict[str, Any] = field(default_factory=dict)
    consumed_states: dict[str, float] = field(default_factory=dict)
    evidence_view: EvidenceView | None = None
    evidence_lock: anyio.Lock = field(default_factory=anyio.Lock)


class SessionRegistry:
    """Hold the state of every MCP session that a server serves.

    A session's state is created on its first request, from the declaration
    header of that request. Later requests of the session use the same state,
    so a later header cannot change the scope of a session.
    """

    def __init__(self, store: GraphStore, default_settings: McpServerSettings) -> None:
        """Bind the registry to the store and to the settings of undeclared sessions."""
        self._store = store
        self._default_settings = default_settings
        self._states: dict[str | None, SessionState] = {}

    def state(self, ctx: Context[Any, Any]) -> SessionState:
        """Return the state of the MCP session that sent the current request.

        Args:
            ctx: The request context. Its headers name the session.

        Returns:
            The state of the session.

        Raises:
            ToolError: The request names an HTTP session that declared no
                settings, or its declaration is not valid.
        """
        headers = ctx.headers or {}
        session_id = headers.get(MCP_SESSION_HEADER)
        state = self._states.get(session_id)
        if state is None:
            state = self._open(session_id, headers.get(OWNER_SESSION_HEADER))
            self._states[session_id] = state
        return state

    def profile(self, declaration: str) -> McpProfile:
        """Return the profile that a declaration header asks for.

        Raises:
            ToolError: The declaration is not valid.
        """
        return _decode_declaration(declaration).settings.profile

    def forget(self, session_id: str) -> None:
        """Drop the state of an HTTP session that has ended."""
        self._states.pop(session_id, None)

    def _open(self, session_id: str | None, declaration: str | None) -> SessionState:
        """Build the state of a session from its declaration, or the default."""
        if session_id is None:
            return self._build(self._default_settings, Path.cwd())
        if declaration is None:
            raise ToolError(_NO_DECLARATION)
        parsed = _decode_declaration(declaration)
        return self._build(parsed.settings, Path(parsed.cwd))

    def _build(self, settings: McpServerSettings, cwd: Path) -> SessionState:
        """Create the state of one session with its services and identity."""
        history = ConversationHistory(
            self._store,
            project_id=settings.project_id,
            agent_id=settings.agent_id,
            scope=settings.scope,
        )
        return SessionState(
            settings=settings,
            cwd=cwd,
            history=history,
            decisions=DecisionTraces(
                self._store,
                project_id=settings.project_id,
                agent_id=settings.agent_id,
                scope=settings.scope,
            ),
            retention=HistoryRetention(
                self._store,
                project_id=settings.project_id,
                agent_id=settings.agent_id,
            ),
        )
