"""Register bounded evidence, history, and decision read tools."""

import asyncio
import json
from typing import Annotated, Any, Literal
from uuid import UUID

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import BaseModel, Field

from agrag.candidates.review import list_candidates as list_candidate_groups
from agrag.candidates.search import search_candidates
from agrag.common.data_models.candidate import CandidateRecord
from agrag.common.data_models.candidate_review import CandidateGroup
from agrag.common.data_models.decision import (
    ConflictList,
    DecisionHit,
    DecisionLookup,
    DecisionPageLookup,
    DecisionReviewList,
    SupportHistoryPage,
)
from agrag.common.data_models.document import DocumentSummary
from agrag.common.data_models.entity_search import EntityResult, ExplorationResult
from agrag.common.data_models.evidence import (
    EvidenceSearchMode,
    SourceState,
    SourceStatus,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.navigation import NavigationRelation, NavigationResult
from agrag.common.data_models.scope import parse_document_scope
from agrag.common.data_models.task import (
    EventLookup,
    EventPage,
    StepPage,
    StepState,
    TaskLookup,
)
from agrag.common.data_models.theme_search import ThemeResult
from agrag.cypher.documents import document_list_query
from agrag.decisions import DecisionTraces
from agrag.embedding.base import Embedder
from agrag.evidence import (
    entity_search as entity_search_evidence,
)
from agrag.evidence import (
    explore_relationships as explore_relationships_evidence,
)
from agrag.evidence import (
    navigate_document_tree as navigate_document_tree_evidence,
)
from agrag.evidence import (
    search_themes as search_themes_evidence,
)
from agrag.evidence._shared import resolve_document_scope
from agrag.evidence.contract import (
    DEFAULT_MAX_EDGES,
    DEFAULT_MAX_NODES,
    DEFAULT_NAV_LIMIT,
    DEFAULT_NAV_MAX_CHARS,
    DEFAULT_SEARCH_LIMIT,
    DEFAULT_SUPPORT_LIMIT,
    DEFAULT_THEME_LIMIT,
    ENTITY_SEARCH,
    EXPLORE_RELATIONSHIPS,
    GET_SCHEMA,
    NAVIGATE_DOCUMENT_TREE,
    SEARCH_THEMES,
    EntityId,
    EvidenceId,
    ExploreBound,
    ExploreDepth,
    Labels,
    NavMaxChars,
    Query,
    RelationTypes,
    SearchLimit,
    SupportLimit,
    ThemeLimit,
)
from agrag.evidence.source_status import source_status as read_source_status
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory
from agrag.mcp_server.attribution import (
    attribute_decision_read,
    attribute_read,
    delivered_decision_ids,
    delivered_document_keys,
)
from agrag.mcp_server.results import bounded_result, bounded_value
from agrag.mcp_server.settings import McpServerSettings
from agrag.retrieval.settings import RetrievalSettings
from agrag.schema.canonical import dump_schema
from agrag.schema.errors import StoredSchemaMissingError, UnknownSchemaNameError
from agrag.schema.formats.owl import loads_owl
from agrag.schema.loader import SHIPPED_SCHEMA_NAMES, load_schema
from agrag.schema.stored import require_stored_schema
from agrag.vectordb.base import VectorStore


_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)


class DocumentListing(SourceStatus):
    """A page of visible documents, or the status of one document."""

    document_key: str = ""
    state: SourceState = SourceState.UNKNOWN
    result: list[DocumentSummary] | None = None


class CandidateList(BaseModel):
    """A page of candidate groups or lexical search hits."""

    result: list[CandidateGroup | CandidateRecord] = Field(default_factory=list)


class SchemaPreview(BaseModel):
    """The canonical schema and warnings from a schema preview."""

    canonical: dict[str, Any] = Field(alias="schema")
    warnings: list[str] = Field(default_factory=list)


