"""Community detection: hierarchical Leiden over the entity graph."""

import asyncio
import inspect
import json
import logging
from collections import Counter, defaultdict
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, cast
from uuid import UUID, uuid4

from opentelemetry.trace import Tracer

from agrag.common.data_models.community import (
    COMMUNITY_LABEL,
    MEMBER_OF_RELATION,
    Community,
)
from agrag.common.data_models.entity import Entity, leaf_label_of_merge_key
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.relation import Relation
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.data_models.vector_record import VectorKind
from agrag.common.validation import (
    require_positive_batch_size,
    require_positive_max_concurrency,
)
from agrag.cypher.community_write import (
    delete_communities_batch_query,
    member_merge_keys_query,
)
from agrag.cypher.relations import fetch_all_relations_query_cursor
from agrag.cypher.vector_targets import community_ids_query
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.entities import load_entities
from agrag.ingestion.reports import CommunityDetectionReport
from agrag.ingestion.vector_sync import VectorSync
from agrag.loaders.types import ErrorPolicy
from agrag.observability import get_tracer, record_stage_failure


if TYPE_CHECKING:
    from baml_py import ClientRegistry

    from agrag.llm.baml_client.runtime import BamlCallOptions
    from agrag.llm.baml_client.types import CommunityReport, SchemaTypeInput


logger = logging.getLogger(__name__)

WeightedEdge = tuple[str, str, float, str]
"""One domain relation as (source_id, target_id, weight, relation_type)."""


def _stamp_report_inputs(
    communities: list[Community],
    labels_by_id: Mapping[UUID, str],
    edges: list[WeightedEdge],
) -> None:
    """Record the entity and relation types used to build each report.

    Theme search uses this record to hide a report after a relation type is
    removed or an endpoint pair is no longer allowed by the schema.

    Args:
        communities: The communities to stamp, mutated in place.
        labels_by_id: The entity type of each known member, keyed by id.
        edges: The current-schema edges used for detection.
    """
    for community in communities:
        members = {str(member_id) for member_id in community.member_ids}
        community.member_types = sorted(
            {
                labels_by_id[member_id]
                for member_id in community.member_ids
                if member_id in labels_by_id
            }
        )
        internal = [edge for edge in edges if edge[0] in members and edge[1] in members]
        community.relation_types = sorted({edge[3] for edge in internal})
        triples: set[str] = set()
        for source, target, _weight, relation in internal:
            source_label = labels_by_id.get(UUID(source))
            target_label = labels_by_id.get(UUID(target))
            if source_label is not None and target_label is not None:
                triples.add(json.dumps([source_label, relation, target_label]))
        community.endpoint_triples = sorted(triples)


class CommunityDetectionMissingExtraError(Exception):
    """Raised when graspologic-native is not installed."""

    def __init__(self, extra: str = "community") -> None:
        """Bind the missing extra's name to the error."""
        super().__init__(
            f"Community detection needs the '{extra}' extra: "
            f"pip install 'agentic-graphrag[{extra}]'"
        )


async def fetch_relation_edges(
    graph_store: GraphStore | GraphStoreTransaction,
    *,
    schema: GraphSchema,
    page_size: int = 5000,
) -> list[WeightedEdge]:
    """Return current-schema entity relations as weighted edge tuples.

    Weight is len(source_chunk_ids) (attestation count). A relation with
    no attested chunks contributes weight 0.0, so an unsupported edge
    cannot inflate clustering or a community report importance. Two
    entities connected by more than one distinct relation type contribute
    one edge tuple per type. graspologic_native sums parallel-edge
    weights when it builds its own adjacency.

    Only relations whose type is declared in the schema and whose endpoints
    both carry a declared entity label are read. Pages by keyset on
    ``(a.id, b.id, type(r), r.id)``.

    Args:
        graph_store: Where the relations are read from.
        schema: The active entity and relation types for this graph.
        page_size: Rows fetched per page.

    Returns:
        Edge tuples as (source_id_str, target_id_str, weight, rel_type).
    """
    edges: list[WeightedEdge] = []
    last_a = ""
    last_b = ""
    last_type = ""
    last_rel_id = ""
    entity_labels = [entity.label for entity in schema.entities]
    relation_types = [relation.label for relation in schema.relations]
    query = fetch_all_relations_query_cursor(
        entity_labels=entity_labels,
        relation_types=relation_types,
    )
    while True:
        rows = await graph_store.execute_read(
            query,
            {
                "last_a": last_a,
                "last_b": last_b,
                "last_type": last_type,
                "last_rel_id": last_rel_id,
                "limit": page_size,
                "entity_labels": entity_labels,
                "relation_types": relation_types,
            },
        )
        if not rows:
            break
        for row in rows:
            scids = row.get("source_chunk_ids") or []
            edges.append(
                (
                    str(row["source_id"]),
                    str(row["target_id"]),
                    float(len(scids)),
                    str(row["rel_type"]),
                )
            )
        if len(rows) < page_size:
            break
        last_a = str(rows[-1]["source_id"])
        last_b = str(rows[-1]["target_id"])
        last_type = str(rows[-1]["rel_type"])
        last_rel_id = str(rows[-1]["rel_id"])
    return edges


