"""Resolve mentions and persisted entities against the graph.

Ingestion, consolidation, and re-evaluation call the functions here. Each
builds its candidates and neighbor context, runs one ``Resolver`` pass, and
returns the result.
"""

import hashlib
from collections import defaultdict
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from opentelemetry.trace import Tracer

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.community import MEMBER_OF
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import ExtractedEntity, ExtractedRelation
from agrag.common.data_models.graph_schema import UNVERIFIED_MATCH, GraphSchema
from agrag.common.data_models.provenance import TextProvenance
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.data_models.structure import (
    HAS_ACTIVATION,
    HAS_CHILD,
    HAS_DOCUMENT,
    HAS_PART,
)
from agrag.common.text import normalize_text
from agrag.cypher.entities import fetch_all_by_label_query, fetch_by_merge_keys_query
from agrag.cypher.resolution_read import fetch_decided_pairs_query
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.serialize import parse_entity_node
from agrag.ingestion.resolve.candidate_source import (
    GraphCandidateSource,
    PersistedCandidateSource,
    build_relation_neighbors,
    fetch_persisted_neighbors,
    persisted_candidate_indices,
    read_candidates,
)
from agrag.ingestion.resolve.exact_groups import exact_resolution_groups
from agrag.ingestion.resolve.resolver import (
    Comparator,
    ExactMatch,
    FuzzyMatch,
    LLMVerify,
    ResolutionGroup,
    ResolutionResult,
    Resolver,
)
from agrag.ingestion.resolve.zone_classifier import DEFAULT_LLM_CONCURRENCY
from agrag.loaders.types import ErrorPolicy
from agrag.observability import get_tracer, record_swallowed_exception
from agrag.vectordb.base import VectorStore


# Relationship types Graph.open() always registers. Resolution leaves them out
# of the neighbor context it gives to the LLM.
BUILTIN_RELATION_TYPES = [
    "MENTIONED_IN",
    MEMBER_OF,
    HAS_PART,
    "NEXT_CHUNK",
    HAS_CHILD,
    HAS_DOCUMENT,
    HAS_ACTIVATION,
    "MATCHES",
    "RESOLVED_AS",
    "KEEP_APART",
    UNVERIFIED_MATCH,
]


# The most committed entities of one label compared whole when the candidate
# search finds none.
FALLBACK_ENTITY_LIMIT = 128


async def _already_decided_pairs(
    ids_by_index: dict[int, UUID],
    candidates_by_index: Mapping[int, Sequence[int]],
    graph_store: GraphStore,
    *,
    tracer: Tracer | None = None,
    job_id: UUID | str | None = None,
) -> tuple[set[tuple[int, int]], set[tuple[int, int]]]:
    """Return index pairs already joined and index pairs kept apart.

    The read runs even without a recording span. Read failures are recorded
    in the trace without changing comparisons or ingestion failure reports.

    Returns:
        The already decided pairs and the blocked pairs, each with the lower
        index first.
    """
    decided: set[tuple[int, int]] = set()
    blocked: set[tuple[int, int]] = set()
    indices_by_entity_pair: dict[tuple[str, str], set[tuple[int, int]]] = defaultdict(
        set
    )
    for index, peers in candidates_by_index.items():
        left_id = ids_by_index.get(index)
        if left_id is None:
            continue
        for peer in peers:
            right_id = ids_by_index.get(peer)
            if right_id is None or peer == index:
                continue
            pair = (min(index, peer), max(index, peer))
            left, right = sorted((str(left_id), str(right_id)))
            if left == right:
                decided.add(pair)
            else:
                indices_by_entity_pair[(left, right)].add(pair)
    if not indices_by_entity_pair:
        return decided, blocked
    pairs = [list(pair) for pair in sorted(indices_by_entity_pair)]
    with get_tracer(tracer).start_as_current_span("agrag.resolution.decided_pairs"):
        try:
            rows = await graph_store.execute_read(
                fetch_decided_pairs_query(),
                {"pairs": pairs, "job_id": str(job_id) if job_id else None},
            )
        except Exception as exc:  # noqa: BLE001
            record_swallowed_exception(exc)
            return decided, blocked
    for row in rows:
        entity_pair = tuple(
            sorted((str(row.get("entity_a_id")), str(row.get("entity_b_id"))))
        )
        indices = indices_by_entity_pair.get(entity_pair, ())
        if row.get("kind") == "block":
            blocked.update(indices)
        else:
            decided.update(indices)
    return decided, blocked


