"""Register bounded evidence, history, decision and graph read tools."""

import asyncio
import json
from collections.abc import Iterable
from typing import Annotated, Any, Literal
from uuid import UUID

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import BaseModel, Field

from agrag.candidates.patch import candidate_patch
from agrag.candidates.review import CandidateQuery
from agrag.candidates.review import list_candidates as list_candidate_groups
from agrag.candidates.search import search_candidates
from agrag.common.data_models.candidate import CandidateRecord
from agrag.common.data_models.candidate_review import CandidateGroup, SchemaPatch
from agrag.common.data_models.decision import (
    ConflictList,
    DecisionLookup,
    DecisionPageLookup,
    DecisionReviewList,
    DecisionSearchResult,
    SupportHistoryPage,
)
from agrag.common.data_models.document import DocumentSummary
from agrag.common.data_models.entity_search import EntityResult, ExplorationResult
from agrag.common.data_models.evidence import (
    EvidenceSearchMode,
    SourceState,
    SourceStatus,
)
from agrag.common.data_models.navigation import NavigationRelation, NavigationResult
from agrag.common.data_models.owner_readiness import OwnerReadinessState
from agrag.common.data_models.resolved_entity import MatchBlock, MatchRecord
from agrag.common.data_models.task import (
    EventLookup,
    EventPage,
    StepPage,
    StepState,
    TaskLookup,
)
from agrag.common.data_models.theme_search import ThemeResult
from agrag.cypher.documents import document_list_query
from agrag.cypher.evidence import entity_mentions_query
from agrag.embedding.base import Embedder, EmbeddingUnavailableError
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
from agrag.evidence.run_status import attach_run_statuses
from agrag.evidence.source_status import source_status as read_source_status
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory
from agrag.ingestion.community import (
    CommunityDetectionMissingExtraError,
    detect_communities,
)
from agrag.ingestion.reports.community_detection_report import CommunityDetectionReport
from agrag.ingestion.resolved_entities import (
    list_match_blocks as read_match_blocks,
)
from agrag.ingestion.resolved_entities import (
    list_matches as read_matches,
)
from agrag.mcp_server.attribution import (
    attribute_decision_read,
    attribute_read,
    delivered_decision_ids,
    delivered_document_keys,
)
from agrag.mcp_server.jobs import JobManager
from agrag.mcp_server.results import bounded_result, bounded_value
from agrag.mcp_server.sessions import SessionRegistry
from agrag.mcp_server.settings import McpServerSettings
from agrag.retrieval.settings import RetrievalSettings
from agrag.schema.canonical import dump_schema
from agrag.schema.errors import StoredSchemaMissingError, UnknownSchemaNameError
from agrag.schema.formats.json_schema import to_json_schema
from agrag.schema.formats.jsonld import to_jsonld
from agrag.schema.formats.owl import loads_owl
from agrag.schema.formats.shacl import to_shacl
from agrag.schema.loader import SHIPPED_SCHEMA_NAMES, load_schema
from agrag.schema.stored import require_stored_schema
from agrag.vectordb.base import VectorStore


_READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

SchemaFormat = Literal["canonical", "json_schema", "jsonld", "shacl"]
MatchKind = Literal["active", "blocks"]
CandidateListKind = Literal["groups", "hits"]
_PATCH_CANDIDATE_LIMIT = 500


class DocumentList(SourceStatus):
    """The visible documents, or the status of one document.

    Attributes:
        embedding: The embedding readiness of the owner that answered.
        documents: The visible documents. Set only when the request names no
            document key.
    """

    document_key: str = ""
    state: SourceState = SourceState.UNKNOWN
    embedding: OwnerReadinessState
    documents: list[DocumentSummary] | None = None


class CandidateList(BaseModel):
    """A page of candidate groups or lexical search hits.

    Attributes:
        kind: Whether the items are candidate groups or lexical search hits.
        candidates: The groups or hits of this page.
        next_offset: The ``offset`` that fetches the next page of groups, or
            None when no group follows or the reply holds search hits.
    """

    kind: CandidateListKind
    candidates: list[CandidateGroup | CandidateRecord] = Field(default_factory=list)
    next_offset: int | None = None


class SchemaPreview(BaseModel):
    """The canonical schema and warnings from a schema preview."""

    canonical: dict[str, Any] = Field(alias="schema")
    warnings: list[str] = Field(default_factory=list)