def compute_communities(
    edges: list[WeightedEdge],
    *,
    max_cluster_size: int = 10,
    resolution: float = 1.0,
    seed: int | None = 0xDEADBEEF,
) -> list[Community]:
    """Run hierarchical Leiden and return level-0 communities.

    CPU-bound and synchronous. Callers on the event loop must run this with
    asyncio.to_thread (see chunk_documents for the same pattern with
    chunking). Only level 0 is kept. Higher levels are computed for
    max_cluster_size capping but never persisted.

    After clustering, one extra pass over the same edge list computes a
    structural-importance signal, entirely from data already in memory.
    No new dependency and no new query. graspologic exposes no general
    centrality function (see the follow-up research this refinement is
    based on).

    - Each community internal_weight (total weight of edges where both
       endpoints are its members). It signals which communities get a
       real LLM report instead of a heuristic one.
    - Each member local weight (weight of its own internal edges).
      It orders member_ids highest-first, so the most representative
      members lead the list for both a large qualifying community's
      token-budget-truncated LLM prompt and a heuristic report's
      few-name summary.

    Args:
        edges: The weighted edge list from fetch_relation_edges, as
            (source_id, target_id, weight, relation_type) tuples.
        max_cluster_size: The size ceiling a cluster is split past, at every
            level.
        resolution: Leiden's resolution parameter.
        seed: Random seed for reproducibility. None uses the native
            default.

    Returns:
        One Community per level-0 cluster with two or more members, with
            member_ids ordered by local weight descending and internal_weight
            set. Reports (title, summary, rating, findings) are left empty.
            Report generation fills them.

    Raises:
        CommunityDetectionMissingExtraError: graspologic-native is not
            installed.
    """
    try:
        import graspologic_native  # noqa: PLC0415
    except ImportError as exc:
        raise CommunityDetectionMissingExtraError from exc

    clusters = graspologic_native.hierarchical_leiden(  # ty: ignore[unresolved-attribute]
        edges=[(source, target, weight) for source, target, weight, _ in edges],
        max_cluster_size=max_cluster_size,
        resolution=resolution,
        seed=seed,
        use_modularity=True,
    )

    cluster_of: dict[str, int] = {c.node: c.cluster for c in clusters if c.level == 0}

    member_weight: dict[str, float] = defaultdict(float)
    community_weight: dict[int, float] = defaultdict(float)
    for source, target, weight, _rel_type in edges:
        source_cluster = cluster_of.get(source)
        target_cluster = cluster_of.get(target)
        if source_cluster is None or target_cluster is None:
            continue
        if source_cluster != target_cluster:
            continue
        community_weight[source_cluster] += weight
        member_weight[source] += weight
        member_weight[target] += weight

    members_by_cluster: dict[int, list[str]] = defaultdict(list)
    for node, cluster in cluster_of.items():
        members_by_cluster[cluster].append(node)

    return [
        Community(
            id=uuid4(),
            title="",
            summary="",
            rating=0.0,
            rating_explanation="",
            member_ids=[
                UUID(n)
                for n in sorted(
                    member_nodes, key=lambda n: member_weight[n], reverse=True
                )
            ],
            internal_weight=community_weight[cluster],
        )
        for cluster, member_nodes in members_by_cluster.items()
        if len(member_nodes) >= 2
    ]