@dataclass
class BatchResolution:
    """The outcome of resolving one batch of mentions.

    Attributes:
        exact_matches: Mention index to the persisted entity it matches by
            merge key.
        groups: Mentions that share one raw entity identity.
        result: The semantic resolver pass over the mentions and their
            persisted candidates. ``None`` when the batch has no mentions.
        persisted_ids: Index of each synthetic candidate mention to the id of
            the persisted entity it stands for.
        candidate_entities: Persisted candidates by id.
        failures: Candidate-read failures.
        unresolved_indices: Mentions whose candidate read failed. They do
            not start or join a comparison.
    """

    exact_matches: dict[int, Entity]
    groups: list[ResolutionGroup]
    result: ResolutionResult | None
    persisted_ids: dict[int, UUID] = field(default_factory=dict)
    candidate_entities: dict[UUID, Entity] = field(default_factory=dict)
    failures: list[StageFailure] = field(default_factory=list)
    unresolved_indices: set[int] = field(default_factory=set)


def _synthetic_entity_mention(entity: Entity) -> tuple[ExtractedEntity, Chunk]:
    """Build a mention and distinct name context for a persisted raw entity."""
    chunk_id = uuid4()
    chunk = Chunk(
        id=chunk_id,
        document_node_id=chunk_id,
        content_hash=hashlib.sha256(entity.name.encode("utf-8")).hexdigest(),
        index=0,
        text=entity.name,
        provenance=TextProvenance(char_start=0, char_end=len(entity.name)),
    )
    return (
        ExtractedEntity(
            chunk_id=chunk_id,
            label=entity.label,
            text=entity.name,
            char_start=0,
            char_end=len(entity.name),
        ),
        chunk,
    )


def _synthesize_mentions(
    entities: list[Entity],
) -> tuple[list[ExtractedEntity], dict[UUID, Chunk]]:
    """Build resolver mentions and per-entity dummy chunks for persisted entities.

    Persisted entities have no real chunk text to compare against, so each
    gets a synthetic mention and a dummy chunk carrying its own name as
    LLMVerify context. Each entity's dummy chunk id is its own, independent
    of its real source_chunk_ids: two entities commonly share a first source
    chunk (they were extracted from the same passage), and keying the dummy
    chunk by that shared id would let the first entity processed silently
    stand in as every later entity's own context.

    Args:
        entities: The persisted entities to synthesize mentions for.

    Returns:
        One ExtractedEntity mention per entity and the dummy Chunk each
        mention's chunk_id resolves to, both index-aligned with entities.
    """
    synthetic_mentions: list[ExtractedEntity] = []
    dummy_chunks_by_id: dict[UUID, Chunk] = {}
    for entity in entities:
        mention, chunk = _synthetic_entity_mention(entity)
        synthetic_mentions.append(mention)
        dummy_chunks_by_id[mention.chunk_id] = chunk
    return synthetic_mentions, dummy_chunks_by_id