class SchemaView(BaseModel):
    """The stored schema rendered in one export format."""

    schema_format: SchemaFormat
    rendered: dict[str, Any] | str = Field(alias="schema")


class MatchList(BaseModel):
    """A bounded page of committed matches or keep apart blocks.

    Attributes:
        kind: Whether the rows are active matches or keep apart blocks.
        matches: The rows of this page, in sort-key order.
        next_after_key: The ``after_key`` that fetches the next page, or None
            when the page is short and no rows follow.
    """

    kind: MatchKind
    matches: list[MatchRecord | MatchBlock] = Field(default_factory=list)
    next_after_key: tuple[str, str] | None = None


def register_evidence_read_tools(
    server: MCPServer,
    store: GraphStore,
    embedder: Embedder,
    sessions: SessionRegistry,
    vector_store: VectorStore | None = None,
    *,
    retrieval_settings: RetrievalSettings,
) -> None:
    """Register scoped evidence search, exploration and navigation tools.

    Args:
        server: MCP server that receives the read tools.
        store: Graph store used by the evidence services.
        sessions: Per-session scope, output limits and attribution history.
        embedder: Query embedder for entity and theme search.
        vector_store: Optional external vector store for semantic legs.
        retrieval_settings: Fusion and rerank configuration for the searches.
    """

    @server.tool(
        annotations=_READ_ONLY,
        description=ENTITY_SEARCH,
    )
    async def entity_search(  # noqa: PLR0917
        ctx: Context[Any, Any],
        query: Query,
        labels: Labels = None,
        mode: EvidenceSearchMode = EvidenceSearchMode.HYBRID,
        limit: SearchLimit = DEFAULT_SEARCH_LIMIT,
        support_limit: SupportLimit = DEFAULT_SUPPORT_LIMIT,
        attribute_to_task: str | None = None,
    ) -> Annotated[CallToolResult, EntityResult]:
        """Find entities using only the configured document scope."""
        state = sessions.state(ctx)
        settings = state.settings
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
                    timeout=settings.request_deadline_seconds,
                )
            ),
            task_name=attribute_to_task,
            history=state.attribution_history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=EXPLORE_RELATIONSHIPS,
    )
    async def explore_relationships(  # noqa: PLR0917
        ctx: Context[Any, Any],
        entity_id: EntityId,
        depth: ExploreDepth = 1,
        relation_types: RelationTypes = None,
        max_nodes: ExploreBound = DEFAULT_MAX_NODES,
        max_edges: ExploreBound = DEFAULT_MAX_EDGES,
        attribute_to_task: str | None = None,
    ) -> Annotated[CallToolResult, ExplorationResult]:
        """Explore relations without allowing the caller to widen source scope."""
        state = sessions.state(ctx)
        settings = state.settings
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
                    timeout=settings.request_deadline_seconds,
                )
            ),
            task_name=attribute_to_task,
            history=state.attribution_history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=NAVIGATE_DOCUMENT_TREE,
    )
    async def navigate_document_tree(  # noqa: PLR0917
        ctx: Context[Any, Any],
        evidence_id: EvidenceId,
        relation: NavigationRelation,
        limit: SearchLimit = DEFAULT_NAV_LIMIT,
        max_chars: NavMaxChars = DEFAULT_NAV_MAX_CHARS,
        attribute_to_task: str | None = None,
    ) -> Annotated[CallToolResult, NavigationResult]:
        """Read neighboring passages within the trusted document scope."""
        state = sessions.state(ctx)
        settings = state.settings
        return await _bounded_attributed(
            settings,
            navigate_document_tree_evidence(
                store,
                evidence_id,
                relation,
                scope=settings.scope,
                limit=limit,
                max_chars=max_chars,
                timeout=settings.request_deadline_seconds,
            ),
            task_name=attribute_to_task,
            history=state.attribution_history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=SEARCH_THEMES,
    )
    async def search_themes(
        ctx: Context[Any, Any],
        query: Query,
        limit: ThemeLimit = DEFAULT_THEME_LIMIT,
        support_limit: SupportLimit = DEFAULT_SUPPORT_LIMIT,
        attribute_to_task: str | None = None,
    ) -> Annotated[CallToolResult, ThemeResult]:
        """Find themes using only the configured document scope."""
        state = sessions.state(ctx)
        settings = state.settings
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
                    timeout=settings.request_deadline_seconds,
                )
            ),
            task_name=attribute_to_task,
            history=state.attribution_history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Return the stored schema in the requested export format: canonical "
            "JSON, JSON Schema, JSON-LD, or SHACL Turtle."
        ),
    )
    async def get_schema(
        ctx: Context[Any, Any],
        schema_format: SchemaFormat = "canonical",
    ) -> Annotated[CallToolResult, SchemaView]:
        """Return the stored schema in one of four export formats."""
        state = sessions.state(ctx)
        settings = state.settings
        schema = await _schema_aware(require_stored_schema(store))
        if schema_format == "canonical":
            exported: dict[str, Any] | str = dump_schema(schema)
        elif schema_format == "json_schema":
            exported = to_json_schema(schema)
        elif schema_format == "jsonld":
            exported = to_jsonld(schema)
        else:
            exported = to_shacl(schema)
        return bounded_value(
            settings.max_response_chars,
            {"schema_format": schema_format, "schema": exported},
        )