_DEFAULT_DELETE_BATCH_SIZE = 1000


async def delete_all_communities(
    graph_store: GraphStore | GraphStoreTransaction,
    *,
    batch_size: int = _DEFAULT_DELETE_BATCH_SIZE,
) -> None:
    """Delete every Community node and its edges, in batches.

    Repeats the bounded delete until a batch reports fewer than
    batch_size rows deleted.

    Args:
        graph_store: Where the delete runs. Accepts either a
            ``GraphStore`` or a ``GraphStoreTransaction`` handle so a
            ``store.run_in_transaction`` callback can delete and rewrite
            communities atomically.
        batch_size: Community nodes deleted per statement.
    """
    require_positive_batch_size(batch_size)
    while True:
        rows = await graph_store.execute_write(
            delete_communities_batch_query(), {"limit": batch_size}
        )
        deleted = rows[0]["deleted"] if rows else 0
        if deleted < batch_size:
            break


_DEFAULT_MIN_IMPORTANCE_FOR_LLM_REPORT = 5.0
_DEFAULT_REPORT_BATCH_SIZE = 8
_DEFAULT_MAX_MEMBERS_PER_PROMPT = 20
_DEFAULT_MAX_RELATIONS_PER_PROMPT = 20


def _relation_summaries_for(
    community: Community,
    edges: list[WeightedEdge],
    entities_by_id: dict[UUID, Entity],
    *,
    max_relations: int,
) -> list[str]:
    """Return one "source REL_TYPE target" line per internal edge.

    Only edges whose both endpoints are members of the community count.
    An endpoint whose Entity was not loaded (its name is unknown) drops
    the line rather than showing the LLM a raw UUID. Lines are ordered by
    attestation weight descending, most-attested relations first, and
    truncated to max_relations to bound the batch prompt's token budget.
    """
    member_ids = {str(m) for m in community.member_ids}
    summaries: list[tuple[float, str]] = []
    for source, target, weight, rel_type in edges:
        if source not in member_ids or target not in member_ids:
            continue
        try:
            source_id = UUID(source)
            target_id = UUID(target)
        except ValueError:
            continue
        source_entity = entities_by_id.get(source_id)
        target_entity = entities_by_id.get(target_id)
        if source_entity is None or target_entity is None:
            continue
        summaries.append(
            (weight, f"{source_entity.name} {rel_type} {target_entity.name}")
        )
    summaries.sort(key=lambda item: item[0], reverse=True)
    return [text for _, text in summaries[:max_relations]]


def _entity_summary(entity: Entity, schema: GraphSchema | None) -> str:
    """Return an entity's embedding text with its effective declared type appended.

    The type is what the entity shows as under the schema, so a removed type
    reports its nearest declared ancestor. "none" marks an entity with no
    declared type.
    """
    declared = schema.visible_type(entity.label) if schema is not None else None
    return f"{entity.embedding_text} (type: {declared or 'none'})"


def _apply_heuristic_report(
    community: Community, entities_by_id: dict[UUID, Entity]
) -> None:
    """Fill in a cheap, deterministic report with no LLM call.

    Used for communities below min_importance_for_llm_report, and as the
    fallback for any community a batch LLM call did not return a report
    for. member_ids is already ordered by local internal weight descending
    (compute_communities), so the first few really are the community's
    most central, most representative members -- this path is still free
    (no new computation here), it just reuses an ordering already
    produced.
    """
    names = [
        entities_by_id[m].name for m in community.member_ids[:3] if m in entities_by_id
    ]
    community.title = ", ".join(names) or f"Community of {len(community.member_ids)}"
    community.summary = (
        f"A community of {len(community.member_ids)} entities including "
        f"{', '.join(names)}."
    )
    community.rating = min(10.0, community.internal_weight / 2)
    community.rating_explanation = (
        "Rated by internal edge weight; no LLM summary generated."
    )
    community.findings = []
    community.report_source = "template"