async def find_exact_matches(
    mentions: list[ExtractedEntity],
    *,
    graph_store: GraphStore,
    job_id: UUID | str | None = None,
) -> dict[int, Entity]:
    """Return each mention index's matching persisted Entity, if it has one.

    One batched read per distinct label present in mentions. A row is
    mapped back to its mention(s) by the merge_key the row's alias was
    matched on -- returned alongside the node by fetch_by_merge_keys_query
    -- rather than by re-deriving a key from the resolved entity's current
    name: an accepted alias can name an entity by something other than its
    current canonical name (see upsert_merge_alias_query), so re-deriving
    would silently fail to map those mentions back. Rows without a returned
    merge_key (plain mocks) fall back to the resolved entity's own
    merge_key.

    Args:
        mentions: The entity mentions to look up.
        graph_store: Where the lookup runs.
        job_id: The in-flight Cutover Job's id, so the alias/node guards
            admit this job's own pending writes while excluding every
            other in-flight job's. None reads committed-only.

    Returns:
        A map from mention index to its matching Entity.
    """
    if not mentions:
        return {}
    merge_keys_by_label: dict[str, list[str]] = defaultdict(list)
    indices_by_merge_key: dict[str, list[int]] = defaultdict(list)
    for mention_index, mention in enumerate(mentions):
        merge_key = f"{mention.label}:{normalize_text(mention.text)}"
        merge_keys_by_label[mention.label].append(merge_key)
        indices_by_merge_key[merge_key].append(mention_index)

    entity_by_mention_index: dict[int, Entity] = {}
    for _label, merge_keys in merge_keys_by_label.items():
        unique_merge_keys = list(dict.fromkeys(merge_keys))
        if not unique_merge_keys:
            continue
        rows = await graph_store.execute_read(
            fetch_by_merge_keys_query(),
            {
                "merge_keys": unique_merge_keys,
                "job_id": str(job_id) if job_id is not None else None,
            },
        )
        for row in rows:
            entity = parse_entity_node(row.get("n"))
            if entity is None:
                continue
            queried_merge_key = row.get("merge_key")
            merge_key = (
                queried_merge_key
                if isinstance(queried_merge_key, str)
                else entity.merge_key
            )
            for mention_index in indices_by_merge_key.get(merge_key, []):
                if mentions[mention_index].label == entity.label:
                    entity_by_mention_index[mention_index] = entity
    return entity_by_mention_index


