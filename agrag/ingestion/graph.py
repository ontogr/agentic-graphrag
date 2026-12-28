"""The public Graph API for ingestion."""

import asyncio
import contextlib
import functools
import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from importlib.util import find_spec
from typing import Any, Literal
from uuid import UUID

from opentelemetry.trace import Tracer

from agrag.chunking import Chunker
from agrag.common.data_models.chunk import (
    CHUNK_FULLTEXT_PROPERTIES,
    CHUNK_LABEL,
    Chunk,
)
from agrag.common.data_models.claim import CLAIM_FULLTEXT_PROPERTIES, CLAIM_LABEL
from agrag.common.data_models.client_enrichment import EnrichmentKind, ItemStatus
from agrag.common.data_models.client_work import (
    RESULT_ENVELOPE_INSTRUCTION,
    ChunkLlmWork,
    PendingWorkBatch,
    PendingWorkItem,
    PendingWorkKind,
    PostCommitFailure,
    SubmitOutcome,
    WorkResult,
    WorkResultError,
)
from agrag.common.data_models.community import COMMUNITY_LABEL
from agrag.common.data_models.derived_facts import DerivedRuleCount
from agrag.common.data_models.document import (
    DOCUMENT_LABEL,
    Document,
    DocumentSummary,
    SourceName,
)
from agrag.common.data_models.document_run import DocumentRunState, DocumentRunStatus
from agrag.common.data_models.evidence import SourceStatus
from agrag.common.data_models.extraction_reply import ExtractionReply
from agrag.common.data_models.graph_record import DeferredWrites
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.index_record import INDEX_STATE_ONLINE
from agrag.common.data_models.resolved_entity import (
    RESOLVED_ENTITY_LABEL,
    MatchBlock,
    MatchRecord,
    ResolvedEntity,
)
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.data_models.structure import (
    DOCUMENT_ACTIVATION_LABEL,
    FIGURE_LABEL,
    SECTION_LABEL,
    SOURCE_LABEL,
    TABLE_LABEL,
)
from agrag.common.data_models.vector_record import (
    Distance,
    VectorKind,
    VectorRepairResult,
)
from agrag.common.schema_fingerprint import (
    LLMOutputSettings,
    RunRecord,
    run_record,
)
from agrag.cypher.client_work import (
    chunk_entity_ids_query,
    chunk_work_query,
    count_pending_chunks_query,
    pending_chunks_query,
)
from agrag.cypher.documents import document_list_query
from agrag.cypher.entities import NODE_IDENTITY_LABEL
from agrag.cypher.match_blocks import MATCH_LOCK_LABEL
from agrag.cypher.stored_schema import (
    STORED_SCHEMA_LABEL,
    add_parent_label_query,
)
from agrag.cypher.vector_placement import VECTOR_PLACEMENT_LABEL
from agrag.embedding import FastEmbedEmbedder
from agrag.embedding.base import Embedder
from agrag.evidence.run_status import attach_run_statuses
from agrag.evidence.source_status import source_status as read_source_status
from agrag.graphdb import DEFAULT_GRAPH_STORE, GraphStoreName, build_graph_store
from agrag.graphdb.base import GraphStore
from agrag.graphdb.relate import RelateGraphStore
from agrag.ingestion._cutover import (
    InPlaceRefresh,
    activation_id_for_job,
    run_cutover_job,
)
from agrag.ingestion._derived_facts import (
    recompute_derived_facts,
)
from agrag.ingestion._document_run_resume import resume_document_runs as resume_runs
from agrag.ingestion._document_runs import (
    read_run,
    refuse_unfinished_run,
    set_run_state,
    status_of,
)
from agrag.ingestion._escalation import (
    accept_escalated,
    combine_results,
    format_escalation,
    keep_primary,
)
from agrag.ingestion._ingest import (
    CleanupStep,
    SaveContext,
    add_documents,
    delete_document,
    purge_document,
    update_document,
)
from agrag.ingestion._ingest_pipeline import ingest_chunks
from agrag.ingestion._job_cleanup import finish_job
from agrag.ingestion._mentions import source_name as build_source_name
from agrag.ingestion._resolution_maintenance import (
    advance_matching,
    consolidate,
    deactivate_match,
    reevaluate,
)
from agrag.ingestion._resume import resume_incomplete_jobs
from agrag.ingestion._walk import SourcesType
from agrag.ingestion.client_work.enrichment import (
    ENRICHMENT_INSTRUCTIONS,
    ENRICHMENT_OUTPUT_SCHEMA,
    ENRICHMENT_PAGE_CHARS,
    GROUP_INSTRUCTIONS,
    GROUP_OUTPUT_SCHEMA,
    apply_enrichment_item,
    count_enrichment_items,
    list_enrichment_items,
    validate_enrichment_output,
)
from agrag.ingestion.client_work.extraction import (
    extraction_content_version,
    stored_local_result,
    unknown_type_errors,
    validate_extraction_reply,
)
from agrag.ingestion.community import detect_communities
from agrag.ingestion.errors import GraphNeedsRebuildError
from agrag.ingestion.extract import (
    BAMLExtractor,
    Extractor,
    ExtractorMissingExtraError,
    GlinerExtractor,
    LLMExtractor,
    convert_reply,
    load_extraction_llm_settings,
    render_extraction_prompt,
    validate_extraction,
    with_extraction_id,
)
from agrag.ingestion.match_blocks import lift_keep_apart
from agrag.ingestion.match_questions import DEFAULT_LLM_CONCURRENCY
from agrag.ingestion.name_groups import list_group_items
from agrag.ingestion.reports import (
    AddResult,
    CommunityDetectionReport,
    ConsolidationReport,
    EscalationReport,
    ReevaluationReport,
    UpdateResult,
)
from agrag.ingestion.reports.add_result import report_for
from agrag.ingestion.resolve import BUILTIN_RELATION_TYPES
from agrag.ingestion.resolved_entities import (
    list_match_blocks,
    list_matches,
)
from agrag.ingestion.settings import (
    CLIENT_EXTRACTION_PROMPT_ID,
    EXTRACTION_PROMPT_ID,
    CutoverJobSettings,
    ExtractionSettings,
    effective_mode,
)
from agrag.ingestion.stats import IngestStats
from agrag.ingestion.vector_sync import VectorSync
from agrag.loaders import registry as _corpus_registry
from agrag.loaders.base import Loader
from agrag.loaders.types import ErrorPolicy, ReadOptions
from agrag.observability import get_tracer
from agrag.schema import load_schema
from agrag.schema.errors import SchemaChangeError, StaleSchemaError
from agrag.schema.loader import SchemaSource
from agrag.schema.stored import (
    NO_SCHEMA_FINGERPRINT,
    read_stored_schema,
    schema_changes,
    stored_schema_fingerprint,
    write_stored_schema,
)
from agrag.vectordb.base import VectorStore
from agrag.vectordb.placement import PROBE_TEXT, validate_placement


logger = logging.getLogger(__name__)

_MSG_LLM_MISSING = (
    "Extraction mode needs an LLM, and none is configured. Set "
    "EXTRACTION_LLM_CLIENTS, LLM_BASE_URL and LLM_MODEL_NAME, or pass llm_extractor=."
)
_MSG_EXTRACTOR_IN_LLM_MODE = (
    'extractor= cannot be used with extraction mode "llm", which does not run '
    'GLiNER. Pass llm_extractor= instead, or use mode="hybrid" or mode="gliner".'
)
_MSG_LLM_EXTRACTOR_IN_GLINER_MODE = (
    'llm_extractor= cannot be used with extraction mode "gliner", which does not '
    'run the LLM. Use mode="hybrid" or mode="llm".'
)
_MSG_LLM_EXTRACTOR_IN_LOCAL_SLOT = (
    "Pass an LLMExtractor such as BAMLExtractor as llm_extractor=... with "
    'mode="llm" or mode="hybrid".'
)
_MSG_LOCAL_EXTRACTOR_IN_LLM_SLOT = (
    "Pass a local Extractor such as GlinerExtractor as extractor=..."
)
_MSG_SETTINGS_MISMATCH = (
    "extraction_settings differs from the settings of the GLiNER extractor passed "
    "as extractor=. Pass the same ExtractionSettings object to both, or omit "
    "extraction_settings."
)