async def generate_community_reports(  # noqa: PLR0915
    communities: list[Community],
    entities_by_id: dict[UUID, Entity],
    *,
    edges: list[WeightedEdge] | None = None,
    min_importance_for_llm_report: float = _DEFAULT_MIN_IMPORTANCE_FOR_LLM_REPORT,
    batch_size: int = _DEFAULT_REPORT_BATCH_SIZE,
    max_members_per_prompt: int = _DEFAULT_MAX_MEMBERS_PER_PROMPT,
    max_relations_per_prompt: int = _DEFAULT_MAX_RELATIONS_PER_PROMPT,
    max_concurrency: int = 4,
    error_policy: ErrorPolicy = ErrorPolicy.SKIP,
    tracer: Tracer | None = None,
    schema: GraphSchema | None = None,
    llm_enabled: bool = True,
) -> list[StageFailure]:
    """Generate a report for each community, in place.

    Communities at or above min_importance_for_llm_report (internal_weight
    -- total weight of edges internal to the community, set by
    compute_communities) get a real LLM-generated report, batch_size per
    call, bounding total call count at scale. internal_weight, not raw
    member count, decides this: a small but
    densely-attested community can matter more than a larger sparse one.
    Communities below the threshold -- most of a large graph's communities,
    which sit near the max_cluster_size floor -- get
    _apply_heuristic_report's deterministic report instead, no LLM call at
    all.

    A qualifying community's member list is truncated to its top
    max_members_per_prompt members (already ordered by local weight
    descending) before it enters the batch prompt, protecting the batch
    call's token budget from one oversized community without an arbitrary
    cut -- the members dropped are the least central ones. When edges is
    given, each community's prompt also carries its internal
    "source REL_TYPE target" lines (most-attested first, truncated to
    max_relations_per_prompt), so the report can state connections the
    evidence actually attests; a relation whose endpoint Entity was not
    loaded is omitted.

    When the ``llm`` extra (baml-py) is not installed, or no LLM settings
    are configured, qualifying communities fall back to the heuristic
    report: with ErrorPolicy SKIP a warning is logged and the pipeline
    completes, with RAISE the ImportError or a RuntimeError propagates.

    A batch call failure does not block other batches: it is recorded as
    one StageFailure per community in that batch, each of which then falls
    back to the heuristic report, matching the failure-tolerance shape
    merge.py's description-summarization step already uses. Each reply is
    matched to the community whose number it carries. A missing, duplicated
    or out-of-range number leaves that community with the heuristic report,
    and one warning per batch names the communities left out.

    Args:
        communities: The communities to summarize, mutated in place.
        entities_by_id: Every entity the reports will read, keyed by id,
            for building each community's member-summary context.
        edges: The weighted edge list from fetch_relation_edges, used to
            build each community's attested-relation context. None omits
            relation context from the prompts.
        min_importance_for_llm_report: The internal_weight floor a
            community must meet to get a real LLM report instead of the
            heuristic one.
        batch_size: Communities summarized per LLM call.
        max_members_per_prompt: Members per community fed into the LLM
            prompt, highest-centrality first.
        max_relations_per_prompt: Attested-relation lines per community
            fed into the LLM prompt, most-attested first.
        max_concurrency: Max concurrent SummarizeCommunities calls.
        error_policy: RAISE propagates a batch call failure, a missing
            ``llm`` extra, or missing LLM settings; anything else records
            it or falls back and continues.
        tracer: Opens one span per batch.
        schema: Declared entity types. Each batch describes the member types
            it contains, with their descriptions.
        llm_enabled: Whether a model may write reports. False gives every
            community a template and leaves the heavy ones pending for a
            client, without loading LLM settings.

    Returns:
        One StageFailure per community whose batch call failed.
    """
    resolved_tracer = get_tracer(tracer)
    require_positive_batch_size(batch_size)
    require_positive_max_concurrency(max_concurrency)
    _stamp_report_inputs(
        communities,
        {entity_id: entity.label for entity_id, entity in entities_by_id.items()},
        edges or [],
    )

    llm_candidates = []
    for community in communities:
        heavy = community.internal_weight >= min_importance_for_llm_report
        if heavy and llm_enabled:
            llm_candidates.append(community)
        else:
            _apply_heuristic_report(community, entities_by_id)
            if heavy:
                community.report_source = "pending"

    failures: list[StageFailure] = []
    if not llm_candidates:
        return failures

    try:
        from agrag.llm.baml_client import b as baml_client  # noqa: PLC0415
        from agrag.llm.baml_client.types import CommunityInput  # noqa: PLC0415
    except ImportError:
        if error_policy is ErrorPolicy.RAISE:
            raise
        logger.warning(
            "The 'llm' extra is not installed; communities fall back to "
            "heuristic reports. Install agentic-graphrag[llm] for "
            "LLM-generated community reports."
        )
        for community in llm_candidates:
            _apply_heuristic_report(community, entities_by_id)
        return failures

    from agrag.ingestion.extract import load_extraction_llm_settings  # noqa: PLC0415
    from agrag.llm.client_registry import build_client_registry  # noqa: PLC0415
    from agrag.llm.retry import call_with_retry  # noqa: PLC0415

    settings = load_extraction_llm_settings()
    if settings is None:
        if error_policy is ErrorPolicy.RAISE:
            raise RuntimeError(
                "Community reports need LLM settings: set EXTRACTION_LLM_CLIENTS, "
                "or LLM_BASE_URL and LLM_MODEL_ID."
            )
        logger.warning(
            "No LLM settings are set, so communities get template reports with "
            "no LLM call. Set EXTRACTION_LLM_CLIENTS, or LLM_BASE_URL and "
            "LLM_MODEL_ID."
        )
        for community in llm_candidates:
            _apply_heuristic_report(community, entities_by_id)
        return failures
    baml_options: BamlCallOptions = {
        "client_registry": cast(
            "ClientRegistry",
            build_client_registry(
                settings.clients,
                strategy=settings.strategy,
                request_timeout_ms=settings.retry.request_timeout_ms,
            ),
        )
    }
    retry = settings.retry

    relation_context = {
        community.id: _relation_summaries_for(
            community,
            edges or [],
            entities_by_id,
            max_relations=max_relations_per_prompt,
        )
        for community in llm_candidates
    }

    sem = asyncio.Semaphore(max_concurrency)

    async def _batch(batch: list[Community]) -> None:
        async with sem:
            with resolved_tracer.start_as_current_span(
                "agrag.community.report_batch",
                attributes={"agrag.batch_size": len(batch)},
            ):
                inputs = [
                    CommunityInput(
                        entity_summaries=[
                            _entity_summary(entities_by_id[m], schema)
                            for m in c.member_ids[:max_members_per_prompt]
                            if m in entities_by_id
                        ],
                        relation_summaries=relation_context[c.id],
                    )
                    for c in batch
                ]
                labels = [
                    entities_by_id[member].label
                    for community in batch
                    for member in community.member_ids[:max_members_per_prompt]
                    if member in entities_by_id
                ]
                type_inputs = cast(
                    "list[SchemaTypeInput]",
                    schema.type_descriptions(labels) if schema is not None else [],
                )
                try:
                    summarize = baml_client.SummarizeCommunities
                    parameters = inspect.signature(summarize).parameters
                    supports_options = "baml_options" in parameters or any(
                        parameter.kind is inspect.Parameter.VAR_KEYWORD
                        for parameter in parameters.values()
                    )
                    if supports_options:
                        reports = await call_with_retry(
                            lambda options: summarize(
                                communities=inputs,
                                type_descriptions=type_inputs,
                                baml_options=cast("BamlCallOptions", options),
                            ),
                            retry,
                            options=baml_options,
                            tracer=tracer,
                            function="SummarizeCommunities",
                        )
                    else:
                        summarize_without_options = cast(
                            "Callable[..., Awaitable[list[CommunityReport]]]",
                            summarize,
                        )
                        reports = await call_with_retry(
                            lambda options: summarize_without_options(
                                communities=inputs,
                                type_descriptions=type_inputs,
                            ),
                            retry,
                            tracer=tracer,
                            function="SummarizeCommunities",
                        )
                except Exception as exc:  # noqa: BLE001
                    if error_policy is ErrorPolicy.RAISE:
                        raise
                    trace_id, span_id = record_stage_failure(exc)
                    for community in batch:
                        failures.append(
                            StageFailure(
                                item_id=str(community.id),
                                error_type=type(exc).__name__,
                                error_message=str(exc),
                                trace_id=trace_id,
                                span_id=span_id,
                            )
                        )
                        _apply_heuristic_report(community, entities_by_id)
                else:
                    counts = Counter(report.community_number for report in reports)
                    reports_by_number = {
                        report.community_number: report
                        for report in reports
                        if counts[report.community_number] == 1
                    }
                    missing = [
                        number
                        for number in range(1, len(batch) + 1)
                        if number not in reports_by_number
                    ]
                    if missing:
                        logger.warning(
                            "Community reports are missing for numbers %s; those "
                            "communities get template reports.",
                            ", ".join(str(number) for number in missing),
                        )
                    for number, community in enumerate(batch, start=1):
                        report = reports_by_number.get(number)
                        if report is None:
                            _apply_heuristic_report(community, entities_by_id)
                            continue
                        community.title = report.title
                        community.summary = report.summary
                        # Field(ge=0.0, le=10.0) only validates at construction, not
                        # on this plain attribute assignment, so an out-of-range
                        # LLM rating must be clamped explicitly here.
                        community.rating = max(0.0, min(10.0, report.rating))
                        community.rating_explanation = report.rating_explanation
                        community.findings = report.findings
                        community.report_source = "llm"

    batches = [
        llm_candidates[i : i + batch_size]
        for i in range(0, len(llm_candidates), batch_size)
    ]
    await asyncio.gather(*(_batch(b) for b in batches))

    return failures