async def resolve_batch(  # noqa: PLR0915
    mentions: list[ExtractedEntity],
    relations: Sequence[ExtractedRelation],
    chunks_by_id: dict[UUID, Chunk],
    *,
    graph_store: GraphStore,
    embedder: Embedder,
    entity_labels: Sequence[str],
    tracer: Tracer | None,
    max_llm_pairs: int,
    error_policy: ErrorPolicy,
    schema: GraphSchema | None = None,
    vector_store: VectorStore | None = None,
    job_id: UUID | str | None = None,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    on_progress: Callable[[int, int, float], None] | None = None,
    llm_enabled: bool = True,
) -> BatchResolution:
    """Resolve one extraction batch against itself and the persisted graph.

    The resolver sees the real mentions plus one synthetic mention per
    persisted ANN candidate, so a new mention can join a persisted cluster
    through one pass. Synthetic mentions never initiate a comparison.

    Args:
        mentions: The batch's extracted mentions.
        relations: The relations addressing ``mentions``, used as neighbor
            context.
        chunks_by_id: The batch's chunks, for LLM verification context.
        graph_store: Where exact-match, candidate, and neighbor reads run.
        embedder: Embeds mention text for candidate search and fuzzy review.
        vector_store: External dense candidate index. None uses graph indexes.
        entity_labels: The labels the schema defines.
        schema: Declared entity types. Each LLM request describes the types
            present in its pairs, with their descriptions.
        tracer: Opens the phase spans and traces the resolver.
        max_llm_pairs: The most ambiguous pairs per label sent to the LLM.
        llm_concurrency: Maximum simultaneous verification requests.
        on_progress: Receives completed batches, total batches and elapsed seconds.
        error_policy: RAISE propagates candidate-read failures.
            Other policies record candidate-read failures and leave those
            mentions unresolved. Telemetry reads never change the result.
        job_id: The in-flight Cutover Job's id for the exact-match read.
        llm_enabled: Whether ambiguous pairs may be sent to a server-side LLM.
            False leaves them undecided without reading LLM settings.

    Returns:
        The exact matches, exact groups, resolver result, persisted
        candidates, and candidate-read failures.

    Raises:
        Exception: A candidate read failed and ``error_policy`` is RAISE.
    """
    resolved_tracer = get_tracer(tracer)
    with resolved_tracer.start_as_current_span(
        "agrag.resolution.global_exact_match",
        attributes={"agrag.mention_count": len(mentions)},
    ) as span:
        exact_matches = await find_exact_matches(
            mentions, graph_store=graph_store, job_id=job_id
        )
        span.set_attribute("agrag.exact_match_hits", len(exact_matches))

    chunks_by_id = dict(chunks_by_id)
    # One candidate source for both paths: candidates_for is pure
    # same-label in-batch blocking and never touches a store.
    candidate_source = GraphCandidateSource(
        graph_store=graph_store,
        embedder=embedder,
        entity_labels=entity_labels,
        vector_store=vector_store,
    )
    combined_mentions: list[ExtractedEntity] = list(mentions)
    persisted_candidates: dict[int, list[int]] = {}
    persisted_ids: dict[int, UUID] = {}
    candidate_entities: dict[UUID, Entity] = {}
    similarity_by_pair: dict[tuple[int, int], float] = {}
    read_failures: list[StageFailure] = []
    unresolved_indices: set[int] = set()
    with resolved_tracer.start_as_current_span(
        "agrag.resolution.candidate_generation",
        attributes={"agrag.mention_count": len(mentions)},
    ) as span:
        for mention_index, mention in enumerate(mentions):
            candidates, candidate_failure = await read_candidates(
                candidate_source, mention, error_policy=error_policy
            )
            if candidate_failure is not None:
                read_failures.append(candidate_failure)
                unresolved_indices.add(mention_index)
                continue
            seen_candidate_ids: set[UUID] = set()
            exact_match = exact_matches.get(mention_index)
            for candidate, candidate_similarity in candidates:
                if candidate.id in seen_candidate_ids:
                    continue
                seen_candidate_ids.add(candidate.id)
                if exact_match is not None and candidate.id == exact_match.id:
                    continue
                candidate_index = len(combined_mentions)
                candidate_mention, candidate_chunk = _synthetic_entity_mention(
                    candidate
                )
                combined_mentions.append(candidate_mention)
                chunks_by_id[candidate_mention.chunk_id] = candidate_chunk
                persisted_candidates.setdefault(mention_index, []).append(
                    candidate_index
                )
                persisted_ids[candidate_index] = candidate.id
                candidate_entities[candidate.id] = candidate
                pair = (
                    min(mention_index, candidate_index),
                    max(mention_index, candidate_index),
                )
                similarity_by_pair[pair] = candidate_similarity
        # Same-label real pairs plus the persisted map. Synthetics never
        # initiate: no entry is keyed by a synthetic index.
        candidates_by_index: dict[int, list[int]] = {}
        for index, _mention in enumerate(mentions):
            if index in unresolved_indices:
                continue
            real_peers = [
                peer
                for peer in await candidate_source.candidates_for(index, mentions)
                if peer not in unresolved_indices
            ]
            if real_peers:
                candidates_by_index[index] = real_peers
        for index, synthetic in persisted_candidates.items():
            candidates_by_index.setdefault(index, []).extend(synthetic)
        span.set_attribute(
            "agrag.persisted_candidate_count",
            sum(len(v) for v in persisted_candidates.values()),
        )
        span.set_attribute(
            "agrag.in_batch_candidate_count",
            sum(len(v) for v in candidates_by_index.values()),
        )
    # Neighbor context for LLM review: the batch's own mentions from their
    # extracted relations, each persisted candidate from its stored edges.
    neighbors_by_index = build_relation_neighbors(mentions, relations)
    if persisted_ids:
        persisted_neighbors = await fetch_persisted_neighbors(
            list(persisted_ids.values()),
            graph_store=graph_store,
            exclude_relation_types=BUILTIN_RELATION_TYPES,
        )
        for candidate_index, entity_id in persisted_ids.items():
            neighbors_by_index[candidate_index] = persisted_neighbors.get(entity_id, [])
    resolver = _build_resolver(
        chunks_by_id,
        candidates_by_index,
        embedder=embedder,
        tracer=tracer,
        schema=schema,
        max_llm_pairs=max_llm_pairs,
        llm_concurrency=llm_concurrency,
        on_progress=on_progress,
        llm_enabled=llm_enabled,
    )
    chunk_ids_by_index = {
        index: {mention.chunk_id} for index, mention in enumerate(mentions)
    }
    chunk_ids_by_index.update(
        {
            index: set(candidate_entities[entity_id].source_chunk_ids)
            for index, entity_id in persisted_ids.items()
        }
    )
    decided, blocked = await _already_decided_pairs(
        {
            **{index: entity.id for index, entity in exact_matches.items()},
            **persisted_ids,
        },
        candidates_by_index,
        graph_store,
        tracer=tracer,
        job_id=job_id,
    )
    result = (
        await resolver.resolve(
            combined_mentions,
            neighbors_by_index=neighbors_by_index,
            similarity_by_pair=similarity_by_pair,
            chunk_ids_by_index=chunk_ids_by_index,
            already_decided_pairs=decided,
            blocked_pairs=blocked,
        )
        if mentions
        else None
    )
    return BatchResolution(
        exact_matches=exact_matches,
        groups=exact_resolution_groups(mentions, exact_matches),
        result=result,
        persisted_ids=persisted_ids,
        candidate_entities=candidate_entities,
        failures=read_failures,
        unresolved_indices=unresolved_indices,
    )