def register_evidence_read_tools(
    server: MCPServer,
    store: GraphStore,
    embedder: Embedder,
    settings: McpServerSettings,
    vector_store: VectorStore | None = None,
    *,
    retrieval_settings: RetrievalSettings,
    timeout: float,
    attribution_history: ConversationHistory | None = None,
) -> None:
    """Register scoped evidence search, exploration and navigation tools.

    Args:
        server: MCP server that receives the read tools.
        store: Graph store used by the evidence services.
        settings: Trusted source scope and output limits.
        embedder: Query embedder for entity and theme search.
        vector_store: Optional external vector store for semantic legs.
        retrieval_settings: Fusion and rerank configuration for the searches.
        timeout: Store-read timeout in seconds for each evidence operation.
        attribution_history: Service used to persist delivered reads on a task,
            or None when the server has no writable history.
    """

    @server.tool(
        annotations=_READ_ONLY,
        description=ENTITY_SEARCH,
    )
    async def entity_search(  # noqa: PLR0917
        query: Query,
        labels: Labels = None,
        mode: EvidenceSearchMode = EvidenceSearchMode.HYBRID,
        limit: SearchLimit = DEFAULT_SEARCH_LIMIT,
        support_limit: SupportLimit = DEFAULT_SUPPORT_LIMIT,
        task_name: str | None = None,
    ) -> Annotated[CallToolResult, EntityResult]:
        """Find entities using only the configured document scope."""
        return await _bounded_attributed(
            settings,
            _schema_aware(
                entity_search_evidence(
                    store,
                    embedder,
                    query,
                    scope=settings.scope,
                    labels=labels,
                    mode=mode,
                    limit=min(limit, settings.max_hits),
                    support_limit=support_limit,
                    vector_store=vector_store,
                    settings=retrieval_settings,
                    timeout=timeout,
                )
            ),
            task_name=task_name,
            history=attribution_history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=EXPLORE_RELATIONSHIPS,
    )
    async def explore_relationships(  # noqa: PLR0917
        entity_id: EntityId,
        depth: ExploreDepth = 1,
        relation_types: RelationTypes = None,
        max_nodes: ExploreBound = DEFAULT_MAX_NODES,
        max_edges: ExploreBound = DEFAULT_MAX_EDGES,
        task_name: str | None = None,
    ) -> Annotated[CallToolResult, ExplorationResult]:
        """Explore relations without allowing the caller to widen source scope."""
        return await _bounded_attributed(
            settings,
            _schema_aware(
                explore_relationships_evidence(
                    store,
                    entity_id,
                    scope=settings.scope,
                    depth=depth,
                    relation_types=relation_types,
                    max_nodes=max_nodes,
                    max_edges=max_edges,
                    timeout=timeout,
                )
            ),
            task_name=task_name,
            history=attribution_history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=NAVIGATE_DOCUMENT_TREE,
    )
    async def navigate_document_tree(
        evidence_id: EvidenceId,
        relation: NavigationRelation,
        limit: SearchLimit = DEFAULT_NAV_LIMIT,
        max_chars: NavMaxChars = DEFAULT_NAV_MAX_CHARS,
        task_name: str | None = None,
    ) -> Annotated[CallToolResult, NavigationResult]:
        """Read neighboring passages within the trusted document scope."""
        return await _bounded_attributed(
            settings,
            navigate_document_tree_evidence(
                store,
                evidence_id,
                relation,
                scope=settings.scope,
                limit=limit,
                max_chars=max_chars,
                timeout=timeout,
            ),
            task_name=task_name,
            history=attribution_history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=SEARCH_THEMES,
    )
    async def search_themes(
        query: Query,
        limit: ThemeLimit = DEFAULT_THEME_LIMIT,
        support_limit: SupportLimit = DEFAULT_SUPPORT_LIMIT,
        task_name: str | None = None,
    ) -> Annotated[CallToolResult, ThemeResult]:
        """Find themes using only the configured document scope."""
        return await _bounded_attributed(
            settings,
            _schema_aware(
                search_themes_evidence(
                    store,
                    embedder,
                    query,
                    scope=settings.scope,
                    limit=min(limit, settings.max_hits),
                    support_limit=support_limit,
                    vector_store=vector_store,
                    settings=retrieval_settings,
                    timeout=timeout,
                )
            ),
            task_name=task_name,
            history=attribution_history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=GET_SCHEMA,
    )
    async def get_schema() -> Annotated[CallToolResult, GraphSchema]:
        """Return the schema currently stored in the graph."""
        return await _bounded(settings, _schema_aware(require_stored_schema(store)))