_DEFAULT_EMBED_BATCH_SIZE = 256


async def embed_communities(
    communities: list[Community],
    *,
    embedder: Embedder,
    batch_size: int = _DEFAULT_EMBED_BATCH_SIZE,
    max_concurrency: int = 4,
    tracer: Tracer | None = None,
    vector_sync: VectorSync | None = None,
) -> list[StageFailure]:
    """Compute each community's embedding from its report text, in place.

    Called after generate_community_reports and before to_node_record(), so
    the vector is already present on the very first (and only) write a
    graph-native replace cycle makes. External-store writes happen after the
    graph replacement, so this function leaves models unchanged in that mode.

    Embedder.embed's contract makes no chunking guarantee (see
    agrag/embedding/base.py), so at 1M+ entity scale, where a full recompute
    can produce 100,000+ communities, this batches the embed() calls itself
    rather than passing every community's text in one call.

    A batch embed() failure does not block other batches: it is recorded as
    one StageFailure per community in that batch, matching the
    failure-tolerance shape generate_community_reports already uses. Those
    communities keep embedding=None and still get written by
    Community.to_node_record(), which omits the embedding property when it
    is None, rather than being dropped from the graph.

    Args:
        communities: The communities to embed, mutated in place.
        embedder: Computes one vector per community's embedding_text.
        batch_size: Communities embedded per embed() call.
        max_concurrency: Max concurrent embed calls.
        tracer: Opens one span per batch.
        vector_sync: Suppresses graph embedding assignment when set.

    Returns:
        One StageFailure per community whose batch embed() call failed.
    """
    resolved_tracer = get_tracer(tracer)
    require_positive_batch_size(batch_size)
    require_positive_max_concurrency(max_concurrency)
    if not communities:
        return []
    if vector_sync is not None:
        return []
    sem = asyncio.Semaphore(max_concurrency)
    failures: list[StageFailure] = []

    async def _batch(batch: list[Community]) -> None:
        async with sem:
            with resolved_tracer.start_as_current_span(
                "agrag.community.embed_batch",
                attributes={"agrag.batch_size": len(batch)},
            ):
                try:
                    vectors = await embedder.embed([c.embedding_text for c in batch])
                except Exception as exc:  # noqa: BLE001
                    trace_id, span_id = record_stage_failure(exc)
                    for community in batch:
                        failures.append(
                            StageFailure(
                                item_id=str(community.id),
                                error_type=type(exc).__name__,
                                error_message=str(exc),
                                trace_id=trace_id,
                                span_id=span_id,
                            )
                        )
                    return
                for community, vector in zip(batch, vectors, strict=True):
                    community.embedding = vector

    batches = [
        communities[i : i + batch_size] for i in range(0, len(communities), batch_size)
    ]
    await asyncio.gather(*(_batch(b) for b in batches))
    return failures