async def resolve_persisted(
    entities: list[Entity],
    *,
    graph_store: GraphStore,
    embedder: Embedder,
    entity_labels: Sequence[str],
    tracer: Tracer | None,
    max_llm_pairs: int,
    error_policy: ErrorPolicy,
    schema: GraphSchema | None = None,
    vector_store: VectorStore | None = None,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    llm_enabled: bool = True,
) -> tuple[ResolutionResult, list[StageFailure]]:
    """Resolve persisted entities against each other.

    ANN search bounds the pairs the resolver compares.

    Args:
        entities: The persisted entities to compare, all of one label.
        graph_store: Where the candidate and neighbor reads run.
        embedder: Embeds entity names for candidate search and fuzzy review.
        vector_store: External dense candidate index. None uses graph indexes.
        entity_labels: The labels the schema defines.
        schema: Declared entity types. Each LLM request describes the types
            present in its pairs, with their descriptions.
        tracer: Traces the resolver.
        max_llm_pairs: The most ambiguous pairs per label sent to the LLM.
        llm_concurrency: Maximum simultaneous verification requests.
        llm_enabled: Whether ambiguous pairs may be sent to a server-side LLM.
        error_policy: RAISE propagates candidate-read failures.
            Other policies record candidate-read failures and leave those
            entities out of this pass. Telemetry reads never change the result.

    Returns:
        The resolver result, indexed like ``entities``, candidate-read
        failures.

    Raises:
        Exception: A candidate read failed and ``error_policy`` is RAISE.
    """
    mentions, chunks_by_id = _synthesize_mentions(entities)
    candidate_source = GraphCandidateSource(
        graph_store=graph_store,
        embedder=embedder,
        entity_labels=entity_labels,
        vector_store=vector_store,
    )
    persisted_neighbors = await fetch_persisted_neighbors(
        [entity.id for entity in entities],
        graph_store=graph_store,
        exclude_relation_types=BUILTIN_RELATION_TYPES,
    )
    neighbors_by_index = {
        index: persisted_neighbors.get(entity.id, [])
        for index, entity in enumerate(entities)
    }
    (
        candidate_indices,
        similarity_by_pair,
        failures,
    ) = await persisted_candidate_indices(
        mentions, entities, source=candidate_source, error_policy=error_policy
    )
    resolver = _build_resolver(
        chunks_by_id,
        candidate_indices,
        embedder=embedder,
        tracer=tracer,
        schema=schema,
        max_llm_pairs=max_llm_pairs,
        llm_concurrency=llm_concurrency,
        llm_enabled=llm_enabled,
    )
    already_decided, blocked = await _already_decided_pairs(
        {index: entity.id for index, entity in enumerate(entities)},
        candidate_indices,
        graph_store,
        tracer=tracer,
    )
    result = await resolver.resolve(
        mentions,
        neighbors_by_index=neighbors_by_index,
        similarity_by_pair=similarity_by_pair,
        chunk_ids_by_index={
            index: set(entity.source_chunk_ids) for index, entity in enumerate(entities)
        },
        already_decided_pairs=already_decided,
        blocked_pairs=blocked,
    )
    return result, failures