def _canonical_json(value: object) -> str:
    """Return a stable JSON string for comparing a submitted result."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _section_heading(heading_path: object) -> str | None:
    """Return a stored heading path as the one-line section heading.

    Only ``heading_path`` is set on the constructed chunk; ``section_label``
    reads nothing else.
    """
    if not isinstance(heading_path, list):
        return None
    headings = [heading for heading in heading_path if isinstance(heading, str)]
    return Chunk.model_construct(heading_path=headings).section_label()


# A raw entity that a passage mentions has an extraction id. One written before
# extraction ids has none, and its key cannot be compared with new ones.
_UNKEYED_RAW_ENTITY_QUERY = (
    f"MATCH (chunk:{NODE_IDENTITY_LABEL}:Chunk)-[:MENTIONED_IN]->"
    f"(n:{NODE_IDENTITY_LABEL}) "
    "WHERE n.merge_key IS NOT NULL AND n.extraction_id IS NULL "
    "RETURN n.id AS id LIMIT 1"
)


async def check_graph_is_current(graph_store: GraphStore) -> None:
    """Raise GraphNeedsRebuildError when the graph predates extraction ids.

    Args:
        graph_store: The connected store that holds the graph.

    Raises:
        GraphNeedsRebuildError: A mention holds an entity with no extraction id.
    """
    if await graph_store.execute_read(_UNKEYED_RAW_ENTITY_QUERY, {}):
        raise GraphNeedsRebuildError


class _ResultNotAppliedError(Exception):
    """Raised under the document lease when the item's state blocks the result.

    Attributes:
        error: The refusal to report, or None when the item already holds this
            output and nothing changes.
    """

    def __init__(self, error: WorkResultError | None) -> None:
        """Record the refusal for the submission that raised it."""
        super().__init__(error.message if error is not None else "unchanged")
        self.error = error


_REFUSAL_PATHS: dict[ItemStatus, str] = {
    ItemStatus.NOT_FOUND: "item_id",
    ItemStatus.STALE: "content_version",
    ItemStatus.FAILED: "output",
}


def _item_refusal(
    result: WorkResult, row: Mapping[str, Any] | None, current_schema_fingerprint: str
) -> WorkResultError | None:
    """Return why the item's current state blocks ``result``, or None.

    An applied item with the same output is not a refusal. Callers skip it.

    Args:
        result: The submitted result.
        row: The item's current state from ``chunk_work_query``, or None when
            the item is missing or its document link is closed.
        current_schema_fingerprint: Fingerprint of the schema used for the work.

    Returns:
        The error to report, or None when the result may apply or repeats an
        applied output.
    """
    if row is None:
        return WorkResultError(
            item_id=result.item_id,
            path="item_id",
            message="the item is stale or no longer pending; list again",
        )
    version = extraction_content_version(
        UUID(str(row["chunk_id"])),
        str(row["content_hash"]),
        row["extraction_fingerprint"],
        row["schema_fingerprint"],
        current_schema_fingerprint=current_schema_fingerprint,
        prompt_id=CLIENT_EXTRACTION_PROMPT_ID,
        source_name=_row_source_name(row),
    )
    if version != result.content_version:
        return WorkResultError(
            item_id=result.item_id,
            path="content_version",
            message="the source changed; list the work again",
        )
    if row["llm_state"] == "applied":
        previous = json.loads(str(row.get("client_result") or "{}"))
        if _canonical_json(previous) == _canonical_json(result.output):
            return None
        return WorkResultError(
            item_id=result.item_id,
            path="output",
            message="this item was applied with a different output",
        )
    if row["llm_state"] != "pending":
        return WorkResultError(
            item_id=result.item_id,
            path="item_id",
            message="the item is not pending",
        )
    return None


def _row_source_name(row: Mapping[str, Any]) -> SourceName | None:
    """Build the extraction source name from a document work row."""
    title = row.get("title")
    uri = row.get("uri")
    key = row.get("document_key")
    return build_source_name(
        title if isinstance(title, str) else None,
        uri if isinstance(uri, str) else None,
        key if isinstance(key, str) else "",
    )


def _collapse_submission(
    results: Sequence[WorkResult],
) -> tuple[list[WorkResult], list[WorkResultError]]:
    """Enforce the per-submission limit and keep one result per item id.

    Args:
        results: The submitted results, in submission order.

    Returns:
        The first result of each item id that has no conflicting repeat, and one
        error per item id that does. Identical repeats are dropped without an
        error. When the limit is exceeded, no results are returned and the single
        error refuses the whole submission.
    """
    if len(results) > 20:
        return [], [
            WorkResultError(
                item_id="",
                path="results",
                message="at most 20 results per submission",
            )
        ]
    by_item: dict[str, list[WorkResult]] = {}
    for result in results:
        by_item.setdefault(result.item_id, []).append(result)
    kept: list[WorkResult] = []
    conflicts: list[WorkResultError] = []
    for item_id, repeats in by_item.items():
        first = repeats[0]
        if all(
            other.content_version == first.content_version
            and _canonical_json(other.output) == _canonical_json(first.output)
            for other in repeats[1:]
        ):
            kept.append(first)
            continue
        conflicts.append(
            WorkResultError(
                item_id=item_id,
                path="item_id",
                message=(
                    "the same item appears twice with different results. "
                    "Send one result per item."
                ),
            )
        )
    return kept, conflicts


def _extraction_settings_of(extractor: Extractor | None) -> ExtractionSettings:
    """Return the GLiNER settings in the local slot, or the defaults."""
    if isinstance(extractor, GlinerExtractor):
        return extractor.settings
    return ExtractionSettings()


def _check_slots(
    settings: ExtractionSettings,
    extractor: Extractor | None,
    llm_extractor: LLMExtractor | None,
    explicit_settings: ExtractionSettings | None,
) -> None:
    """Reject extractor slots that do not fit the selected mode."""
    if isinstance(extractor, LLMExtractor):
        raise ValueError(_MSG_LLM_EXTRACTOR_IN_LOCAL_SLOT)
    if isinstance(llm_extractor, Extractor):
        raise ValueError(_MSG_LOCAL_EXTRACTOR_IN_LLM_SLOT)
    if settings.mode == "llm" and extractor is not None:
        raise ValueError(_MSG_EXTRACTOR_IN_LLM_MODE)
    if settings.mode == "gliner" and llm_extractor is not None:
        raise ValueError(_MSG_LLM_EXTRACTOR_IN_GLINER_MODE)
    if (
        settings.mode in ("llm", "hybrid")
        and llm_extractor is None
        and not settings.client_work
    ):
        raise ValueError(_MSG_LLM_MISSING)
    if (
        isinstance(extractor, GlinerExtractor)
        and explicit_settings is not None
        and explicit_settings != extractor.settings
    ):
        raise ValueError(_MSG_SETTINGS_MISMATCH)


def _warn_properties_in_gliner_mode(schema: GraphSchema) -> None:
    """Warn that the local extractor leaves declared entity properties empty."""
    declaring = sorted(item.label for item in schema.entities if item.properties)
    if not declaring:
        return
    logger.warning(
        "Entity types with properties (%s) cannot get property values in gliner "
        "mode. Set EXTRACTION_MODE=hybrid and configure an LLM to extract them.",
        ", ".join(declaring),
    )


def _default_gliner_extractor(
    settings: ExtractionSettings, tracer: Tracer | None
) -> GlinerExtractor:
    """Build the local slot, or explain that the extract extra is required."""
    if find_spec("gliner2") is None:
        raise ExtractorMissingExtraError("GlinerExtractor", "extract")
    try:
        return GlinerExtractor(settings=settings, tracer=tracer)
    except ImportError as error:
        raise ExtractorMissingExtraError("GlinerExtractor", "extract") from error


def _default_llm_extractor(tracer: Tracer | None) -> BAMLExtractor | None:
    """Build the default LLM slot from environment settings when available."""
    settings = load_extraction_llm_settings()
    if settings is None:
        return None
    return BAMLExtractor(settings=settings, tracer=tracer)


async def _await_indexes_online(graph_store: GraphStore, timeout: float = 60.0) -> None:
    """Wait until no index in the database is outside the ONLINE state.

    An index that another client creates or drops while this runs is only a
    transient blocker: it comes online or disappears from the listing, so the
    wait polls the listing instead of failing on the first index it cannot
    guarantee.

    Args:
        graph_store: The store whose database is checked.
        timeout: Seconds to wait before giving up.

    Raises:
        RuntimeError: Indexes were still not ONLINE when the timeout passed.
    """
    deadline = time.monotonic() + timeout
    while True:
        pending = [
            {"name": index.name, "state": index.state}
            for index in await graph_store.list_indexes()
            if index.state != INDEX_STATE_ONLINE
        ]
        if not pending:
            return
        if time.monotonic() >= deadline:
            raise RuntimeError(
                f"Graph indexes did not become ready within {timeout:.0f} seconds: "
                f"{pending}"
            )
        await asyncio.sleep(0.25)


async def _ensure_entity_indexes(
    store: GraphStore,
    labels: Sequence[str],
    *,
    native_vectors: bool,
    dimensions: int,
    distance: Distance,
) -> None:
    """Create the indexes used to retrieve entities of the given types."""
    for label in labels:
        if native_vectors:
            await store.ensure_vector_index(
                label=label,
                vector_property="embedding",
                dimensions=dimensions,
                distance=distance,
            )
        await store.ensure_fulltext_index(label=label, properties=["name"])


class Graph:
    """A knowledge graph that a caller can open and add content to.

    A graph writes under the schema it was opened with. Pause writers before
    replacing a schema and reopen their graph handles against the new schema.
    A write whose fingerprint check detects a replacement raises
    ``StaleSchemaError``. A write already past that check may still finish.
    """

    def __init__(
        self,
        *,
        schema: SchemaSource,
        graph_store: GraphStore,
        embedder: Embedder,
        vector_store: VectorStore | None = None,
        extractor: Extractor | None = None,
        tracer: Tracer | None = None,
        cutover_settings: CutoverJobSettings | None = None,
        extraction_settings: ExtractionSettings | None = None,
        llm_extractor: LLMExtractor | None = None,
        chunker: Chunker | None = None,
        embed_heading_path: bool = True,
        llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    ) -> None:
        """Create a graph bound to a schema, store, embedder, and extractor.

        Args:
            schema: The schema the extractor receives. A ``GraphSchema`` is
                used as given. Any other value goes through ``load_schema``: a
                ``Preset``, a shipped name (``"default"``, ``"operations"`` or
                ``"legal"``), a file path, a dict, a list of strings, a Pydantic
                class, or JSON text. Raises ``SchemaLoadError`` when the
                value is not a valid schema.
            graph_store: Where entities, relations, chunks, and MENTIONED_IN
                edges are written.
            embedder: Populates entity embeddings for native vector search.
            vector_store: Exclusive external vector index. None uses graph indexes.
            extractor: The local extraction slot, used in ``gliner`` and
                ``hybrid`` modes.
            tracer: A tracer to record spans for every step. Pass None for none.
            cutover_settings: Lease configuration for the Cutover Jobs
                add/update/delete_document run through. None uses
                CutoverJobSettings defaults.
            extraction_settings: The extraction settings this graph uses.
                None uses settings from a GLiNER extractor, or
                the ExtractionSettings defaults. Pass the same object to both.
            llm_extractor: The LLM slot used in ``hybrid`` and ``llm`` modes.
                None builds a BAMLExtractor when LLM settings are configured.
            chunker: The chunker that splits every document. None uses
                ``Chunker()``.
            embed_heading_path: Whether chunk embeddings include the chunk's
                heading path above its text. The stored text does not change.
                Existing embeddings stay until a document is re-chunked with
                ``update()``.
            llm_concurrency: Maximum concurrent server LLM calls per
                resolution call. Concurrent operations have separate limits.

        Raises:
            ValueError: ``llm_concurrency`` is less than one.
        """
        if llm_concurrency < 1:
            raise ValueError("llm_concurrency must be at least 1")
        self._schema = (
            schema if isinstance(schema, GraphSchema) else load_schema(schema)
        )
        self._graph_store = graph_store
        self._embedder = embedder
        self._vector_store = vector_store
        self._vector_sync = (
            VectorSync(
                store=vector_store,
                embedder=embedder,
                graph_store=graph_store,
                tracer=tracer,
                embed_heading_path=embed_heading_path,
            )
            if vector_store is not None
            else None
        )
        settings = (
            extraction_settings
            if extraction_settings is not None
            else _extraction_settings_of(extractor)
        )
        if settings.client_work and llm_extractor is not None:
            raise ValueError("client extraction mode does not accept an llm_extractor")
        llm_slot = llm_extractor
        if llm_slot is None and settings.mode != "gliner" and not settings.client_work:
            llm_slot = _default_llm_extractor(tracer)
        if extractor is None and settings.mode != "llm":
            extractor = _default_gliner_extractor(settings, tracer)
        _check_slots(settings, extractor, llm_slot, extraction_settings)
        mode = effective_mode(settings)
        pipeline_extractor = extractor if extractor is not None else llm_slot
        if pipeline_extractor is None and mode != "client":
            raise RuntimeError("Graph has no extractor for the selected mode")
        if mode == "gliner" and isinstance(pipeline_extractor, GlinerExtractor):
            _warn_properties_in_gliner_mode(self._schema)
        self.extraction_settings = settings
        self._effective_mode = mode
        self._extractor = pipeline_extractor
        self._llm_extractor = llm_slot
        self._llm_enabled = not settings.client_work
        self._tracer = get_tracer(tracer)
        self._registry = _corpus_registry
        self._chunker = chunker or Chunker()
        self._embed_heading_path = embed_heading_path
        self._llm_concurrency = llm_concurrency
        self._cutover_settings = cutover_settings or CutoverJobSettings()

    @classmethod
    async def open(  # noqa: PLR0912,PLR0915
        cls,
        *,
        schema: SchemaSource,
        graph_store: GraphStore | GraphStoreName = DEFAULT_GRAPH_STORE,
        embedder: Embedder | None = None,
        vector_store: VectorStore | None = None,
        extractor: Extractor | None = None,
        tracer: Tracer | None = None,
        cutover_settings: CutoverJobSettings | None = None,
        extraction_settings: ExtractionSettings | None = None,
        llm_extractor: LLMExtractor | None = None,
        chunker: Chunker | None = None,
        embed_heading_path: bool = True,
        llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
        replace_schema: bool = False,
        require_no_stored_schema: bool = False,
        expected_fingerprint: str | None = None,
        close_stores_on_error: bool = True,
    ) -> "Graph":
        """Open a graph, connecting and fully provisioning graph_store.

        Provisioning order: connect, then register every label/relation type
        this graph will ever write (schema's own labels/types plus the fixed
        system names CHUNK_LABEL/BUILTIN_RELATION_TYPES), then
        setup_constraints(), then setup_indexes(), then vector and full-text
        indexes for every schema entity label, then the full-text index on chunk
        text. A brand-new database is fully ready,
        including the merge_key uniqueness constraints the global exact-match
        lookup relies on, the embedding vector indexes native search needs, the
        entity name indexes that entity search reads, and the chunk full-text
        index that evidence search reads, before this call returns. The
        ``StoredSchema`` label is registered before constraints are set up, so
        its id is unique and only one schema record can be published. Once the
        stores are ready, it publishes the schema against the fingerprint it
        observed, so a writer that started from an obsolete schema is refused.

        Args:
            schema: The schema the extractor receives. A ``GraphSchema`` is
                used as given. Any other value goes through ``load_schema``: a
                ``Preset``, a shipped name (``"default"``, ``"operations"`` or
                ``"legal"``), a file path, a dict, a list of strings, a Pydantic
                class, or JSON text. Raises ``SchemaLoadError`` when the
                value is not a valid schema.
            graph_store: Store instance or backend name. The default opens a
                Relate graph in the project graph directory. Call ``close()``
                to release the store when the graph is no longer needed.
            embedder: Populates embeddings for vector search. None builds a
                FastEmbed embedder with the project file's ``[embedding]`` settings
                for a Relate store, or with session settings for other stores.
            vector_store: Exclusive external vector index. None uses graph indexes.
            extractor: The local extraction slot, used in ``gliner`` and
                ``hybrid`` modes.
            tracer: A tracer to record spans for every step. Pass None for none.
            cutover_settings: Lease configuration for the Cutover Jobs
                add/update/delete_document run through. None uses
                CutoverJobSettings defaults.
            extraction_settings: Extraction settings for this graph; see
                __init__. Fields it sets win over the project settings file. When
                it is None, the file's ``[extraction]`` values apply to the
                default settings. The file applies only when no ``extractor`` is
                passed. Raises ``ProjectSettingsConflictError`` when an
                environment value differs from the file.
            llm_extractor: The LLM slot; see __init__.
            chunker: The chunker that splits every document; see __init__.
            embed_heading_path: Whether chunk embeddings include the heading path;
                see __init__.
            llm_concurrency: Maximum concurrent server LLM calls per
                resolution call. Concurrent operations have separate limits.
            replace_schema: Accept changes that remove or tighten the stored
                schema. False raises ``SchemaChangeError`` for such changes.
            require_no_stored_schema: Require that no schema is stored both
                when the open starts and when it publishes. True makes a
                first-only publication fail if another writer published first.
            expected_fingerprint: The fingerprint of the stored schema that the
                caller approved. The open fails when the store holds another
                schema, and publication commits only while the store still holds
                this one. None uses the schema the open observes.
            close_stores_on_error: Close the graph store, and the vector store
                when present, if provisioning fails. Set False when the caller
                shares those stores with active readers. A store built by
                this call is always closed on error.

        Returns:
            A graph connected to graph_store and ready to accept add() calls.

        Raises:
            ValueError: ``llm_concurrency`` is less than one.
            ProjectSettingsConflictError: An environment value disagrees with the
                project settings file. Nothing is opened.
            SchemaChangeError: The change removes or tightens the stored schema
                and ``replace_schema`` is false.
            EmbeddingDimensionMismatchError: A vector index in graph_store
                already exists with a different dimension than the embedder
                produces.
            VectorPlacementError: The graph records a different embedding model
                or probe, or holds content with no placement record.
            StaleSchemaError: ``require_no_stored_schema`` is true but a schema
                is stored, or the stored schema is not
                ``expected_fingerprint`` when the open starts or publishes.
            Exception: Whatever connect(), registration, constraint/index
                setup, or vector-index provisioning raises. The stores are
                closed first unless ``close_stores_on_error`` is false.
        """
        if llm_concurrency < 1:
            raise ValueError("llm_concurrency must be at least 1")
        schema = schema if isinstance(schema, GraphSchema) else load_schema(schema)
        # Imported here: the project settings module imports agrag.ingestion.settings,
        # which initializes this package while this module is still loading.
        from agrag.common.project_settings import (  # noqa: PLC0415
            ProjectSettings,
            load_project_settings,
            resolve_embedding_settings,
            resolve_extraction_settings,
        )

        resolved_tracer = get_tracer(tracer)
        builds_store = isinstance(graph_store, str)
        if isinstance(graph_store, str):
            graph_store = build_graph_store(graph_store, tracer=tracer)
        project = (
            load_project_settings(graph_store.graph_dir)
            if isinstance(graph_store, RelateGraphStore)
            else ProjectSettings()
        )
        resolved_extraction = resolve_extraction_settings(project, extraction_settings)
        embedding_settings = resolve_embedding_settings(project)
        if embedder is None:
            embedder = FastEmbedEmbedder(settings=embedding_settings, tracer=tracer)
        if extractor is None:
            extraction_settings = resolved_extraction
        with resolved_tracer.start_as_current_span("agrag.ingestion.open"):
            try:
                await graph_store.connect()
                stored = await read_stored_schema(graph_store)
                stored_fingerprint = (
                    stored_schema_fingerprint(stored) if stored is not None else None
                )
                if require_no_stored_schema and stored is not None:
                    raise StaleSchemaError(expected=None, current=stored_fingerprint)
                if (
                    expected_fingerprint is not None
                    and stored_fingerprint != expected_fingerprint
                ):
                    raise StaleSchemaError(
                        expected=expected_fingerprint, current=stored_fingerprint
                    )
                await check_graph_is_current(graph_store)
                expected_fingerprint = (
                    NO_SCHEMA_FINGERPRINT
                    if require_no_stored_schema
                    else stored_fingerprint
                )
                if stored is not None and not replace_schema:
                    changes = schema_changes(stored, schema)
                    if changes:
                        raise SchemaChangeError(changes)
                if stored is not None:
                    retained = dict(stored.retained_ancestry)
                    old_labels = {item.label for item in stored.entities}
                    new_labels = {item.label for item in schema.entities}
                    for label in old_labels - new_labels:
                        retained[label] = stored.ancestor_distances(label)
                    if retained:
                        schema = schema.model_copy(
                            update={"retained_ancestry": retained}
                        )
                entity_labels = [entity_type.label for entity_type in schema.entities]
                relation_types = [
                    relation_type.label for relation_type in schema.relations
                ]
                await graph_store.register_labels(
                    [
                        *entity_labels,
                        CHUNK_LABEL,
                        CLAIM_LABEL,
                        COMMUNITY_LABEL,
                        DOCUMENT_ACTIVATION_LABEL,
                        DOCUMENT_LABEL,
                        FIGURE_LABEL,
                        RESOLVED_ENTITY_LABEL,
                        SECTION_LABEL,
                        SOURCE_LABEL,
                        TABLE_LABEL,
                        VECTOR_PLACEMENT_LABEL,
                        STORED_SCHEMA_LABEL,
                        MATCH_LOCK_LABEL,
                    ]
                )
                await graph_store.register_relation_types(
                    [*relation_types, *BUILTIN_RELATION_TYPES]
                )
                await graph_store.setup_constraints()
                await graph_store.setup_indexes()
                dimensions = await embedder.dimensions()
                distance = embedder.distance
                probe_vector = await embedder.embed_one(PROBE_TEXT)
                await validate_placement(
                    graph_store,
                    vector_store=vector_store,
                    dimensions=dimensions,
                    distance=distance,
                    embedding_model=embedder.model,
                    probe_vector=probe_vector,
                    record_placement_if_missing=False,
                )
                if vector_store is not None:
                    await vector_store.initialize()
                    for kind in VectorKind:
                        await vector_store.ensure_collection(
                            kind, dimensions=dimensions, distance=distance
                        )
                else:
                    for label in [
                        CHUNK_LABEL,
                        CLAIM_LABEL,
                        COMMUNITY_LABEL,
                        RESOLVED_ENTITY_LABEL,
                    ]:
                        await graph_store.ensure_vector_index(
                            label=label,
                            vector_property="embedding",
                            dimensions=dimensions,
                            distance=distance,
                        )
                await _ensure_entity_indexes(
                    graph_store,
                    entity_labels,
                    native_vectors=vector_store is None,
                    dimensions=dimensions,
                    distance=distance,
                )
                await graph_store.ensure_fulltext_index(
                    label=CHUNK_LABEL,
                    properties=list(CHUNK_FULLTEXT_PROPERTIES),
                )
                await graph_store.ensure_fulltext_index(
                    label=CLAIM_LABEL,
                    properties=list(CLAIM_FULLTEXT_PROPERTIES),
                )
                await validate_placement(
                    graph_store,
                    vector_store=vector_store,
                    dimensions=dimensions,
                    distance=distance,
                    embedding_model=embedder.model,
                    probe_vector=probe_vector,
                    record_placement_if_missing=True,
                )
                await _await_indexes_online(graph_store)
                await write_stored_schema(
                    graph_store, schema, expected_fingerprint=expected_fingerprint
                )
                # Runs after publication, so a refused or stale open leaves no
                # labels behind. Every ancestor is added, not only new parents,
                # so a type that gains a parent also gets the grandparent labels
                # its existing nodes lack.
                for entity_type in schema.entities:
                    for ancestor in schema.ancestors(entity_type.label):
                        await graph_store.execute_write(
                            add_parent_label_query(ancestor, entity_type.label)
                        )
                graph = cls(
                    schema=schema,
                    graph_store=graph_store,
                    embedder=embedder,
                    vector_store=vector_store,
                    extractor=extractor,
                    tracer=tracer,
                    cutover_settings=cutover_settings,
                    extraction_settings=extraction_settings,
                    llm_extractor=llm_extractor,
                    chunker=chunker,
                    embed_heading_path=embed_heading_path,
                    llm_concurrency=llm_concurrency,
                )

                # Crash recovery, last: every index and collection the
                # recovery paths rely on now exists. A pending job (its worker
                # died pre-commit) rolls back; a committed or cleaning job
                # rolls forward, rerunning the cleanup phase this graph's own
                # calls run after their commit. A recovery failure is
                # swallowed: opening the graph must not break because a
                # leftover job could not be finished, and the pending filters
                # keep any tagged writes invisible to retrieval until a later
                # open succeeds.
                async def rebuild_derived_facts(job_id: str) -> None:
                    await recompute_derived_facts(
                        graph_store,
                        graph._cutover_settings.derived_facts,
                        activation_id=activation_id_for_job(job_id),
                    )

                with contextlib.suppress(Exception):
                    await resume_incomplete_jobs(
                        graph_store,
                        vector_sync=graph._vector_sync,
                        roll_forward=graph._cleanup(),
                        lease_ttl_seconds=graph._cutover_settings.lease_ttl_seconds,
                        tracer=resolved_tracer,
                        after_cleanup=rebuild_derived_facts,
                    )
                await graph.resume_document_runs()
                if not graph._llm_enabled:
                    try:
                        failures = await advance_matching(
                            [],
                            schema=graph._schema,
                            graph_store=graph_store,
                            embedder=graph._embedder,
                            tracer=graph._tracer,
                            llm_concurrency=graph._llm_concurrency,
                            vector_store=graph._vector_store,
                            vector_sync=graph._vector_sync,
                            llm_enabled=graph._llm_enabled,
                        )
                    except Exception:
                        logger.exception("matching could not advance on open")
                        failures = []
                    for failure in failures:
                        logger.warning(
                            "matching could not advance on open: %s: %s",
                            failure.error_type,
                            failure.error_message,
                        )
            except (asyncio.CancelledError, Exception):
                if close_stores_on_error and vector_store is not None:
                    with contextlib.suppress(Exception):
                        await vector_store.close()
                if builds_store or close_stores_on_error:
                    await graph_store.close()
                raise
        return graph

    async def close(self) -> None:
        """Release the graph store. Close any external vector store separately."""
        await self._graph_store.close()

    @property
    def chunker(self) -> Chunker:
        """The chunker that splits every document."""
        return self._chunker

    @property
    def effective_mode(self) -> Literal["gliner", "hybrid", "llm", "client"]:
        """The extraction mode this graph uses."""
        return self._effective_mode

    @property
    def llm_extractor(self) -> LLMExtractor | None:
        """The LLM slot, whether injected or built from environment settings."""
        return self._llm_extractor

    @property
    def llm_identity(self) -> str | None:
        """Comma-joined client models, or the extractor class name, or None.

        None when the LLM slot is unset.
        """
        slot = self._llm_extractor
        if slot is None:
            return None
        if isinstance(slot, BAMLExtractor) and slot.settings is not None:
            return ",".join(client.model for client in slot.settings.clients)
        return type(slot).__name__

    async def add(  # noqa: PLR0912,PLR0915,PLR0913
        self,
        sources: SourcesType | None = None,
        *,
        text: str | None = None,
        documents: Sequence[Document] | None = None,
        loader: Loader | None = None,
        error_policy: ErrorPolicy = ErrorPolicy.RAISE,
        on_progress: Callable[[AddResult], None] | None = None,
        return_chunks: bool = False,
        read_options: ReadOptions | None = None,
    ) -> AddResult:
        """Add content to the graph.

        Give exactly one of ``sources``, ``text``, and ``documents``.

        A key that already has a current version is handled as ``update``
        handles it. Content that matches the stored version is skipped and
        counted in ``ingestion.unchanged``, and changed content replaces the
        current version. A key without a current
        version, such as a new key or a deleted document, is added as a new
        document. Calling ``add`` again with the same documents therefore writes
        only what changed.

        If an extraction fails for a chunk, the document and its chunks are
        written without the extraction stamp, so the next ``update`` extracts
        them again instead of returning a no-op.

        Two calls that run at the same time can each create an entity with the
        same name. The document that claims the name second waits until the
        other document's write finishes, then is written again. If that write
        committed, the document merges onto the entity it created. If it rolled
        back, the document writes the entity itself. Each conflicting document
        waits at most five minutes, so a batch can wait longer in total. If the
        name is still claimed after that, the document is not written. A job whose
        lease has expired no longer counts as pending, so the wait ends early. Its
        tagged rows stay until ``Graph.open`` recovers the job. A document that
        changed while it waited is not retried. Under ``RAISE`` the call
        raises ``GraphStoreAliasConflictError``. Under ``SKIP`` and
        ``QUARANTINE`` the call continues, and the document is reported in
        ``AddResult.storage.failures``.

        Args:
            sources: A file path, a directory, a glob, or a list of these.
            text: Raw text to add as one document.
            documents: Already-built documents to add directly.
            loader: A loader to use instead of the registry default. It requires
                a single-file ``sources``. A directory, glob, or list of sources
                raises an error.
            error_policy: The action to take on a per-source error.
            on_progress: A callback the call runs after each batch and once more
                at the end with the fully-populated result. A document that is
                retried after an alias conflict reports its progress again from
                the start.
            return_chunks: Whether to include the produced chunks in the
                returned AddResult. False by default to avoid holding full text
                for a large corpus when not needed. Chunks of a document that
                is updated instead of added are not included.
            read_options: How loaders read sources, including the normalization of
                decoded text. None uses ``ReadOptions()`` defaults.

        Returns:
            A summary of what was added per pipeline stage. Resolution runs
                automatically during ingestion. Names alone do not join two
                mentions. A join comes from an answer to a question about their
                names, and is persisted as MATCHES edges with derived
                ResolvedEntity nodes. ``resolution.exact_match_hits``
                counts mentions that matched a stored entity by equal name.
                After the job commits, each entity it created is checked
                against similar entities of its type. The server LLM answers
                those questions when LLM settings exist. Questions without an
                answer, including those whose LLM call failed, stay pending for
                client work.
                ``escalation`` counts the chunks the LLM extractor read in this
                call. The call logs that report at INFO when an LLM extractor
                is set.

        Raises:
            ValueError: The call got zero, or more than one, of ``sources``, ``text``,
                and ``documents``. Also raised when ``loader`` is set without
                ``sources``, or with a source that can match more than one file.
            UnsupportedFormatError: No loader is registered for a source's format.
            MissingExtraError: A loader is registered for a source's format, but its
                package extra is not installed. This error follows ``error_policy``
                instead of always stopping the call.
            ValueError: The input contains multiple documents with the same
                ``document_key``.
            GraphStoreAliasConflictError: Under ``RAISE``, a name this call
                created still belonged to another entity after the wait.
            Exception: A commit failure other than an alias conflict propagates
                regardless of ``error_policy``. Documents committed earlier in this
                call remain committed.
        """
        await self._require_current_schema()
        result = await add_documents(
            sources,
            text=text,
            documents=documents,
            loader=loader,
            error_policy=error_policy,
            on_progress=on_progress,
            return_chunks=return_chunks,
            read_options=read_options,
            schema=self._schema,
            run=self._run_record(),
            graph_store=self._graph_store,
            embedder=self._embedder,
            extractor=self._extractor,
            llm_extractor=self._llm_extractor,
            extraction_settings=self.extraction_settings,
            cutover_settings=self._cutover_settings,
            chunker=self._chunker,
            registry=self._registry,
            embed_heading_path=self._embed_heading_path,
            vector_sync=self._vector_sync,
            cleanup=self._cleanup(error_policy),
            tracer=self._tracer,
        )
        self._log_escalation(result.escalation)
        return result

    async def update(
        self,
        document_key: str,
        *,
        text: str | None = None,
        sources: SourcesType | None = None,
        document: Document | None = None,
        loader: Loader | None = None,
        error_policy: ErrorPolicy = ErrorPolicy.RAISE,
        read_options: ReadOptions | None = None,
        force: bool = False,
    ) -> UpdateResult:
        """Replace one document version, or re-extract it in place.

        Looks up the persisted ``Document`` node by ``document_key``. The update
        is a no-op, returning before any chunking, extraction, or writes, only
        when the document has an open chunk and the content hash, the chunker
        fingerprint, the schema fingerprint, the extraction fingerprint, the title,
        file name, metadata and dates all equal the stored ones, and ``force`` is
        false. A text update preserves the stored title and URI. In LLM and hybrid
        modes, a change to the title or file name in the prompt triggers in-place
        extraction and invalidates client replies for the previous source name.
        If only the extraction fingerprint differs (a
        description, a threshold, or the model name), the document is extracted
        again in place. Its chunks stay and are not embedded again. The old
        evidence of the document is removed at the commit, and entities that
        only the old run produced are removed. If the content, the chunker, or
        the schema structure differs, the new version is written. The old
        version closes at the commit, and entities that only the old version
        produced are removed. If an extraction fails for a chunk, the document is
        not stamped current, so the next update extracts it again. An in-place
        update keeps the previous evidence of the failed chunk. Chunks written
        before the fingerprints were recorded are extracted in place when their
        content, chunker, and schema match. A document closed by
        ``delete_document`` has no open chunk, so the same text is added again.
        Date and metadata changes alone update the existing document.
        They keep its chunks and activation history.

        The new version ingests under a Cutover Job holding this document's
        lease. The commit flips the job, closes the document's open
        ``HAS_PART`` edges, and clears every pending tag in one transaction, so
        a crash either leaves the old version untouched or completes the
        replacement including cleanup. Entities that lose their last evidence
        are pruned after the commit, so replacement mentions count as evidence.
        A source must resolve to exactly one document.

        An update and another call that run at the same time can each create an
        entity with the same name. The update waits until the other document's
        write finishes, then is written again. If that write committed, the
        update merges onto the entity it created. If it rolled back, the update
        writes the entity itself. The wait lasts at most five minutes. If the name
        is still claimed after that, the update is not written and the committed
        version stays in place. A job whose lease has expired no longer counts as
        pending, so the wait ends early. Its tagged rows stay until ``Graph.open``
        recovers the job. An update does not retry if the document changed while it
        waited.
        Under ``RAISE`` the call raises ``GraphStoreAliasConflictError``. Under
        ``SKIP`` and ``QUARANTINE`` it returns an ``UpdateResult`` with
        ``new_content_hash`` set to ``None`` and the failure in
        ``add_result.storage.failures``.

        Args:
            document_key: The stable key of the document to replace.
            text: Replacement text. Give exactly one of ``text``, ``sources``, and
                ``document``.
            sources: A single-file source, glob, or path list resolving to
                exactly one document.
            document: An already-built replacement Document. It skips loading and
                normalization, so its text and ``content_hash`` are used as given.
                Its ``resolved_document_key`` must equal ``document_key``.
            loader: A loader override for a single-file ``sources``.
            error_policy: RAISE propagates a stage failure. Any other
                policy records it and continues. A same-name conflict that
                outlasts the wait is recorded under the same rule.
            read_options: How loaders read the replacement, including the
                normalization of its text. None uses ``ReadOptions()`` defaults.
            force: Extract the entities again on the same chunks, even when the
                stored values match. Has no effect when the text, the chunker or
                the schema changed, because those already write a new version.

        Returns:
            The update summary. A no-op reports ``no_op=True`` with no
                ``add_result``. A metadata-only update also has no ``add_result``
                and reports ``parts_closed=0``. The ``decision`` identifies the
                selected update path. An extraction reports ``parts_closed`` plus the
                fresh ingestion's ``add_result``. An unknown ``document_key``
                ingests fresh with ``previous_content_hash=None`` and
                ``parts_closed=0``.

        Raises:
            ValueError: Other than exactly one of ``text``, ``sources``, and
                ``document`` is given, a loader override targets multiple sources, a
                source resolves to any number of documents other than one, or the
                ``document`` key differs from ``document_key``.
            GraphStoreAliasConflictError: Under ``RAISE``, a name this update
                created still belonged to another entity after the wait.
            Exception: A commit failure other than an alias conflict propagates
                regardless of ``error_policy``. Documents committed earlier in this
                call remain committed.

        Note:
            The fresh-content path shares ``ingest_chunks()`` with
            ``Graph.add()``; both callers observe the same pipeline behavior
            for the same input.
        """
        await self._require_current_schema()
        await refuse_unfinished_run(self._graph_store, document_key)
        result = await update_document(
            document_key,
            text=text,
            sources=sources,
            document=document,
            loader=loader,
            error_policy=error_policy,
            read_options=read_options,
            force=force,
            schema=self._schema,
            run=self._run_record(),
            graph_store=self._graph_store,
            embedder=self._embedder,
            extractor=self._extractor,
            llm_extractor=self._llm_extractor,
            extraction_settings=self.extraction_settings,
            cutover_settings=self._cutover_settings,
            chunker=self._chunker,
            registry=self._registry,
            embed_heading_path=self._embed_heading_path,
            vector_sync=self._vector_sync,
            cleanup=self._cleanup(error_policy),
            tracer=self._tracer,
        )
        if result.add_result is not None:
            self._log_escalation(result.add_result.escalation)
        return result

    async def document_run_status(self, document_key: str) -> DocumentRunStatus | None:
        """Return the status of the run that saves one document, or None.

        A complete run is reported too. None means the key has never had a run,
        or its run was discarded by ``delete_document`` or ``purge_document``.
        """
        record = await read_run(self._graph_store, document_key)
        return None if record is None else status_of(record)

    async def cancel_document_run(self, document_key: str) -> DocumentRunStatus | None:
        """Pause the running run of one document and keep the chunks it saved.

        A paused run is not resumed when the graph opens. Call
        ``resume_document_runs`` with the key to continue it, or
        ``delete_document`` to discard it.

        Returns:
            The run's status after the call, or None when the key has no run.
            A run that is not running keeps its state.
        """
        record = await read_run(self._graph_store, document_key)
        if record is None:
            return None
        if record.state is DocumentRunState.RUNNING:
            record = await set_run_state(
                self._graph_store,
                record,
                state=DocumentRunState.PAUSED,
                cause=record.cause,
            )
        return status_of(record)

    async def resume_document_runs(
        self, *, document_key: str | None = None
    ) -> list[DocumentRunStatus]:
        """Continue the saved runs of unfinished documents.

        ``Graph.open`` calls this with no key, which resumes every running run.
        Pass a key to resume that document's run even when it is paused or
        failed. A resumed run starts its attempts again.

        Args:
            document_key: The key of one run to resume, or None for every
                running run.

        Returns:
            The status of each run that was resumed.
        """
        return await resume_runs(
            self._graph_store,
            document_key=document_key,
            context=self._save_context(),
            resume_update=self._resume_update,
            chunker=self._chunker,
            backoff_seconds=self._cutover_settings.document_run_backoff_seconds,
            tracer=self._tracer,
        )

    def _save_context(self) -> SaveContext:
        """Bind the dependencies that publish a document's chunks to this graph."""
        return SaveContext(
            schema=self._schema,
            graph_store=self._graph_store,
            embedder=self._embedder,
            extractor=self._extractor,
            llm_extractor=self._llm_extractor,
            extraction_settings=self.extraction_settings,
            cutover_settings=self._cutover_settings,
            error_policy=ErrorPolicy.RAISE,
            return_chunks=False,
            embed_heading_path=self._embed_heading_path,
            cleanup=self._cleanup(),
            tracer=self._tracer,
            vector_sync=self._vector_sync,
        )

    async def _resume_update(self, document: Document) -> UpdateResult:
        """Replace the current version with a stored update's document again."""
        return await update_document(
            document.resolved_document_key,
            text=None,
            sources=None,
            document=document,
            loader=None,
            error_policy=ErrorPolicy.RAISE,
            read_options=None,
            force=False,
            schema=self._schema,
            run=self._run_record(),
            graph_store=self._graph_store,
            embedder=self._embedder,
            extractor=self._extractor,
            llm_extractor=self._llm_extractor,
            extraction_settings=self.extraction_settings,
            cutover_settings=self._cutover_settings,
            chunker=self._chunker,
            registry=self._registry,
            embed_heading_path=self._embed_heading_path,
            vector_sync=self._vector_sync,
            cleanup=self._cleanup(),
            tracer=self._tracer,
        )

    async def delete_document(self, document_key: str) -> UpdateResult:
        """Soft-delete a document by closing its current HAS_PART edges.

        Currency is read transitively through ``HAS_PART``: closing the
        open edges removes the document from retrieval while its chunks,
        the ``Document`` node, and contributed entities stay in the graph
        for provenance. An unknown ``document_key`` is a no-op. Entities
        mentioned only by this document's chunks lose their last evidence
        and are pruned with their shrunken clusters. The close and the
        prune run as one job's commit and cleanup, so a crash either
        leaves the document untouched or completes the deletion.

        Args:
            document_key: The stable key of the document to delete.

        Returns:
            The deletion summary: ``no_op=True`` when nothing was stored
                under the key, otherwise ``parts_closed`` with
                ``new_content_hash=None`` and no ``add_result``.

        Note:
            The close-only degenerate case of ``Graph.update()``. Both
            call into the same shared document-lifecycle helpers. See
            ``Graph.add()`` for the shared ingestion behavior.
        """
        await self._require_current_schema()
        return await delete_document(
            document_key,
            graph_store=self._graph_store,
            vector_sync=self._vector_sync,
            cutover_settings=self._cutover_settings,
            cleanup=self._cleanup(),
            tracer=self._tracer,
        )

    async def recompute_derived_facts(self) -> list[DerivedRuleCount]:
        """Reload the rules file and rebuild derived relationships.

        The run uses current asserted relationship evidence and records its
        counts on the latest activation. With no rules file configured or no
        recorded activation, it returns an empty list.

        Returns:
            Per-rule edge and skipped cycle counts.

        Raises:
            StaleSchemaError: Another handle stored a schema that does not
                match this graph's schema.
            ValueError: A rules file is configured but no schema is stored,
                the file is invalid, or a rule names a relation type absent
                from the stored schema.
            FileNotFoundError: A configured rules file does not exist.
            GraphStoreWriteConflictError: Source evidence changed while the
                rebuild was running.
        """
        with self._tracer.start_as_current_span(
            "agrag.ingestion.recompute_derived_facts"
        ):
            await self._require_current_schema()
            return await recompute_derived_facts(
                self._graph_store, self._cutover_settings.derived_facts
            )

    async def source_status(self, document_key: str) -> SourceStatus:
        """Read a source's version, job lease and search index state."""
        return await read_source_status(
            self._graph_store,
            document_key,
            vector_store=self._vector_store,
            dimensions=await self._embedder.dimensions(),
        )

    async def list_documents(self) -> list[DocumentSummary]:
        """List one current-version summary per stored document.

        A document whose run is unfinished carries that run's status in ``run``.
        """
        rows = await self._graph_store.execute_read(document_list_query(), {})
        summaries = [DocumentSummary.model_validate(row) for row in rows]
        return await attach_run_statuses(self._graph_store, summaries)

    async def purge_document(self, document_key: str) -> UpdateResult:
        """Hard-delete every stored version of a document and its evidence.

        The commit removes the chunk, section, table and figure nodes of every
        version. Each relation that cites those chunks in ``source_chunk_ids``
        drops them, and a relation left with no evidence is deleted, whether or
        not a chunk still mentions its endpoints. Entities that lose their last
        evidence, the ones mentioned by the chunks and the endpoints of the
        relations they cited, are pruned after the commit, as for a delete. The
        Document node and its activation records stay, and each dependent
        decision is flagged ``source_removed``. Purging a key that has no stored
        content is a no-op.

        This lives on ``Graph`` rather than ``HistoryRetention``: a purge needs
        the graph schema, embedder and cutover settings to clean up, and
        ``HistoryRetention`` covers only project-scoped conversation history.

        Community summaries remain until community detection runs again. Purge
        scans relationships for chunk citations and deletes content in one
        transaction. Preflight rejects more than 10,000 content nodes, cited
        relations, or combined mention and citation endpoint records before
        starting the cutover job.

        Args:
            document_key: The stable key of the document to purge.

        Returns:
            The purge summary: ``no_op=True`` when no content was stored under the
                key, otherwise ``parts_closed`` with ``new_content_hash=None``
                and no ``add_result``.

        Raises:
            ValueError: The document exceeds a purge preflight record limit.
        """
        await self._require_current_schema()
        return await purge_document(
            document_key,
            graph_store=self._graph_store,
            vector_sync=self._vector_sync,
            cutover_settings=self._cutover_settings,
            cleanup=self._cleanup(),
            tracer=self._tracer,
        )

    async def _require_current_schema(self) -> None:
        """Refuse a write when another handle replaced the stored schema.

        This is the write boundary for schema-dependent graph operations. A
        handle that started with a schema no longer stored cannot write data
        shaped by that schema; it must reopen against the current one.
        """
        stored = await read_stored_schema(self._graph_store)
        expected = stored_schema_fingerprint(self._schema)
        if stored is None:
            return
        current = stored_schema_fingerprint(stored)
        if current != expected:
            raise StaleSchemaError(expected=expected, current=current)

    def _run_record(self) -> RunRecord:
        """Describe the current extraction setup for stamping a document."""
        client = self.effective_mode == "client"
        llm_output: LLMOutputSettings | None = None
        if not client and isinstance(self._llm_extractor, BAMLExtractor):
            llm_output = {
                "include_heading_path": self._llm_extractor.include_heading_path
            }
        return run_record(
            self._schema,
            self.extraction_settings,
            effective_mode=self.effective_mode,
            llm_model=None if client else self.llm_identity,
            prompt_id=(CLIENT_EXTRACTION_PROMPT_ID if client else EXTRACTION_PROMPT_ID),
            llm_output=llm_output,
        )

    def _cleanup(self, error_policy: ErrorPolicy = ErrorPolicy.RAISE) -> CleanupStep:
        """Bind the post-commit cleanup of a Cutover Job to this graph.

        Args:
            error_policy: RAISE propagates the first failure. Any other
                policy records it and continues.

        Returns:
            The cleanup step the live calls and crash recovery both run.
        """
        return functools.partial(
            finish_job,
            graph_store=self._graph_store,
            schema=self._schema,
            embedder=self._embedder,
            vector_store=self._vector_store,
            vector_sync=self._vector_sync,
            tracer=self._tracer,
            llm_concurrency=self._llm_concurrency,
            error_policy=error_policy,
            llm_enabled=self._llm_enabled,
        )

    def _log_escalation(self, report: EscalationReport) -> None:
        """Log an escalation report when the graph has an LLM extractor.

        Args:
            report: The report of one add or update call.
        """
        if self._llm_extractor is None:
            return
        for line in format_escalation(report, self.extraction_settings):
            logger.info("%s", line)

    async def deactivate_match(self, match_id: UUID) -> list[ResolvedEntity]:
        """Deactivate a match, keep its pair apart, and rebuild resolved entities.

        The pair stays apart until :meth:`lift_keep_apart` lifts its block.
        A failure while rebuilding derived facts can occur after the match
        change commits. Retry with :meth:`recompute_derived_facts`.

        Raises:
            ValueError: The match does not exist or an in-flight job has not
                committed it.
        """
        await self._require_current_schema()
        resolved_entities = await deactivate_match(
            match_id,
            schema=self._schema,
            graph_store=self._graph_store,
            embedder=self._embedder,
            vector_sync=self._vector_sync,
            tracer=self._tracer,
        )
        await self.recompute_derived_facts()
        return resolved_entities

    async def lift_keep_apart(self, entity_a_id: UUID, entity_b_id: UUID) -> None:
        """Lift the keep apart block on a pair.

        Nothing is rebuilt here. The pair can match again in a later add,
        consolidation, or re-evaluation.

        Args:
            entity_a_id: One endpoint of the pair.
            entity_b_id: The other endpoint.
        """
        await lift_keep_apart(self._graph_store, entity_a_id, entity_b_id)

    async def list_matches(
        self,
        *,
        entity_id: UUID | None = None,
        limit: int = 100,
        after_key: tuple[str, str] | None = None,
    ) -> list[MatchRecord]:
        """Return committed match records in decided-time order.

        Args:
            entity_id: When set, only matches touching this entity are read.
            limit: Maximum rows, between 1 and 500. Defaults to 100.
            after_key: Keyset cursor ``(decided_at, id)`` from a previous page.

        Returns:
            The match records, in ascending decided-time and id order.
        """
        return await list_matches(
            self._graph_store, entity_id=entity_id, limit=limit, after_key=after_key
        )

    async def list_match_blocks(
        self, *, limit: int = 100, after_key: tuple[str, str] | None = None
    ) -> list[MatchBlock]:
        """Return committed keep apart blocks in creation-time order.

        Args:
            limit: Maximum rows, between 1 and 500. Defaults to 100.
            after_key: Keyset cursor ``(created_at, id)`` from a previous page.

        Returns:
            The keep apart blocks, in ascending creation-time and id order.
        """
        return await list_match_blocks(
            self._graph_store, limit=limit, after_key=after_key
        )

    async def consolidate(self, *, apply: bool = False) -> ConsolidationReport:
        """Ask about every persisted entity and optionally apply the matches.

        Names alone never join two entities. Each entity that has similar
        entities of its type gets questions about them. With apply=True, the
        server LLM answers them when LLM settings exist. Questions without an
        answer stay pending for client work. Pairs with a pending question are
        asked again, and answered pairs are not. Pairs blocked by a keep apart
        block are never applied.
        With apply=True, resolved entities whose embedding failed earlier are
        embedded again.

        Dry-run by default: writes no matches and no questions, and calls no
        model. Pass apply=True
        to write MATCHES edges, derived ResolvedEntity nodes, and the answers.
        If an applied write commits before derived-fact refresh fails, retry
        with :meth:`recompute_derived_facts`.

        A failed read of an entity's candidates does not stop the pass. That
        entity is not compared in this call and the report lists the failure.

        Args:
            apply: Write the confirmed matches, the answers, and the rebuilt
                resolved entities. False produces a report only.

        Returns:
            The confirmed matches, whether applied or not, the question counts,
                the failed LLM requests, the refused matches, and every other
                failure.
        """
        await self._require_current_schema()
        report = await consolidate(
            apply=apply,
            schema=self._schema,
            graph_store=self._graph_store,
            embedder=self._embedder,
            vector_store=self._vector_store,
            vector_sync=self._vector_sync,
            tracer=self._tracer,
            llm_concurrency=self._llm_concurrency,
            llm_enabled=self._llm_enabled,
        )
        if apply:
            await self.recompute_derived_facts()
        return report

    async def reevaluate(self, entity_ids: list[UUID]) -> ReevaluationReport:
        """Ask again about the given entities and update their matches.

        Only pairs among the supplied entities are considered. Names alone never
        match two entities. Every entity with similar entities of this set gets
        one question, answered as in ``consolidate``. Pairs that already have a
        question are asked again.

        A confirmed pair without an active edge gets a MATCHES edge. An active
        edge is deactivated when the answers do not confirm its pair, unless the
        pair still has a pending question or one of its entities failed to
        search. Such an edge stays active and its id appears in
        ``matches_unverified``. Nothing outside the input set is compared, and
        nothing calls this automatically. Derived relationships are then rebuilt
        for the whole graph. If a write commits before
        derived-fact refresh fails, retry with :meth:`recompute_derived_facts`.

        Args:
            entity_ids: The persisted entities to reevaluate, deduped with
                input order preserved.

        Returns:
            Which entities were reevaluated, which matches were added, which
                match edges were deactivated, which were left unverified, the
                question counts, the failed LLM requests, how many inputs had
                no incident added or removed edge, and the refused matches.

        Raises:
            ValueError: An id has no live persisted entity.
        """
        await self._require_current_schema()
        report = await reevaluate(
            entity_ids,
            schema=self._schema,
            graph_store=self._graph_store,
            embedder=self._embedder,
            vector_sync=self._vector_sync,
            tracer=self._tracer,
            llm_concurrency=self._llm_concurrency,
            llm_enabled=self._llm_enabled,
        )
        await self.recompute_derived_facts()
        return report

    async def detect_communities(
        self,
        *,
        apply: bool = False,
        max_cluster_size: int = 10,
        resolution: float = 1.0,
        seed: int | None = 0xDEADBEEF,
    ) -> CommunityDetectionReport:
        """Detect entity communities via hierarchical Leiden.

        Dry-run by default. It produces a report of the communities that the
        call will write before any node is touched. Pass apply=True to write
        them.

        Uses relationships declared in this graph's schema between nodes with
        declared entity labels, then runs hierarchical Leiden off the event
        loop. Stored relationships outside the schema do not affect clustering.
        Every prior run's Community nodes and MEMBER_OF edges are deleted before
        the new ones are written when apply=True. This is a full recompute, not
        an incremental update, so there is no notion of merging this run's
        output with a previous one.

        Args:
            apply: Write the computed communities. False produces a report only.
            max_cluster_size: Forwarded to compute_communities.
            resolution: Forwarded to compute_communities.
            seed: Forwarded to compute_communities.

        Returns:
            A report of every community this call found, applied or not.

        Raises:
            agrag.ingestion.community.CommunityDetectionMissingExtraError:
                graspologic-native is not installed.
        """
        return await detect_communities(
            self._graph_store,
            schema=self._schema,
            embedder=self._embedder,
            vector_sync=self._vector_sync,
            tracer=self._tracer,
            apply=apply,
            max_cluster_size=max_cluster_size,
            resolution=resolution,
            seed=seed,
            llm_enabled=self._llm_enabled,
        )

    async def list_pending_work(
        self, kind: PendingWorkKind, *, limit: int
    ) -> PendingWorkBatch:
        """Return one page of pending work for a client model to perform.

        Each item carries an id, a content version and the untrusted source
        text. The batch also carries the model instructions. For extraction,
        the instructions are the BAML extraction prompt's system message plus
        the result envelope, and each item's input holds the prompt's user
        message for that chunk.

        Args:
            kind: The kind of work to list.
            limit: The largest number of items to return.

        Returns:
            The batch and how many items remain after it.
        """
        if kind is not PendingWorkKind.EXTRACTION:
            return await self._list_enrichment_work(kind, limit=limit)
        rows = await self._graph_store.execute_read(
            pending_chunks_query(), {"limit": limit}
        )
        counts = await self._graph_store.execute_read(count_pending_chunks_query(), {})
        total = int(counts[0]["remaining"]) if counts else 0
        include_heading_path = (
            self._llm_extractor.include_heading_path
            if isinstance(self._llm_extractor, BAMLExtractor)
            else True
        )
        system = ""
        items: list[PendingWorkItem] = []
        for row in rows:
            chunk_id = UUID(str(row["chunk_id"]))
            local_result = stored_local_result(
                row.get("local_result")
                if isinstance(row.get("local_result"), str)
                else None
            )
            section = (
                _section_heading(row.get("heading_path"))
                if include_heading_path
                else None
            )
            source_name = _row_source_name(row)
            system, user = await render_extraction_prompt(
                str(row["text"]),
                section,
                local_result.entities if local_result is not None else None,
                self._schema,
                source_name=source_name,
            )
            items.append(
                PendingWorkItem(
                    item_id=str(chunk_id),
                    content_version=extraction_content_version(
                        chunk_id,
                        str(row["content_hash"]),
                        row.get("extraction_fingerprint"),
                        row.get("schema_fingerprint"),
                        current_schema_fingerprint=stored_schema_fingerprint(
                            self._schema
                        ),
                        prompt_id=CLIENT_EXTRACTION_PROMPT_ID,
                        source_name=source_name,
                    ),
                    input={
                        "text": user,
                        "client_model": row.get("client_model") or "",
                    },
                )
            )
        return PendingWorkBatch(
            kind=kind,
            remaining=max(0, total - len(items)),
            instructions=(
                f"{system}\n\n{RESULT_ENVELOPE_INSTRUCTION}" if system else ""
            ),
            items=items,
        )

    async def submit_work_results(
        self, kind: PendingWorkKind, results: Sequence[WorkResult]
    ) -> SubmitOutcome:
        """Validate and apply client results for pending work.

        Extraction results are judged one by one. Each valid result is applied
        separately, and each invalid result is returned in ``errors`` with its
        reason. Conflicting results for one item id refuse that item only. A
        result that becomes stale can be refused after earlier results are saved.
        An identical repeat changes nothing. Enrichment items are applied one at
        a time; earlier results may be committed if a later item raises. Match
        verdict changes refresh derived facts once after the batch, including
        when a later item raises. If that refresh fails, the match changes remain
        committed; retry with :meth:`recompute_derived_facts`. An extraction
        result stays accepted when a failure follows its commit, such as a match
        question that could not be stored. That failure is listed in
        ``post_commit_failures``. Check ``accepted``, ``errors`` and
        ``post_commit_failures``, and resubmit refused items.

        Args:
            kind: The kind of work being submitted.
            results: The results to validate and apply.

        Returns:
            The number of applied results, one error per refused result, and one
            entry per failure after an applied extraction result was saved.
        """
        results, submission_errors = _collapse_submission(results)
        if kind is not PendingWorkKind.EXTRACTION:
            outcome = await self._submit_enrichment_work(kind, results)
            return outcome.model_copy(
                update={"errors": [*submission_errors, *outcome.errors]}
            )
        if not results:
            return SubmitOutcome(errors=submission_errors, report=report_for([]))
        rows = await self._graph_store.execute_read(
            chunk_work_query(), {"chunk_ids": [result.item_id for result in results]}
        )
        by_id = {str(row["chunk_id"]): row for row in rows}
        errors: list[WorkResultError] = list(submission_errors)
        accepted_items: list[
            tuple[WorkResult, dict[str, object], Chunk, ExtractionReply]
        ] = []
        for result in results:
            row = by_id.get(result.item_id)
            refusal = _item_refusal(
                result, row, stored_schema_fingerprint(self._schema)
            )
            if refusal is not None:
                errors.append(refusal)
                continue
            if row is None or row["llm_state"] == "applied":
                continue
            chunk = Chunk.from_node(
                {
                    "id": str(row["chunk_id"]),
                    "document_node_id": str(row["document_node_id"]),
                    "content_hash": str(row["content_hash"]),
                    "text": row["text"],
                    "provenance": row["provenance"],
                }
            )
            reply, reply_errors = validate_extraction_reply(result.output)
            if reply is not None:
                reply_errors = unknown_type_errors(reply, self._schema)
            if reply is None or reply_errors:
                errors.extend(
                    error.model_copy(update={"item_id": result.item_id})
                    for error in reply_errors
                )
                continue
            accepted_items.append((result, row, chunk, reply))
        accepted = 0
        applied_results: list[AddResult] = []
        post_commit_failures: list[PostCommitFailure] = []
        for result, row, chunk, reply in accepted_items:
            try:
                add_result, cleanup_failures = await self._apply_extraction_result(
                    result, row, chunk, reply
                )
            except _ResultNotAppliedError as refusal:
                if refusal.error is not None:
                    errors.append(refusal.error)
                continue
            applied_results.append(add_result)
            post_commit_failures.extend(
                PostCommitFailure(item_id=result.item_id, failure=failure)
                for failure in cleanup_failures
            )
            accepted += 1
        return SubmitOutcome(
            accepted=accepted,
            errors=errors,
            post_commit_failures=post_commit_failures,
            report=report_for(applied_results),
        )

    async def _list_enrichment_work(
        self, kind: PendingWorkKind, *, limit: int
    ) -> PendingWorkBatch:
        """List one page of group questions, match or community work.

        Group questions about equal names come first, then those about similar
        names. Re-evaluations of joined pairs are listed after all of them.
        """
        enrichment = EnrichmentKind(kind.value)
        if enrichment is EnrichmentKind.MATCH_VERIFICATION:
            groups, open_groups = await list_group_items(
                self._graph_store,
                limit=limit,
                max_chars=ENRICHMENT_PAGE_CHARS,
                schema=self._schema,
            )
            if groups:
                pending = await count_enrichment_items(enrichment, self._graph_store)
                return PendingWorkBatch(
                    kind=kind,
                    remaining=max(0, open_groups - len(groups)) + pending,
                    instructions=GROUP_INSTRUCTIONS,
                    output_schema=GROUP_OUTPUT_SCHEMA,
                    schema_types=[],
                    items=[
                        PendingWorkItem(
                            item_id=item["item_id"],
                            content_version=item["content_version"],
                            input=item["input"],
                        )
                        for item in groups
                    ],
                )
        listed = await list_enrichment_items(
            enrichment.value, self._graph_store, limit=limit, schema=self._schema
        )
        size = 0
        for position, item in enumerate(listed):
            size += len(str(item["input"]))
            if position and size > ENRICHMENT_PAGE_CHARS:
                listed = listed[:position]
                break
        total = await count_enrichment_items(enrichment, self._graph_store)
        return PendingWorkBatch(
            kind=kind,
            remaining=max(0, total - len(listed)),
            instructions=ENRICHMENT_INSTRUCTIONS[enrichment],
            output_schema=ENRICHMENT_OUTPUT_SCHEMA[enrichment],
            schema_types=[],
            items=[
                PendingWorkItem(
                    item_id=item["item_id"],
                    content_version=item["content_version"],
                    input=item["input"],
                )
                for item in listed
            ],
        )

    async def _submit_enrichment_work(
        self, kind: PendingWorkKind, results: Sequence[WorkResult]
    ) -> SubmitOutcome:
        """Apply each match or community result on its own.

        An output that does not fit its kind is refused without a write. Each
        other item runs its own guarded write, and its outcome becomes a count or
        a refusal.
        """
        enrichment = EnrichmentKind(kind.value)
        errors: list[WorkResultError] = []
        valid: list[WorkResult] = []
        for result in results:
            reason = validate_enrichment_output(
                enrichment, result.item_id, result.output
            )
            if reason is None:
                valid.append(result)
                continue
            errors.append(
                WorkResultError(item_id=result.item_id, path="output", message=reason)
            )
        await self._require_current_schema()
        accepted = 0
        match_changed = False
        post_commit_failures: list[PostCommitFailure] = []
        try:
            for result in valid:
                outcome = await apply_enrichment_item(
                    enrichment.value,
                    self._graph_store,
                    item_id=result.item_id,
                    content_version=result.content_version,
                    output=result.output,
                    schema=self._schema,
                    embedder=self._embedder,
                    vector_sync=self._vector_sync,
                )
                status = outcome["status"]
                # A refused answer can still have written its other matches.
                if (
                    status
                    in (ItemStatus.APPLIED, ItemStatus.UNCHANGED, ItemStatus.FAILED)
                    and enrichment is EnrichmentKind.MATCH_VERIFICATION
                ):
                    match_changed = True
                if status is ItemStatus.APPLIED:
                    accepted += 1
                elif status is not ItemStatus.UNCHANGED:
                    errors.append(
                        WorkResultError(
                            item_id=result.item_id,
                            path=_REFUSAL_PATHS[status],
                            message=outcome["error"],
                        )
                    )
        finally:
            if match_changed:
                failures = await advance_matching(
                    [],
                    schema=self._schema,
                    graph_store=self._graph_store,
                    embedder=self._embedder,
                    tracer=self._tracer,
                    llm_concurrency=self._llm_concurrency,
                    vector_store=self._vector_store,
                    vector_sync=self._vector_sync,
                    llm_enabled=self._llm_enabled,
                )
                post_commit_failures.extend(
                    PostCommitFailure(item_id=results[-1].item_id, failure=failure)
                    for failure in failures
                )
                await self.recompute_derived_facts()
        return SubmitOutcome(
            accepted=accepted,
            errors=errors,
            post_commit_failures=post_commit_failures,
        )

    async def _apply_extraction_result(
        self,
        result: WorkResult,
        row: dict[str, object],
        chunk: Chunk,
        reply: ExtractionReply,
    ) -> tuple[AddResult, list[StageFailure]]:
        """Apply one validated extraction result in its own write job.

        Returns:
            The add result of the write the job committed, and the failures the
            post-commit cleanup recorded after that commit.

        Raises:
            _ResultNotAppliedError: The item changed after the submission read it,
                so the job wrote nothing.
        """
        if chunk.id is None:
            raise ValueError("a pending chunk must have an id")
        local_result = row.get("local_result")
        primary = stored_local_result(
            local_result if isinstance(local_result, str) else None
        )
        source_name = _row_source_name(row)
        escalated = validate_extraction(
            convert_reply(
                reply,
                chunk,
                self._schema,
                source_name=source_name,
            ),
            self._schema,
        )
        if primary is not None and accept_escalated(primary, escalated):
            merged = validate_extraction(
                combine_results(primary, escalated), self._schema
            )
        elif primary is not None:
            merged = keep_primary(primary, escalated)
        else:
            merged = escalated
        merged = with_extraction_id(merged)
        rank_group = row.get("llm_rank_group")
        rank_score = row.get("llm_rank_score")
        applied = ChunkLlmWork(
            chunk_id=chunk.id,
            state="applied",
            rank_group=rank_group if isinstance(rank_group, int) else None,
            rank_score=(
                float(rank_score) if isinstance(rank_score, (int, float)) else None
            ),
            local_result=local_result if isinstance(local_result, str) else None,
            client_result=json.dumps(result.output, sort_keys=True),
            client_model=str(result.output.get("client_model") or "client"),
            client_prompt=CLIENT_EXTRACTION_PROMPT_ID,
        )
        document_key = str(row["document_key"])
        affected_rows = await self._graph_store.execute_read(
            chunk_entity_ids_query(), {"chunk_ids": [str(chunk.id)]}
        )
        affected = [UUID(str(item["entity_id"])) for item in affected_rows]
        deferred = DeferredWrites()
        created_entity_ids: list[UUID] = []

        async def pending_write(job_id: UUID) -> AddResult:
            current_rows = await self._graph_store.execute_read(
                chunk_work_query(), {"chunk_ids": [str(chunk.id)]}
            )
            current = current_rows[0] if current_rows else None
            refusal = _item_refusal(
                result, current, stored_schema_fingerprint(self._schema)
            )
            if refusal is not None:
                raise _ResultNotAppliedError(refusal)
            if current is not None and current["llm_state"] == "applied":
                raise _ResultNotAppliedError(None)
            batch_result = await ingest_chunks(
                [chunk],
                [],
                list(merged.entities),
                list(merged.relations),
                [],
                graph_store=self._graph_store,
                embedder=self._embedder,
                graph_schema=self._schema,
                error_policy=ErrorPolicy.RAISE,
                ingestion=IngestStats(documents=0),
                placements={},
                job_id=job_id,
                deferred=deferred,
                dropped=merged.dropped,
                claims=list(merged.claims),
                reuse_chunks=True,
                vector_sync=self._vector_sync,
            )
            created_entity_ids.extend(batch_result.created_entity_ids)
            return batch_result.add_result

        add_result, cleanup_failures, _ = await run_cutover_job(
            verb="update",
            document_key=document_key,
            affected_entity_ids=affected,
            graph_store=self._graph_store,
            settings=self._cutover_settings,
            pending_write=pending_write,
            cleanup=self._cleanup(ErrorPolicy.RAISE),
            deferred=deferred,
            close_document_node_id=None,
            in_place=InPlaceRefresh(
                document_node_id=Document.node_id_for(document_key=document_key),
                chunk_ids=[chunk.id],
                extraction_fingerprint=None,
                llm_work=[applied],
            ),
            keep_node_ids=[chunk.id],
            created_entity_ids=created_entity_ids,
            change=None,
            tracer=self._tracer,
            vector_sync=self._vector_sync,
            expected_schema_fingerprint=stored_schema_fingerprint(self._schema),
        )
        return add_result, cleanup_failures

    async def repair_vectors(
        self, kinds: Sequence[VectorKind] | None = None, *, prune: bool = False
    ) -> VectorRepairResult:
        """Re-embed missing committed vectors and optionally prune absent nodes.

        Args:
            kinds: Collections to repair. None repairs all four kinds.
            prune: Delete store ids whose nodes no longer exist in the graph.

        Returns:
            Checked, missing, upserted and pruned counts and failures per kind.

        Raises:
            ValueError: The graph uses graph-native vector indexes.
        """
        if self._vector_sync is None:
            raise ValueError("repair_vectors requires an external vector store")
        return await self._vector_sync.repair(kinds, prune=prune)