def required_member_ids(
    communities: list[Community],
    *,
    min_importance_for_llm_report: float = _DEFAULT_MIN_IMPORTANCE_FOR_LLM_REPORT,
    max_members_per_prompt: int = _DEFAULT_MAX_MEMBERS_PER_PROMPT,
) -> set[UUID]:
    """Return the member ids generate_community_reports will actually read.

    An LLM-qualifying community only needs its top max_members_per_prompt
    members (already ordered by local weight, highest first); a
    heuristic-report community only needs its top 3. Since level-0
    clusters are capped by max_cluster_size and typically much smaller
    than max_members_per_prompt, this mainly saves by excluding isolated
    entities and any entity type detect_communities() never touches, not
    by truncating within a community.

    Args:
        communities: The communities generate_community_reports will run
            over.
        min_importance_for_llm_report: Must match the value
            generate_community_reports is called with, or the two
            functions disagree about which communities are LLM-qualifying.
        max_members_per_prompt: Must match the value
            generate_community_reports is called with.

    Returns:
        The union of every community's needed member ids.
    """
    needed: set[UUID] = set()
    for community in communities:
        if community.internal_weight >= min_importance_for_llm_report:
            needed.update(community.member_ids[:max_members_per_prompt])
        else:
            needed.update(community.member_ids[:3])
    return needed