async def resolve_created(
    created: list[Entity],
    *,
    graph_store: GraphStore,
    embedder: Embedder,
    entity_labels: Sequence[str],
    tracer: Tracer | None,
    max_llm_pairs: int,
    error_policy: ErrorPolicy,
    schema: GraphSchema | None = None,
    vector_store: VectorStore | None = None,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    llm_enabled: bool = True,
) -> tuple[list[Entity], ResolutionResult, list[StageFailure]]:
    """Resolve newly committed entities against everything committed.

    Each created entity looks up its committed candidates, so a near-duplicate
    that another job committed first becomes a pair. Only the created entities
    start a comparison; the candidates they find are compared with them and
    never with each other. When the search finds no candidate for any entity
    and the label holds few committed entities, all of them are candidates.

    Args:
        created: The committed entities to resolve.
        graph_store: Where the candidate and neighbor reads run.
        embedder: Embeds entity names for candidate search and fuzzy review.
        vector_store: External dense candidate index. None uses graph indexes.
        entity_labels: The labels the schema defines.
        schema: Declared entity types. Each LLM request describes the types
            present in its pairs, with their descriptions.
        tracer: Traces the resolver.
        max_llm_pairs: The most ambiguous pairs per label sent to the LLM.
        llm_concurrency: Maximum simultaneous verification requests.
        llm_enabled: Whether ambiguous pairs may be sent to a server-side LLM.
        error_policy: RAISE propagates candidate-read failures.
            Other policies record candidate-read failures and leave those
            entities out of this pass. Telemetry reads never change the result.

    Returns:
        The created entities followed by the candidates they found, the
        resolver result indexed like that list, and candidate-read failures.

    Raises:
        Exception: A candidate read failed and ``error_policy`` is RAISE.
    """
    pool = list(created)
    index_by_id = {entity.id: index for index, entity in enumerate(pool)}
    mentions, chunks_by_id = _synthesize_mentions(pool)
    candidate_source = GraphCandidateSource(
        graph_store=graph_store,
        embedder=embedder,
        entity_labels=entity_labels,
        vector_store=vector_store,
    )
    candidates_by_index: dict[int, set[int]] = {}
    similarity_by_pair: dict[tuple[int, int], float] = {}
    failures: list[StageFailure] = []
    failed_indices: set[int] = set()

    def add_candidate(index: int, candidate: Entity, score: float | None) -> None:
        candidate_index = index_by_id.get(candidate.id)
        if candidate_index is None:
            candidate_index = len(pool)
            index_by_id[candidate.id] = candidate_index
            pool.append(candidate)
            candidate_mention, candidate_chunk = _synthetic_entity_mention(candidate)
            mentions.append(candidate_mention)
            chunks_by_id[candidate_mention.chunk_id] = candidate_chunk
        candidates_by_index.setdefault(index, set()).add(candidate_index)
        if score is not None:
            pair = (min(index, candidate_index), max(index, candidate_index))
            similarity_by_pair[pair] = score

    created_count = len(created)
    for index, mention in enumerate(list(mentions)):
        candidates, failure = await read_candidates(
            candidate_source, mention, error_policy=error_policy
        )
        if failure is not None:
            failures.append(failure)
            failed_indices.add(index)
            continue
        for candidate, score in candidates:
            if candidate.id != pool[index].id and candidate.label == mention.label:
                add_candidate(index, candidate, score)
    if not candidates_by_index:
        # With no indexed candidates at all, a small graph is compared whole,
        # as consolidation does, so an unindexed duplicate is still found.
        for label in {entity.label for entity in created}:
            rows = await graph_store.execute_read(
                fetch_all_by_label_query(label),
                {"skip": 0, "limit": FALLBACK_ENTITY_LIMIT + 1},
            )
            if len(rows) > FALLBACK_ENTITY_LIMIT:
                continue
            for row in rows:
                committed = parse_entity_node(row.get("n"))
                if committed is None:
                    continue
                for index in range(created_count):
                    if (
                        index not in failed_indices
                        and created[index].label == label
                        and created[index].id != committed.id
                    ):
                        add_candidate(index, committed, None)
    peers_by_index = {
        index: sorted(kept)
        for index, candidate_indices in candidates_by_index.items()
        if (kept := candidate_indices - failed_indices)
    }
    similarity_by_pair = {
        pair: score
        for pair, score in similarity_by_pair.items()
        if failed_indices.isdisjoint(pair)
    }
    persisted_neighbors = await fetch_persisted_neighbors(
        [entity.id for entity in pool],
        graph_store=graph_store,
        exclude_relation_types=BUILTIN_RELATION_TYPES,
    )
    resolver = _build_resolver(
        chunks_by_id,
        peers_by_index,
        embedder=embedder,
        tracer=tracer,
        schema=schema,
        max_llm_pairs=max_llm_pairs,
        llm_concurrency=llm_concurrency,
        llm_enabled=llm_enabled,
    )
    already_decided, blocked = await _already_decided_pairs(
        {index: entity.id for index, entity in enumerate(pool)},
        peers_by_index,
        graph_store,
        tracer=tracer,
    )
    result = await resolver.resolve(
        mentions,
        neighbors_by_index={
            index: persisted_neighbors.get(entity.id, [])
            for index, entity in enumerate(pool)
        },
        similarity_by_pair=similarity_by_pair,
        chunk_ids_by_index={
            index: set(entity.source_chunk_ids) for index, entity in enumerate(pool)
        },
        already_decided_pairs=already_decided,
        blocked_pairs=blocked,
    )
    return pool, result, failures