def register_history_read_tools(
    server: MCPServer, store: GraphStore, settings: McpServerSettings
) -> None:
    """Register task-history and decision reads in the configured project.

    Args:
        server: MCP server that receives the read tools.
        store: Graph store used by the history and decision services.
        settings: Trusted project identity and output limits.
    """
    history = ConversationHistory(
        store,
        project_id=settings.project_id,
        agent_id=settings.agent_id,
        scope=settings.scope,
    )
    decisions = DecisionTraces(
        store,
        project_id=settings.project_id,
        agent_id=settings.agent_id,
        scope=settings.scope,
    )

    @server.tool(
        annotations=_READ_ONLY,
        description="Read the bounded task resume view in the configured project.",
    )
    async def get_task(
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
    ) -> Annotated[CallToolResult, TaskLookup]:
        """Return task state without event bodies."""
        return await _bounded_decision_read(
            settings, history.get_task(task_name), task_name=task_name, history=history
        )

    @server.tool(
        annotations=_READ_ONLY,
        description="List bounded events for a task after a sequence number.",
    )
    async def list_events(
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        after_seq: Annotated[int, Field(ge=0)] = 0,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> Annotated[CallToolResult, EventPage]:
        """Return task events in sequence order."""
        return await _bounded(
            settings,
            history.list_events(task_name, after_seq=after_seq, limit=limit),
        )

    @server.tool(
        annotations=_READ_ONLY,
        description="Fetch one event by task name and sequence number.",
    )
    async def fetch_event(
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        seq: Annotated[int, Field(ge=1)],
    ) -> Annotated[CallToolResult, EventLookup]:
        """Return exactly the requested event, or not-found."""
        return await _bounded(settings, history.fetch_event(task_name, seq))

    @server.tool(
        annotations=_READ_ONLY, description="Read one bounded page of task steps."
    )
    async def list_steps(
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        state: StepState,
        after_name: Annotated[str | None, Field(max_length=200)] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> Annotated[CallToolResult, StepPage]:
        """Return steps in one state, with a continuation cursor."""
        return await _bounded(
            settings,
            history.list_steps(task_name, state, after_name=after_name, limit=limit),
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Find same-project decisions as precedents. Results do not imply "
            "applicability."
        ),
    )
    async def search_decisions(
        query: Annotated[str, Field(min_length=1, max_length=1000)],
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
        task_name: Annotated[str | None, Field(max_length=200)] = None,
    ) -> Annotated[CallToolResult, list[DecisionHit]]:
        """Search decisions in the configured project."""
        return await _bounded_decision_read(
            settings,
            decisions.search_decisions(query, limit=min(limit, settings.max_hits)),
            task_name=task_name,
            history=history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description="List active cross-task conflicts in the configured project.",
    )
    async def list_conflicts() -> Annotated[CallToolResult, ConflictList]:
        """Return same-choice decisions with different conclusions."""
        return await _bounded(settings, decisions.list_conflicts())

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Fetch one decision by id only when it belongs to the configured project."
        ),
    )
    async def get_decision(
        decision_id: UUID,
        task_name: Annotated[str | None, Field(max_length=200)] = None,
    ) -> Annotated[CallToolResult, DecisionLookup]:
        """Return a project-scoped decision lookup."""
        return await _bounded_decision_read(
            settings,
            decisions.get_decision(decision_id),
            task_name=task_name,
            history=history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description="Read one page of original and refreshed decision supports.",
    )
    async def list_support_history(
        decision_id: UUID,
        after_ordinal: int = -1,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> Annotated[CallToolResult, SupportHistoryPage]:
        """Return original evidence identities and review transitions."""
        return await _bounded(
            settings,
            decisions.list_support_history(
                decision_id, after_ordinal=after_ordinal, limit=limit
            ),
        )

    @server.tool(
        annotations=_READ_ONLY,
        description="List a task's decisions and lifecycle history.",
    )
    async def list_decisions(
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
    ) -> Annotated[CallToolResult, DecisionPageLookup]:
        """Return bounded decisions and their support history for one task."""
        return await _bounded_decision_read(
            settings,
            decisions.list_decisions(task_name),
            task_name=task_name,
            history=history,
        )

    @server.tool(
        annotations=_READ_ONLY, description="List active decisions that need review."
    )
    async def list_decisions_for_review(
        task_name: Annotated[str | None, Field(max_length=200)] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> Annotated[CallToolResult, DecisionReviewList]:
        """Return decisions needing review, optionally limited to one task."""
        return await _bounded_decision_read(
            settings,
            decisions.list_decisions_for_review(task_name=task_name, limit=limit),
            task_name=task_name,
            history=history,
        )


def _in_scope(scope: frozenset[str], document_key: str) -> bool:
    """Report whether a document key is visible under the configured scope."""
    parsed = parse_document_scope(scope)
    return (
        parsed.all_documents
        or document_key in parsed.keys
        or any(document_key.startswith(prefix) for prefix in parsed.prefixes)
    )


def _check_extends(value: Any) -> None:
    """Reject extends values that could make the schema loader read a file."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "extends":
                _check_extends_value(item)
            else:
                _check_extends(item)
    elif isinstance(value, list):
        for item in value:
            _check_extends(item)


def _check_extends_value(value: Any) -> None:
    """Allow only a shipped name or inline JSON as an extends value."""
    if value is None:
        return
    if isinstance(value, (dict, list)):
        _check_extends(value)
        return
    if isinstance(value, str):
        text = value.strip()
        if text in SHIPPED_SCHEMA_NAMES:
            return
        if not text.startswith(("{", "[")):
            raise ToolError("schema extends must be a shipped name or inline JSON")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ToolError(f"invalid inline schema extends: {exc.msg}") from None
        _check_extends(parsed)
        return
    raise ToolError("schema extends must be a shipped name or inline JSON")


def _inline_schema_source(source: str) -> str | dict[str, Any] | list[Any]:
    """Accept only a shipped schema name or in-memory JSON from a client."""
    text = source.strip()
    if text in SHIPPED_SCHEMA_NAMES:
        return text
    if not text.startswith(("{", "[")):
        raise ToolError("schema source must be a shipped name or inline JSON")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ToolError(f"invalid inline schema JSON: {exc.msg}") from None
    if not isinstance(parsed, (dict, list)):
        raise ToolError("inline schema JSON must be an object or a list")
    _check_extends(parsed)
    return parsed


def register_resource_read_tools(
    server: MCPServer,
    store: GraphStore,
    settings: McpServerSettings,
) -> None:
    """Register document, candidate and schema preview tools.

    Args:
        server: MCP server that receives the read tools.
        store: Graph store used by the document and candidate reads.
        settings: Trusted scope and output limits.
    """

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "List stored documents, or return the status of one document key. "
            "Keys outside the configured scope are refused."
        ),
    )
    async def list_documents(
        document_key: Annotated[str | None, Field(max_length=1000)] = None,
    ) -> Annotated[CallToolResult, DocumentListing]:
        """List visible documents or read the status of one visible key."""
        if document_key is not None:
            if not _in_scope(settings.scope, document_key):
                raise ToolError("the document key is outside the configured scope")
            return await _bounded(settings, read_source_status(store, document_key))
        rows = await store.execute_read(document_list_query(), {})
        summaries = [
            DocumentSummary.model_validate(row)
            for row in rows
            if row.get("document_key")
            and _in_scope(settings.scope, row["document_key"])
        ]
        return bounded_value(settings.max_response_chars, summaries)

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "List candidate groups from documents in scope, optionally "
            "filtered by a word query. The result is bounded by the "
            "configured response limit."
        ),
    )
    async def list_candidates(
        query: Annotated[str | None, Field(max_length=500)] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 100,
        skip: Annotated[int, Field(ge=0)] = 0,
    ) -> Annotated[CallToolResult, CandidateList]:
        """List candidates without letting the caller widen document scope."""
        resolved = await resolve_document_scope(
            store, settings.scope, timeout=settings.request_deadline_seconds
        )
        scope_ids = None if resolved.all_documents else resolved.node_ids
        if query:
            operation = search_candidates(
                store, query, limit=min(limit, settings.max_hits), scope_ids=scope_ids
            )
        else:
            operation = list_candidate_groups(
                store, limit=limit, skip=skip, scope_ids=scope_ids
            )
        return await _bounded(settings, operation)

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Preview a schema source without writing it. Accepts a shipped "
            "schema name, inline canonical JSON, or OWL/RDFS Turtle text. "
            "Paths are not accepted."
        ),
    )
    async def preview_schema_source(
        source_type: Literal["agrag", "owl"],
        source: Annotated[str, Field(min_length=1, max_length=200_000)],
    ) -> Annotated[CallToolResult, SchemaPreview]:
        """Return the canonical form and warnings for an in-memory schema source."""
        source_value = (
            _inline_schema_source(source) if source_type == "agrag" else source
        )
        try:
            if source_type == "owl":
                imported = loads_owl(source)
                canonical = dump_schema(imported.schema)
                warnings = list(imported.warnings)
            else:
                canonical = dump_schema(load_schema(source_value))
                warnings = []
        except ToolError:
            raise
        except Exception as error:
            raise ToolError(f"could not preview the schema source: {error}") from None
        return bounded_value(
            settings.max_response_chars, {"schema": canonical, "warnings": warnings}
        )


async def _schema_aware(operation: Any) -> Any:
    """Await a schema-dependent read, turning schema errors into tool errors.

    The message carries the declared names or the way to set a schema, so the
    client can repair the call. Other failures keep their normal handling.
    """
    try:
        return await operation
    except (UnknownSchemaNameError, StoredSchemaMissingError) as exc:
        raise ToolError(str(exc)) from None


async def _bounded(settings: McpServerSettings, operation: Any) -> CallToolResult:
    """Bound one read against the configured deadline and response size."""
    return await bounded_result(
        settings.request_deadline_seconds, settings.max_response_chars, operation
    )


async def _bounded_decision_read(
    settings: McpServerSettings,
    operation: Any,
    *,
    task_name: str | None,
    history: ConversationHistory,
) -> CallToolResult:
    """Bound a decision read, then attribute only the decisions delivered."""
    try:
        async with asyncio.timeout(settings.request_deadline_seconds):
            value = await operation
            response = bounded_value(settings.max_response_chars, value)
            await attribute_decision_read(
                history, task_name, delivered_decision_ids(value)
            )
    except TimeoutError:
        raise ToolError("tool operation deadline exceeded") from None
    return response


async def _bounded_attributed(
    settings: McpServerSettings,
    operation: Any,
    *,
    task_name: str | None,
    history: ConversationHistory | None,
) -> CallToolResult:
    """Bound a read, then attribute only the passages that were delivered."""
    try:
        async with asyncio.timeout(settings.request_deadline_seconds):
            value = await operation
            response = bounded_value(settings.max_response_chars, value)
            await attribute_read(history, task_name, delivered_document_keys(value))
    except TimeoutError:
        raise ToolError("tool operation deadline exceeded") from None
    return response