_WRITE_BATCH_SIZE = 5000


async def _clear_communities(
    graph_store: GraphStore, *, vector_sync: VectorSync | None = None
) -> None:
    """Delete every stored community and its membership edges."""
    old_rows = (
        await graph_store.execute_read(community_ids_query(), {})
        if vector_sync is not None
        else []
    )
    old_ids = [
        UUID(str(row["id"]))
        for row in old_rows
        if isinstance(row, dict) and row.get("id") is not None
    ]
    await graph_store.run_in_transaction(delete_all_communities)
    if vector_sync is not None:
        await vector_sync.delete_absent(VectorKind.COMMUNITY, old_ids)


async def _replace_community_nodes(
    graph_store: GraphStore,
    communities: list[Community],
    *,
    vector_sync: VectorSync | None = None,
) -> None:
    """Write the communities and their MEMBER_OF edges in one transaction.

    The write first deletes every earlier community, so a failure leaves the
    previous communities in place. External vectors are synced only after the
    replacement transaction commits.
    """

    async def replace(tx: GraphStoreTransaction) -> None:
        await delete_all_communities(tx)
        for start in range(0, len(communities), _WRITE_BATCH_SIZE):
            batch = communities[start : start + _WRITE_BATCH_SIZE]
            await tx.upsert_nodes(COMMUNITY_LABEL, [c.to_node_record() for c in batch])
        buffer: list = []
        for community in communities:
            for member_id in community.member_ids:
                buffer.append(
                    Relation(
                        id=uuid4(),
                        type=MEMBER_OF_RELATION,
                        source_id=member_id,
                        target_id=community.id,
                    ).to_relation_record()
                )
                if len(buffer) >= _WRITE_BATCH_SIZE:
                    await tx.upsert_relations(buffer)
                    buffer = []
        if buffer:
            await tx.upsert_relations(buffer)

    old_rows = (
        await graph_store.execute_read(community_ids_query(), {})
        if vector_sync is not None
        else []
    )
    old_ids = [
        UUID(str(row["id"]))
        for row in old_rows
        if isinstance(row, dict) and row.get("id") is not None
    ]
    await graph_store.register_relation_types([MEMBER_OF_RELATION])
    await graph_store.run_in_transaction(replace)
    if vector_sync is not None:
        await vector_sync.replace_communities(communities, old_ids=old_ids)