async def resolve_among(
    entities: list[Entity],
    *,
    embedder: Embedder,
    tracer: Tracer | None,
    max_llm_pairs: int,
    schema: GraphSchema | None = None,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    graph_store: GraphStore | None = None,
    llm_enabled: bool = True,
) -> ResolutionResult:
    """Resolve a fixed set of persisted entities by comparing same-label pairs.

    Args:
        entities: The persisted entities to compare. Nothing outside this
            set is read or compared.
        embedder: Embeds entity names for fuzzy review.
        tracer: Traces the resolver.
        max_llm_pairs: The most ambiguous pairs per label sent to the LLM.
        schema: Declared entity types. Each LLM request describes the types
            present in its pairs, with their descriptions.
        llm_concurrency: Maximum simultaneous verification requests.
        llm_enabled: Whether ambiguous pairs may be sent to a server-side LLM.
        graph_store: When set, blocks already stored for a pair keep it out
            of the comparison.

    Returns:
        The resolver result, indexed like ``entities``.
    """
    mentions, chunks_by_id = _synthesize_mentions(entities)
    candidates_by_index = {
        index: [
            other
            for other, peer in enumerate(mentions)
            if other != index and peer.label == mention.label
        ]
        for index, mention in enumerate(mentions)
    }
    resolver = _build_resolver(
        chunks_by_id,
        {index: peers for index, peers in candidates_by_index.items() if peers},
        embedder=embedder,
        tracer=tracer,
        schema=schema,
        max_llm_pairs=max_llm_pairs,
        llm_concurrency=llm_concurrency,
        llm_enabled=llm_enabled,
    )
    blocked: set[tuple[int, int]] = set()
    if graph_store is not None:
        _, blocked = await _already_decided_pairs(
            {index: entity.id for index, entity in enumerate(entities)},
            candidates_by_index,
            graph_store,
            tracer=tracer,
        )
    return await resolver.resolve(
        mentions,
        chunk_ids_by_index={
            index: set(entity.source_chunk_ids) for index, entity in enumerate(entities)
        },
        blocked_pairs=blocked,
    )


def _build_resolver(
    chunks_by_id: dict[UUID, Chunk],
    candidates_by_index: dict[int, list[int]],
    *,
    embedder: Embedder,
    tracer: Tracer | None,
    max_llm_pairs: int,
    schema: GraphSchema | None = None,
    llm_concurrency: int = DEFAULT_LLM_CONCURRENCY,
    on_progress: Callable[[int, int, float], None] | None = None,
    llm_enabled: bool = True,
) -> Resolver:
    """Build the zone-routed resolver: ExactMatch, FuzzyMatch, then LLMVerify."""
    comparators: list[Comparator] = [
        ExactMatch(),
        FuzzyMatch(),
        LLMVerify(
            chunks_by_id=chunks_by_id,
            tracer=tracer,
            schema=schema,
            enabled=llm_enabled,
        ),
    ]
    return Resolver(
        comparators=comparators,
        candidate_source=PersistedCandidateSource(candidates_by_index),
        embedder=embedder,
        tracer=tracer,
        max_llm_pairs=max_llm_pairs,
        llm_concurrency=llm_concurrency,
        on_progress=on_progress,
    )