def register_history_read_tools(
    server: MCPServer, store: GraphStore, sessions: SessionRegistry
) -> None:
    """Register task-history and decision reads in each session's project.

    Args:
        server: MCP server that receives the read tools.
        store: Graph store used by the history and decision services.
        sessions: Per-session project identity and output limits.
    """

    @server.tool(
        annotations=_READ_ONLY,
        description="Read the bounded task resume view in the configured project.",
    )
    async def get_task(
        ctx: Context[Any, Any],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
    ) -> Annotated[CallToolResult, TaskLookup]:
        """Return task state without event bodies."""
        state = sessions.state(ctx)
        settings = state.settings
        return await _bounded_decision_read(
            settings,
            state.history.get_task(task_name),
            task_name=task_name,
            history=state.history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description="List bounded events for a task after a sequence number.",
    )
    async def list_events(
        ctx: Context[Any, Any],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        after_sequence: Annotated[int | None, Field(ge=0)] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> Annotated[CallToolResult, EventPage]:
        """Return task events in sequence order."""
        state = sessions.state(ctx)
        settings = state.settings
        return await _bounded(
            settings,
            state.history.list_events(
                task_name, after_sequence=after_sequence, limit=limit
            ),
        )

    @server.tool(
        annotations=_READ_ONLY,
        description="Fetch one event by task name and sequence number.",
    )
    async def fetch_event(
        ctx: Context[Any, Any],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        sequence: Annotated[int, Field(ge=1)],
    ) -> Annotated[CallToolResult, EventLookup]:
        """Return exactly the requested event, or not-found."""
        state = sessions.state(ctx)
        settings = state.settings
        return await _bounded(settings, state.history.fetch_event(task_name, sequence))

    @server.tool(
        annotations=_READ_ONLY, description="Read one bounded page of task steps."
    )
    async def list_steps(
        ctx: Context[Any, Any],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        state: StepState,
        after_name: Annotated[str | None, Field(max_length=200)] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
    ) -> Annotated[CallToolResult, StepPage]:
        """Return steps in one state, with a continuation cursor."""
        session = sessions.state(ctx)
        settings = session.settings
        return await _bounded(
            settings,
            session.history.list_steps(
                task_name, state, after_name=after_name, limit=limit
            ),
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Find same-project decisions as precedents. Results do not imply "
            "applicability."
        ),
    )
    async def search_decisions(
        ctx: Context[Any, Any],
        query: Annotated[str, Field(min_length=1, max_length=1000)],
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
        attribute_to_task: Annotated[str | None, Field(max_length=200)] = None,
    ) -> Annotated[CallToolResult, DecisionSearchResult]:
        """Search decisions in the configured project."""
        state = sessions.state(ctx)
        settings = state.settings

        async def search() -> DecisionSearchResult:
            hits = await state.decisions.search_decisions(
                query, limit=min(limit, settings.max_hits)
            )
            return DecisionSearchResult(hits=hits)

        return await _bounded_decision_read(
            settings,
            search(),
            task_name=attribute_to_task,
            history=state.history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "List active cross-task conflicts in the configured project, one page "
            "of choice keys at a time. Pass next_after_choice_key as "
            "after_choice_key to read the next page."
        ),
    )
    async def list_conflicts(
        ctx: Context[Any, Any],
        after_choice_key: Annotated[str | None, Field(max_length=200)] = None,
    ) -> Annotated[CallToolResult, ConflictList]:
        """Return same-choice decisions with different conclusions."""
        state = sessions.state(ctx)
        settings = state.settings
        return await _bounded(
            settings,
            state.decisions.list_conflicts(after_choice_key=after_choice_key),
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Fetch one decision by id only when it belongs to the configured project."
        ),
    )
    async def get_decision(
        ctx: Context[Any, Any],
        decision_id: UUID,
        attribute_to_task: Annotated[str | None, Field(max_length=200)] = None,
    ) -> Annotated[CallToolResult, DecisionLookup]:
        """Return a project-scoped decision lookup."""
        state = sessions.state(ctx)
        settings = state.settings
        return await _bounded_decision_read(
            settings,
            state.decisions.get_decision(decision_id),
            task_name=attribute_to_task,
            history=state.history,
        )

    @server.tool(
        annotations=_READ_ONLY,
        description="Read one page of original and refreshed decision supports.",
    )
    async def list_support_history(
        ctx: Context[Any, Any],
        decision_id: UUID,
        after_ordinal: Annotated[int | None, Field(ge=0)] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> Annotated[CallToolResult, SupportHistoryPage]:
        """Return original evidence identities and review transitions."""
        state = sessions.state(ctx)
        settings = state.settings
        return await _bounded(
            settings,
            state.decisions.list_support_history(
                decision_id, after_ordinal=after_ordinal, limit=limit
            ),
        )

    @server.tool(
        annotations=_READ_ONLY,
        description="List a task's decisions and lifecycle history.",
    )
    async def list_decisions(
        ctx: Context[Any, Any],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
    ) -> Annotated[CallToolResult, DecisionPageLookup]:
        """Return bounded decisions and their support history for a task."""
        state = sessions.state(ctx)
        settings = state.settings
        return await _bounded_decision_read(
            settings,
            state.decisions.list_decisions(task_name),
            task_name=task_name,
            history=state.history,
        )

    @server.tool(
        annotations=_READ_ONLY, description="List active decisions that need review."
    )
    async def list_decisions_for_review(
        ctx: Context[Any, Any],
        task_name: Annotated[str | None, Field(max_length=200)] = None,
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> Annotated[CallToolResult, DecisionReviewList]:
        """Return decisions needing review, optionally limited to one task."""
        state = sessions.state(ctx)
        settings = state.settings
        return await _bounded_decision_read(
            settings,
            state.decisions.list_decisions_for_review(
                task_name=task_name, limit=limit, offset=offset
            ),
            task_name=task_name,
            history=state.history,
        )


def _match_key(row: MatchRecord | MatchBlock) -> tuple[str, str]:
    """Return the keyset cursor of one match or keep apart block row."""
    if isinstance(row, MatchBlock):
        return (row.created_at.isoformat(), str(row.match_id))
    return (row.decided_at.isoformat(), str(row.match_id))


async def _await_with_deadline(settings: McpServerSettings, operation: Any) -> Any:
    """Await one read within the configured deadline."""
    try:
        async with asyncio.timeout(settings.request_deadline_seconds):
            return await operation
    except TimeoutError:
        raise ToolError("tool operation deadline exceeded") from None


async def _visible_entity_ids(
    store: GraphStore,
    settings: McpServerSettings,
    entity_ids: Iterable[UUID],
) -> frozenset[str]:
    """Return the ids of entities with a current mention in the document scope."""
    ids = sorted({str(value) for value in entity_ids})
    if not ids:
        return frozenset()
    resolved = await resolve_document_scope(
        store, settings.scope, timeout=settings.request_deadline_seconds
    )
    if resolved.all_documents:
        return frozenset(ids)
    rows = await store.execute_read(
        entity_mentions_query(),
        {
            "entity_ids": ids,
            "scope_ids": sorted(resolved.node_ids),
            "all_documents": False,
            "support_limit": 1,
        },
        timeout=settings.request_deadline_seconds,
    )
    return frozenset(str(row["entity_id"]) for row in rows if row.get("visible"))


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


def register_resource_read_tools(  # noqa: PLR0915
    server: MCPServer,
    store: GraphStore,
    embedder: Embedder,
    sessions: SessionRegistry,
    jobs: JobManager,
) -> None:
    """Register document, candidate, match, community and schema read tools.

    Args:
        server: MCP server that receives the read tools.
        store: Graph store used by the document and graph reads.
        embedder: Passed to the community dry run, which never embeds anything.
        sessions: Per-session scope and output limits.
        jobs: The manager whose embedding readiness the replies report.
    """

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Without document_key, list the visible documents in `documents`. "
            "With document_key, return that document's status and leave "
            "`documents` unset. Keys outside the configured scope are refused."
        ),
    )
    async def list_documents(
        ctx: Context[Any, Any],
        document_key: Annotated[str | None, Field(max_length=1000)] = None,
    ) -> Annotated[CallToolResult, DocumentList]:
        """List visible documents, or read the status of one visible key.

        Without a key, the reply holds the visible documents in ``documents``.
        With a key, the reply holds that document's status and ``documents`` is
        unset.
        """
        state = sessions.state(ctx)
        settings = state.settings
        if document_key is not None:
            if not settings.allows_document(document_key):
                raise ToolError("the document key is outside the configured scope")

            async def read_one() -> DocumentList:
                status = await read_source_status(store, document_key)
                return DocumentList(
                    **status.model_dump(), embedding=jobs.embedding_state
                )

            return await _bounded(settings, read_one())
        rows = await store.execute_read(document_list_query(), {})
        summaries = [
            DocumentSummary.model_validate(row)
            for row in rows
            if row.get("document_key") and settings.allows_document(row["document_key"])
        ]
        summaries = await attach_run_statuses(store, summaries)
        listing = DocumentList(embedding=jobs.embedding_state, documents=summaries)
        return bounded_value(settings.max_response_chars, listing)

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "List candidate groups from documents in scope, optionally "
            "filtered by a word query. The result is bounded by the "
            "configured response limit."
        ),
    )
    async def list_candidates(
        ctx: Context[Any, Any],
        query: Annotated[str | None, Field(max_length=500)] = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 100,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> Annotated[CallToolResult, CandidateList]:
        """List candidates without letting the caller widen document scope.

        A word query returns the lexical hits without paging. Without a query,
        pass next_offset as offset to read the next page of groups.
        """
        state = sessions.state(ctx)
        settings = state.settings
        resolved = await resolve_document_scope(
            store, settings.scope, timeout=settings.request_deadline_seconds
        )
        scope_ids = None if resolved.all_documents else resolved.node_ids

        async def page() -> CandidateList:
            if query:
                hits = await search_candidates(
                    store,
                    query,
                    limit=min(limit, settings.max_hits),
                    scope_ids=scope_ids,
                )
                return CandidateList(kind="hits", candidates=hits)
            groups = await list_candidate_groups(
                store, limit=limit + 1, offset=offset, scope_ids=scope_ids
            )
            more = len(groups) > limit
            return CandidateList(
                kind="groups",
                candidates=groups[:limit],
                next_offset=offset + limit if more else None,
            )

        return await _bounded(settings, page())

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Preview a schema source without writing it. Accepts a shipped "
            "schema name, inline canonical JSON, or OWL/RDFS Turtle text. "
            "Paths are not accepted."
        ),
    )
    async def preview_schema_source(
        ctx: Context[Any, Any],
        source_type: Literal["canonical", "owl"],
        schema_source: Annotated[str, Field(min_length=1, max_length=200_000)],
    ) -> Annotated[CallToolResult, SchemaPreview]:
        """Return the canonical form and warnings for an in-memory schema source."""
        state = sessions.state(ctx)
        settings = state.settings
        source_value = (
            _inline_schema_source(schema_source)
            if source_type == "canonical"
            else schema_source
        )
        try:
            if source_type == "owl":
                imported = loads_owl(schema_source)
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

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "List committed match decisions or keep apart blocks. Rows whose "
            "endpoints are outside the document scope are hidden."
        ),
    )
    async def list_matches(
        ctx: Context[Any, Any],
        kind: MatchKind = "active",
        entity_id: UUID | None = None,
        limit: Annotated[int, Field(ge=1, le=500)] = 100,
        after_key: tuple[str, str] | None = None,
    ) -> Annotated[CallToolResult, MatchList]:
        """List scoped matches or blocks without changing either.

        Pass next_after_key as after_key to read the next page. The cursor is
        the sort key of the last row returned, so rows hidden by scope are
        skipped on the next page.
        """
        state = sessions.state(ctx)
        settings = state.settings
        if kind == "blocks" and entity_id is not None:
            raise ToolError("entity_id applies only to active matches")

        async def scan() -> list[MatchRecord | MatchBlock]:
            cursor = after_key
            kept: list[MatchRecord | MatchBlock] = []
            while len(kept) < limit:
                operation = (
                    read_match_blocks(store, limit=limit, after_key=cursor)
                    if kind == "blocks"
                    else read_matches(
                        store, entity_id=entity_id, limit=limit, after_key=cursor
                    )
                )
                rows = await operation
                if not rows:
                    break
                visible = await _visible_entity_ids(
                    store,
                    settings,
                    (
                        endpoint
                        for row in rows
                        for endpoint in (row.entity_a_id, row.entity_b_id)
                    ),
                )
                kept.extend(
                    row
                    for row in rows
                    if str(row.entity_a_id) in visible
                    and str(row.entity_b_id) in visible
                )
                cursor = _match_key(rows[-1])
                if len(rows) < limit:
                    break
            return kept[:limit]

        matches = await _await_with_deadline(settings, scan())
        return bounded_value(
            settings.max_response_chars,
            MatchList(
                kind=kind,
                matches=matches,
                next_after_key=_match_key(matches[-1])
                if len(matches) == limit
                else None,
            ),
        )

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Build a schema patch from approved candidates in the configured "
            "document scope. Nothing is written or generated by a model."
        ),
    )
    async def build_candidate_patch(
        ctx: Context[Any, Any],
    ) -> Annotated[CallToolResult, SchemaPatch]:
        """Return the patch proposed by approved, in-scope candidates."""
        state = sessions.state(ctx)
        settings = state.settings
        schema = await _schema_aware(require_stored_schema(store))
        resolved = await resolve_document_scope(
            store, settings.scope, timeout=settings.request_deadline_seconds
        )
        scope_ids = None if resolved.all_documents else resolved.node_ids
        ids = []
        offset = 0
        while True:
            groups = await _await_with_deadline(
                settings,
                list_candidate_groups(
                    store,
                    CandidateQuery(state="approved"),
                    limit=_PATCH_CANDIDATE_LIMIT,
                    offset=offset,
                    scope_ids=scope_ids,
                ),
            )
            ids.extend(
                candidate_id for group in groups for candidate_id in group.candidate_ids
            )
            if len(groups) < _PATCH_CANDIDATE_LIMIT:
                break
            offset += len(groups)
        patch = await _await_with_deadline(
            settings, candidate_patch(store, schema, ids=ids)
        )
        return bounded_value(settings.max_response_chars, patch)

    @server.tool(
        annotations=_READ_ONLY,
        description=(
            "Preview the communities a detection run would write, without "
            "writing anything or calling a model. Members outside the "
            "document scope and communities with no visible member are hidden."
        ),
    )
    async def preview_communities(
        ctx: Context[Any, Any],
        max_cluster_size: Annotated[int, Field(ge=2, le=50)] = 10,
        resolution: Annotated[float, Field(gt=0, le=2)] = 1.0,
    ) -> Annotated[CallToolResult, CommunityDetectionReport]:
        """Return a dry-run community report limited to visible members."""
        state = sessions.state(ctx)
        settings = state.settings
        schema = await _schema_aware(require_stored_schema(store))
        try:
            report = await _await_with_deadline(
                settings,
                detect_communities(
                    store,
                    schema=schema,
                    embedder=embedder,
                    apply=False,
                    max_cluster_size=max_cluster_size,
                    resolution=resolution,
                ),
            )
        except CommunityDetectionMissingExtraError:
            raise ToolError("community detection needs the community extra") from None
        except ToolError:
            raise
        except Exception:
            raise ToolError("community preview failed") from None
        visible = await _visible_entity_ids(
            store,
            settings,
            (
                member
                for community in report.communities
                for member in community.member_ids
            ),
        )
        communities = []
        for community in report.communities:
            members = [
                member for member in community.member_ids if str(member) in visible
            ]
            if members:
                communities.append(community.model_copy(update={"member_ids": members}))
        return bounded_value(
            settings.max_response_chars,
            {
                "communities": communities,
                "applied": False,
                "failures": [],
            },
        )


async def _schema_aware(operation: Any) -> Any:
    """Await a schema-dependent read, turning schema errors into tool errors.

    The message carries the declared names or the way to set a schema, so the
    client can repair the call. Other failures keep their normal handling.
    """
    try:
        return await operation
    except (
        EmbeddingUnavailableError,
        UnknownSchemaNameError,
        StoredSchemaMissingError,
    ) as exc:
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
            if not settings.read_only:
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