async def _write_communities(
    graph_store: GraphStore,
    communities: list[Community],
    edges: list[WeightedEdge],
    *,
    embedder: Embedder,
    tracer: Tracer | None,
    schema: GraphSchema,
    vector_sync: VectorSync | None = None,
    llm_enabled: bool = True,
) -> list[StageFailure]:
    """Report, embed and store the communities, replacing earlier ones."""
    entities_by_id = await load_entities(
        graph_store, list(required_member_ids(communities)), tracer=tracer
    )
    failures = await generate_community_reports(
        communities,
        entities_by_id,
        edges=edges,
        error_policy=ErrorPolicy.SKIP,
        tracer=tracer,
        schema=schema,
        llm_enabled=llm_enabled,
    )
    # The report reads only some members, but theme search must know the type of
    # every member and relation to hide a report after the schema changes.
    member_ids = [
        str(member_id)
        for community in communities
        for member_id in community.member_ids
    ]
    labels_by_id: dict[UUID, str] = {}
    for start in range(0, len(member_ids), _WRITE_BATCH_SIZE):
        rows = await graph_store.execute_read(
            member_merge_keys_query(),
            {"member_ids": member_ids[start : start + _WRITE_BATCH_SIZE]},
        )
        for row in rows:
            labels_by_id[UUID(str(row["id"]))] = leaf_label_of_merge_key(
                str(row["merge_key"])
            )
    _stamp_report_inputs(communities, labels_by_id, edges)
    failures += await embed_communities(
        communities,
        embedder=embedder,
        tracer=tracer,
        vector_sync=vector_sync,
    )
    await _replace_community_nodes(graph_store, communities, vector_sync=vector_sync)
    return failures


async def detect_communities(
    graph_store: GraphStore,
    *,
    schema: GraphSchema,
    embedder: Embedder,
    tracer: Tracer | None = None,
    apply: bool = False,
    vector_sync: VectorSync | None = None,
    max_cluster_size: int = 10,
    resolution: float = 1.0,
    seed: int | None = 0xDEADBEEF,
    llm_enabled: bool = True,
) -> CommunityDetectionReport:
    """Detect entity communities via hierarchical Leiden.

    Reads relationships declared by the active schema between nodes carrying
    declared entity labels. Stored relationships outside the schema do not
    affect clustering. It builds a weighted edge list and runs hierarchical
    Leiden off the event loop. With ``apply=True`` the run is a full recompute:
    it deletes every earlier Community node and MEMBER_OF edge before it stores
    the new ones.

    Args:
        graph_store: Where relations and entities are read and communities are
            written.
        schema: The active entity and relation types for this graph.
        embedder: Embeds the community summaries.
        tracer: Opens the detection span. None opens no recorded span.
        apply: Write the communities. False returns a report only.
        vector_sync: Mirrors community vectors outside the graph when set.
        max_cluster_size: Forwarded to ``compute_communities``.
        resolution: Forwarded to ``compute_communities``.
        seed: Forwarded to ``compute_communities``.
        llm_enabled: Whether a model may write reports. False leaves the heavy
            communities pending for a client and calls no model.

    Returns:
        A report of every community found, applied or not. A community report
        failure appears in ``failures``.

    Raises:
        CommunityDetectionMissingExtraError: graspologic-native is not
            installed.
    """
    with get_tracer(tracer).start_as_current_span("agrag.ingestion.detect_communities"):
        edges = await fetch_relation_edges(graph_store, schema=schema)
        if not edges:
            if not apply:
                return CommunityDetectionReport(
                    communities=[], applied=False, failures=[]
                )
            await _clear_communities(graph_store, vector_sync=vector_sync)
            return CommunityDetectionReport(communities=[], applied=True, failures=[])

        communities = await asyncio.to_thread(
            compute_communities,
            edges,
            max_cluster_size=max_cluster_size,
            resolution=resolution,
            seed=seed,
        )
        if not apply:
            return CommunityDetectionReport(
                communities=communities, applied=False, failures=[]
            )
        if not communities:
            await _clear_communities(graph_store, vector_sync=vector_sync)
            return CommunityDetectionReport(communities=[], applied=True, failures=[])
        failures = await _write_communities(
            graph_store,
            communities,
            edges,
            embedder=embedder,
            tracer=tracer,
            schema=schema,
            vector_sync=vector_sync,
            llm_enabled=llm_enabled,
        )
        return CommunityDetectionReport(
            communities=communities, applied=True, failures=failures
        )
