"""Find entities by name or meaning, and explore typed relations around one entity.

An entity is returned only with the passages that mention it, and only when at
least one of those passages is in the caller's scope. Each passage is an evidence
id. An entity whose passages are all superseded is returned as unsupported, with
no passages. Exploration follows entity-to-entity relations with bounded depth,
size and edge count. A relation with a visible passage is an assertion, and a
connection with no passage is a path.
"""

import asyncio
import json
import logging
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.derived_facts import RelationPremise
from agrag.common.data_models.entity import leaf_label_of_merge_key
from agrag.common.data_models.entity_group import EntityGroup, GroupMember
from agrag.common.data_models.entity_search import (
    EdgeKind,
    EntityHit,
    EntityKind,
    EntityResult,
    ExplorationBound,
    ExplorationEdge,
    ExplorationNode,
    ExplorationResult,
    ExplorationStatus,
    SupportingPassage,
)
from agrag.common.data_models.evidence import (
    EvidenceSearchLeg,
    EvidenceSearchMode,
    EvidenceSearchStatus,
    IndexState,
    LegFailure,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.index_record import IndexInfo
from agrag.common.data_models.relation import quotes_by_chunk
from agrag.common.data_models.resolved_entity import RESOLVED_AS
from agrag.common.data_models.vector_record import VectorKind
from agrag.cypher.evidence import (
    derived_premise_evidence_query,
    entity_candidates_from_rows_query,
    entity_candidates_query,
    entity_mentions_query,
    entity_scope_passage_counts_query,
    explore_edges_query,
)
from agrag.cypher.schema import vector_index_name
from agrag.embedding.base import Embedder, EmbeddingUnavailableError
from agrag.evidence._shared import (
    EMBEDDING_MISMATCH_MESSAGE,
    IndexSpec,
    ResolvedScope,
    StoredChunk,
    chunk_location,
    chunk_reference,
    embedding_matches,
    indexes_ready,
    lucene_terms,
    resolve_document_scope,
    run_with_timeout,
    stored_chunk,
    stores_ready,
)
from agrag.evidence.contract import (
    DEFAULT_MAX_EDGES,
    DEFAULT_MAX_NODES,
    DEFAULT_SEARCH_LIMIT,
    DEFAULT_SUPPORT_LIMIT,
    MAX_DEPTH,
    MAX_EXPLORE_BOUND,
    MAX_OTHER_NAMES,
)
from agrag.evidence.ids import encode_evidence_id
from agrag.evidence.search import reciprocal_rank_fusion
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entity_groups import read_entity_groups
from agrag.retrieval.settings import RetrievalSettings
from agrag.schema.errors import StoredSchemaMissingError, UnknownSchemaNameError
from agrag.schema.stored import require_stored_schema
from agrag.vectordb.base import VectorStore


_LOGGER = logging.getLogger(__name__)
_LEG_FAILED_MESSAGE = "search leg failed"
_STORE_ERROR_MESSAGE = "entity store error"
_NAME_PROPERTY = "name"
_EMBEDDING_PROPERTY = "embedding"
_FULLTEXT_TYPE = "FULLTEXT"
_VECTOR_TYPE = "VECTOR"
_MAX_CANDIDATES = 1000
_INTERNAL_PROPERTIES = frozenset(
    {
        "id",
        "name",
        "merge_key",
        "name_key",
        "merge_count",
        "occurrence",
        "extracted_aliases",
        "alias_keys",
        "extraction_id",
        "match_searched",
        "merge_write_id",
        "source_chunk_ids",
        "created_at",
        "embedding",
    }
)
_EXPLORE_ROW_LIMIT = 1000
_DERIVED_EDGE_LIMIT = 20
_EDGE_SUPPORT_LIMIT = 3
_EVERY_PASSAGE = 2**31 - 1
_PREMISES = TypeAdapter(list[RelationPremise])


@dataclass(frozen=True)
class _VisibleEntity:
    """An entity with the passages in scope that mention it.

    Attributes:
        name: The entity name.
        label: The entity's effective declared type.
        properties: The schema properties of the entity.
        supports: Visible passages that mention the entity, in the order returned.
    """

    name: str
    label: str
    properties: dict[str, object]
    supports: list[SupportingPassage] = field(default_factory=list)

    @property
    def kind(self) -> EntityKind:
        """Return SUPPORTED when a visible passage mentions the entity."""
        return EntityKind.SUPPORTED if self.supports else EntityKind.UNSUPPORTED


@dataclass(frozen=True)
class VisibleGroup:
    """A matched group, with the members that have a passage in scope.

    Attributes:
        entity_id: The id of the member that shows the group.
        name: The name the group is shown by.
        other_names: The other names of the group, up to the reply cap.
        label: The effective type of the shown member.
        properties: The schema properties of the group, merged over its members
            with a visible passage in scope.
        member_ids: The members with a passage in scope, the shown one first.
        supports: Visible passages of the members, up to the support limit.
    """

    entity_id: str
    name: str
    other_names: list[str]
    label: str
    properties: dict[str, object]
    member_ids: list[str]
    supports: list[SupportingPassage] = field(default_factory=list)

    @property
    def kind(self) -> EntityKind:
        """Return SUPPORTED when a visible passage mentions the group."""
        return EntityKind.SUPPORTED if self.supports else EntityKind.UNSUPPORTED


@dataclass(frozen=True)
class _Candidate:
    """One entity candidate from a search leg."""

    entity_id: str
    score: float


@dataclass(frozen=True)
class _Ranked:
    """The candidates of one leg and whether search hit its result limit."""

    candidates: list[_Candidate]
    hit_search_limit: bool


def _search_labels(schema: GraphSchema, labels: Sequence[str] | None) -> list[str]:
    """Return the declared labels to search, or raise for an unknown one.

    Args:
        schema: The schema stored in the graph.
        labels: Caller-supplied labels, or None for every declared label.

    Returns:
        The labels in sorted order, without repeats.

    Raises:
        UnknownSchemaNameError: A supplied label is not declared.
    """
    valid = [entity.label for entity in schema.entities]
    if labels is None:
        return sorted(valid)
    for label in labels:
        if label not in valid:
            raise UnknownSchemaNameError("entity label", label, valid)
    return sorted(set(labels))


def _relation_types(schema: GraphSchema, requested: Sequence[str] | None) -> list[str]:
    """Return the declared relation types to follow, or raise for an unknown one.

    Args:
        schema: The schema stored in the graph.
        requested: Caller-supplied types, or None or empty for every declared type.

    Returns:
        The types in sorted order, without repeats.

    Raises:
        UnknownSchemaNameError: A supplied type is not declared.
    """
    valid = [relation.label for relation in schema.relations]
    if "SUPERSEDED_BY" not in valid:
        valid.append("SUPERSEDED_BY")
    if not requested:
        return sorted(valid)
    for relation_type in requested:
        if relation_type not in valid:
            raise UnknownSchemaNameError("relation type", relation_type, valid)
    return sorted(set(requested))


async def entity_search(  # noqa: PLR0911, PLR0912
    store: GraphStore,
    embedder: Embedder,
    query: str,
    *,
    scope: frozenset[str],
    labels: Sequence[str] | None = None,
    mode: EvidenceSearchMode = EvidenceSearchMode.HYBRID,
    limit: int = DEFAULT_SEARCH_LIMIT,
    support_limit: int = DEFAULT_SUPPORT_LIMIT,
    vector_store: VectorStore | None = None,
    settings: RetrievalSettings | None = None,
    include_derived: bool = True,
    timeout: float | None = None,
) -> EntityResult:
    """Find up to ``limit`` entities that match a query by name or by meaning.

    The lexical leg matches the words of the query against the ``name`` of each
    entity. The semantic leg embeds the query and searches the ``embedding`` of
    each entity. The hybrid mode runs both and fuses the rankings with reciprocal
    rank fusion, or delegates fusion to an external store. A missing or offline
    index or vector collection gives ``index_not_ready``.

    An entity is returned only when a passage in ``scope`` mentions it. Its
    ``support`` lists up to ``support_limit`` visible passages, as evidence ids.
    An entity with passages in scope and no visible passage is returned with kind
    ``unsupported`` and an empty support list.

    Matched entities are returned as one hit per group, shown by the member with
    the most passages in scope. The hit has the passages and properties of all
    its members and takes the best rank of them. ``limit`` counts hits, so it
    counts groups.

    Args:
        store: The graph store to search.
        embedder: Embeds the query for the semantic leg. The lexical leg does not
            use it.
        query: The query text. Lucene syntax is not applied: each word is searched
            as a plain term.
        scope: Keys of the documents whose passages may be used.
        labels: The entity labels to search. None searches every entity type
            declared in the schema stored in the graph.
        mode: Which legs to run.
        limit: The most entities to return. Must be positive.
        support_limit: The most supporting passages listed for each entity. Must
            be positive.
        include_derived: Whether to include derived relations adjacent to each
            returned entity.
        vector_store: Optional external vector store. Placement is not validated
            by this function.
        settings: Fusion configuration. None uses the defaults.
        timeout: Server-side transaction timeout in seconds for each store read.
            None uses the server's default.

    Returns:
        The entities, best first, with the status and the index state.

    Raises:
        ValueError: ``limit`` or ``support_limit`` is not positive.
        StoredSchemaMissingError: The graph has no stored schema.
        UnknownSchemaNameError: A supplied label is not declared.
    """
    retrieval = settings or RetrievalSettings()
    if limit <= 0:
        raise ValueError(f"limit must be positive, got {limit}")
    if support_limit <= 0:
        raise ValueError(f"support_limit must be positive, got {support_limit}")
    if not scope:
        return EntityResult(status=EvidenceSearchStatus.EMPTY_SCOPE)

    try:
        schema = await require_stored_schema(store, timeout=timeout)
    except StoredSchemaMissingError:
        raise
    except Exception:
        _LOGGER.exception("Entity schema read failed")
        return EntityResult(status=EvidenceSearchStatus.FAILED)
    entity_labels = _search_labels(schema, labels)
    try:
        resolved = await resolve_document_scope(store, scope, timeout=timeout)
    except Exception:
        _LOGGER.exception("Entity document scope read failed")
        return EntityResult(status=EvidenceSearchStatus.FAILED)
    unmatched = list(resolved.unmatched)
    if not resolved.all_documents and not resolved.node_ids:
        return EntityResult(
            status=EvidenceSearchStatus.EMPTY_SCOPE, unmatched_scope=unmatched
        )

    try:
        indexes = await store.list_indexes(timeout=timeout)
    except Exception:
        _LOGGER.exception("Entity label discovery failed")
        return EntityResult(status=EvidenceSearchStatus.FAILED)
    if not entity_labels:
        return EntityResult(
            status=EvidenceSearchStatus.NO_MATCH, unmatched_scope=unmatched
        )

    legs = _search_legs(mode, vector_store)
    legs, guard_failure, index_state, early_result = await _semantic_fallback(
        store,
        embedder,
        entity_labels,
        legs,
        mode=mode,
        indexes=indexes,
        vector_store=vector_store,
        timeout=timeout,
    )
    if early_result is not None:
        return early_result

    candidate_cap = (
        min(_MAX_CANDIDATES, vector_store.max_results)
        if vector_store is not None and EvidenceSearchLeg.SEMANTIC in legs
        else _MAX_CANDIDATES
    )
    outcome = await _leg_outcome(
        store,
        embedder,
        legs,
        query,
        entity_labels,
        schema=schema,
        mode=mode,
        vector_store=vector_store,
        retrieval=retrieval,
        limit=limit,
        candidate_cap=candidate_cap,
        resolved=resolved,
        support_limit=support_limit,
        timeout=timeout,
    )
    if outcome.store_failed:
        return EntityResult(
            status=EvidenceSearchStatus.FAILED,
            index_state=index_state,
            failures=[
                LegFailure(leg=leg, message=_STORE_ERROR_MESSAGE) for leg in legs
            ],
        )

    hits = _combine(
        outcome.rankings,
        outcome.visible,
        mode=mode,
        limit=limit,
        rrf_k=retrieval.rrf_k,
    )
    truncated = any(ranked.hit_search_limit for ranked in outcome.rankings.values())
    derived_truncated = False
    derived_by_entity: dict[str, list[ExplorationEdge]] = {}
    derived_relationships_failed = False
    if include_derived and hits:
        try:
            (
                derived_by_entity,
                was_derived_truncated,
            ) = await _load_derived_relationships(
                store,
                {
                    hit.entity_id: outcome.visible[hit.entity_id].member_ids
                    for hit in hits
                },
                schema=schema,
                resolved=resolved,
                relation_types=_relation_types(schema, None),
                support_limit=support_limit,
                timeout=timeout,
            )
            derived_truncated = was_derived_truncated
        except Exception:
            _LOGGER.exception("Derived entity relations read failed")
            derived_relationships_failed = True
        hits = [
            hit.model_copy(
                update={
                    "derived_relationships": derived_by_entity.get(hit.entity_id, [])
                }
            )
            for hit in hits
        ]
    status = _result_status(outcome.leg_failures, len(legs), guard_failure, bool(hits))
    if derived_relationships_failed and status is EvidenceSearchStatus.OK:
        status = EvidenceSearchStatus.PARTIAL
    return EntityResult(
        status=status,
        hits=hits,
        truncated=(truncated and len(hits) < limit) or derived_truncated,
        index_state=index_state,
        failures=([guard_failure] if guard_failure else []) + outcome.leg_failures,
        unmatched_scope=unmatched,
        derived_relationships_failed=derived_relationships_failed,
    )


@dataclass(frozen=True)
class _LegOutcome:
    """What one entity search collected from its legs.

    Attributes:
        rankings: The groups of each completed leg, keyed by the shown member.
        leg_failures: The legs that failed.
        visible: The groups that have a passage in scope, keyed by the shown
            member.
        store_failed: True when the support read failed, so the search failed
            no matter what the legs returned.
    """

    rankings: dict[EvidenceSearchLeg, _Ranked]
    leg_failures: list[LegFailure]
    visible: dict[str, VisibleGroup]
    store_failed: bool


async def _leg_outcome(
    store: GraphStore,
    embedder: Embedder,
    legs: Sequence[EvidenceSearchLeg],
    query: str,
    labels: Sequence[str],
    *,
    schema: GraphSchema,
    mode: EvidenceSearchMode,
    vector_store: VectorStore | None,
    retrieval: RetrievalSettings,
    limit: int,
    candidate_cap: int,
    resolved: ResolvedScope,
    support_limit: int,
    timeout: float | None,
) -> _LegOutcome:
    """Run the legs together and load the visible support of their candidates.

    With an external store, the candidate count grows once, to the ceiling,
    when the first read filled up without enough visible entities. The support
    read failure marks the outcome instead of raising.
    """
    # Members of one group count as one hit, so read well past the limit.
    candidate_count = min(limit * 10, candidate_cap)
    while True:
        results = await asyncio.gather(
            *(
                _leg_candidates(
                    store,
                    embedder,
                    leg=leg,
                    query=query,
                    labels=labels,
                    count=candidate_count,
                    vector_store=vector_store,
                    hybrid=mode is EvidenceSearchMode.HYBRID,
                    alpha=retrieval.hybrid_alpha,
                    timeout=timeout,
                )
                for leg in legs
            ),
            return_exceptions=True,
        )
        rankings: dict[EvidenceSearchLeg, _Ranked] = {}
        leg_failures: list[LegFailure] = []
        for leg, result in zip(legs, results, strict=True):
            if isinstance(result, (asyncio.CancelledError, EmbeddingUnavailableError)):
                raise result
            if isinstance(result, BaseException):
                _LOGGER.error("Entity search leg %s failed: %r", leg.value, result)
                leg_failures.append(LegFailure(leg=leg, message=_LEG_FAILED_MESSAGE))
                continue
            rankings[leg] = result

        candidate_ids = {
            candidate.entity_id
            for ranked in rankings.values()
            for candidate in ranked.candidates
        }
        try:
            groups = await visible_groups(
                store,
                sorted(candidate_ids),
                resolved,
                support_limit,
                schema=schema,
                # A node can keep a label from a parent link that the schema no
                # longer has, so the match is rechecked against the hierarchy.
                allowed=frozenset(
                    entity.label
                    for entity in schema.entities
                    if {entity.label, *schema.ancestors(entity.label)} & set(labels)
                ),
                timeout=timeout,
            )
        except Exception:
            _LOGGER.exception("Entity support query failed")
            return _LegOutcome(
                rankings=rankings,
                leg_failures=leg_failures,
                visible={},
                store_failed=True,
            )

        grouped = {
            leg: _ranked(
                [
                    _Candidate(groups[candidate.entity_id].entity_id, candidate.score)
                    for candidate in ranked.candidates
                    if candidate.entity_id in groups
                    and candidate.entity_id in groups[candidate.entity_id].member_ids
                ],
                hit_search_limit=ranked.hit_search_limit,
            )
            for leg, ranked in rankings.items()
        }
        visible = {group.entity_id: group for group in groups.values()}
        external_ranking = grouped.get(EvidenceSearchLeg.SEMANTIC)
        visible_count = (
            len(external_ranking.candidates) if external_ranking is not None else 0
        )
        if (
            vector_store is None
            or external_ranking is None
            or not external_ranking.hit_search_limit
            or visible_count >= limit
            or candidate_count >= candidate_cap
        ):
            return _LegOutcome(
                rankings=grouped,
                leg_failures=leg_failures,
                visible=visible,
                store_failed=False,
            )
        candidate_count = candidate_cap


async def _semantic_guard_failure(
    embedder: Embedder,
    *,
    legs: Sequence[EvidenceSearchLeg],
    indexes: Sequence[IndexInfo],
    index_name: str,
    vector_store: VectorStore | None,
    timeout: float | None,
) -> LegFailure | None:
    """Return the semantic failure recorded by the dimension guard, or None.

    A dimension mismatch and an unreadable embedder both withdraw the semantic
    leg; only the mismatch carries the mismatch message.
    """
    if EvidenceSearchLeg.SEMANTIC not in legs:
        return None
    try:
        matched = await embedding_matches(
            embedder,
            indexes=indexes,
            index_name=index_name,
            vector_store=vector_store,
            kind=VectorKind.ENTITY,
            timeout=timeout,
        )
    except EmbeddingUnavailableError:
        raise
    except Exception:
        _LOGGER.exception("The query embedder could not report its dimensions")
        return LegFailure(leg=EvidenceSearchLeg.SEMANTIC, message=_LEG_FAILED_MESSAGE)
    if not matched:
        return LegFailure(
            leg=EvidenceSearchLeg.SEMANTIC, message=EMBEDDING_MISMATCH_MESSAGE
        )
    return None


async def _semantic_fallback(
    store: GraphStore,
    embedder: Embedder,
    labels: Sequence[str],
    legs: list[EvidenceSearchLeg],
    *,
    mode: EvidenceSearchMode,
    indexes: Sequence[IndexInfo],
    vector_store: VectorStore | None,
    timeout: float | None,
) -> tuple[list[EvidenceSearchLeg], LegFailure | None, IndexState, EntityResult | None]:
    """Apply the dimension guard, then check index readiness.

    On a guard failure the hybrid search falls back to the graph lexical leg,
    and semantic search fails. The returned legs are the ones to run.

    Returns:
        The legs to run, the guard failure if any, the index state, and the
        error result that answers instead of a search, or None.
    """
    guard_failure = await _semantic_guard_failure(
        embedder,
        legs=legs,
        indexes=indexes,
        index_name=vector_index_name(labels[0], _EMBEDDING_PROPERTY),
        vector_store=vector_store,
        timeout=timeout,
    )
    if guard_failure is not None:
        if mode is not EvidenceSearchMode.HYBRID:
            return (
                legs,
                guard_failure,
                IndexState.READY,
                EntityResult(
                    status=EvidenceSearchStatus.FAILED, failures=[guard_failure]
                ),
            )
        legs = [EvidenceSearchLeg.LEXICAL]
    index_state, early_result = await _readiness(
        store,
        labels,
        legs,
        vector_store=vector_store,
        indexes=indexes,
        timeout=timeout,
    )
    return legs, guard_failure, index_state, early_result


async def _readiness(
    store: GraphStore,
    labels: Sequence[str],
    legs: Sequence[EvidenceSearchLeg],
    *,
    vector_store: VectorStore | None,
    indexes: Sequence[IndexInfo],
    timeout: float | None,
) -> tuple[IndexState, EntityResult | None]:
    """Return the index state, or the error result of an unreadable store.

    The result is None when the needed indexes and collections were checked.
    """
    try:
        index_state = await indexes_ready(
            store,
            _index_specs(labels, legs, vector_store=vector_store),
            timeout=timeout,
            indexes=indexes,
        )
        store_state = await stores_ready(
            vector_store,
            [VectorKind.ENTITY]
            if vector_store is not None and EvidenceSearchLeg.SEMANTIC in legs
            else [],
            timeout=timeout,
        )
        if store_state is IndexState.NOT_READY:
            index_state = IndexState.NOT_READY
    except Exception:
        _LOGGER.exception("Entity index state read failed")
        return IndexState.READY, EntityResult(status=EvidenceSearchStatus.FAILED)
    if index_state is IndexState.NOT_READY:
        return index_state, EntityResult(
            status=EvidenceSearchStatus.INDEX_NOT_READY, index_state=index_state
        )
    return index_state, None


def _search_legs(
    mode: EvidenceSearchMode, vector_store: VectorStore | None
) -> list[EvidenceSearchLeg]:
    """Return the search legs supported by the selected backend."""
    if vector_store is not None and mode is EvidenceSearchMode.HYBRID:
        return [EvidenceSearchLeg.SEMANTIC]
    if mode is EvidenceSearchMode.HYBRID:
        return [EvidenceSearchLeg.LEXICAL, EvidenceSearchLeg.SEMANTIC]
    return [EvidenceSearchLeg(mode.value)]


def _result_status(
    leg_failures: Sequence[LegFailure],
    leg_count: int,
    guard_failure: LegFailure | None,
    has_hits: bool,
) -> EvidenceSearchStatus:
    """Return the aggregate search status from its completed legs.

    A withdrawn semantic leg makes a completed search partial even without a
    failed leg.
    """
    if leg_failures and len(leg_failures) == leg_count:
        return EvidenceSearchStatus.FAILED
    if leg_failures or guard_failure is not None:
        return EvidenceSearchStatus.PARTIAL
    if has_hits:
        return EvidenceSearchStatus.OK
    return EvidenceSearchStatus.NO_MATCH


async def explore_relationships(  # noqa: PLR0911
    store: GraphStore,
    entity_id: str,
    *,
    scope: frozenset[str],
    relation_types: Sequence[str] | None = None,
    depth: int = 1,
    max_nodes: int = DEFAULT_MAX_NODES,
    max_edges: int = DEFAULT_MAX_EDGES,
    include_derived: bool = True,
    timeout: float | None = None,
) -> ExplorationResult:
    """Explore the entity relations around one entity, within bounds.

    The walk follows relations that join two entities. With ``relation_types``
    only those declared types are followed. Without it, every relation type the
    stored schema declares is followed. Graph-owned names such as ``MATCHES`` are
    not declared and are refused. An entity shows its own declared type, or the
    nearest declared parent; a start with neither is unavailable. Both ends of a
    relation must have effective types, and the pair must be allowed by the
    stored schema. Hidden rows still count toward the per-frontier row limit.

    A relation with a visible passage in scope is an assertion, and its passages
    are listed in the edge. A relation without any passage is a path. A relation
    whose passages are all superseded or out of scope is dropped.

    Matched entities are walked as groups. The start may be a member or the
    resolved entity, and both give the same result. A group is one node and
    shows its members' other names. A relation between two members of one
    group is left out. Relations with the same ends, type and direction are one
    edge, with their passages combined.

    The walk stops at the bound it hits first in each step, and ``truncated_by``
    names every bound that cut the walk. ``depth`` reports the bound when an
    entity at the last depth has a connection to an entity that was not reached.

    Args:
        store: The graph store to read.
        entity_id: The id of the start entity, as a canonical UUID string.
        scope: Keys of the documents whose passages may be used.
        relation_types: The relation types to follow. None follows every schema
            relation type.
        depth: How many relations to follow from the start entity. 1 or 2.
        max_nodes: The most entities to return, not counting the start. Between 1
            and 200.
        max_edges: The most edges to return. Between 1 and 200.
        include_derived: Whether derived relations are included in the walk.
        timeout: Server-side transaction timeout in seconds for each store read.
            None uses the server's default.

    Returns:
        The nodes, edges and bounds. An unavailable or malformed start gives no
        nodes or edges.

    Raises:
        ValueError: ``depth``, ``max_nodes`` or ``max_edges`` is outside its range.
        UnknownSchemaNameError: A relation type is not declared in the schema.
        StoredSchemaMissingError: The graph has no stored schema.
    """
    if not 1 <= depth <= MAX_DEPTH:
        raise ValueError(f"depth must be 1 or 2, got {depth}")
    if not 1 <= max_nodes <= MAX_EXPLORE_BOUND:
        raise ValueError(f"max_nodes must be 1 to {MAX_EXPLORE_BOUND}, got {max_nodes}")
    if not 1 <= max_edges <= MAX_EXPLORE_BOUND:
        raise ValueError(f"max_edges must be 1 to {MAX_EXPLORE_BOUND}, got {max_edges}")
    if not _is_canonical_uuid(entity_id):
        return ExplorationResult(
            status=ExplorationStatus.MALFORMED, detail="not an entity id"
        )
    if not scope:
        return ExplorationResult(status=ExplorationStatus.UNAVAILABLE)

    try:
        schema = await require_stored_schema(store, timeout=timeout)
    except StoredSchemaMissingError:
        raise
    except Exception:
        _LOGGER.exception("Exploration schema read failed")
        return ExplorationResult(
            status=ExplorationStatus.FAILED, detail=_STORE_ERROR_MESSAGE
        )
    followed_types = _relation_types(schema, relation_types)
    try:
        resolved = await resolve_document_scope(store, scope, timeout=timeout)
    except Exception:
        _LOGGER.exception("Exploration document scope read failed")
        return ExplorationResult(
            status=ExplorationStatus.FAILED, detail=_STORE_ERROR_MESSAGE
        )
    if not resolved.all_documents and not resolved.node_ids:
        return ExplorationResult(status=ExplorationStatus.UNAVAILABLE)

    try:
        groups = await visible_groups(
            store, [entity_id], resolved, 1, schema=schema, timeout=timeout
        )
    except Exception:
        _LOGGER.exception("Entity support query failed for an exploration")
        return ExplorationResult(
            status=ExplorationStatus.FAILED, detail=_STORE_ERROR_MESSAGE
        )
    start = groups.get(entity_id)
    if start is None:
        return ExplorationResult(status=ExplorationStatus.UNAVAILABLE)

    try:
        nodes, edges, bounds = await _walk(
            store,
            start,
            schema=schema,
            resolved=resolved,
            relation_types=followed_types,
            depth=depth,
            max_nodes=max_nodes,
            max_edges=max_edges,
            include_derived=include_derived,
            timeout=timeout,
        )
    except Exception:
        _LOGGER.exception("Exploration walk failed for an entity")
        return ExplorationResult(
            status=ExplorationStatus.FAILED, detail=_STORE_ERROR_MESSAGE
        )
    return ExplorationResult(
        status=ExplorationStatus.OK,
        root=ExplorationNode(
            entity_id=start.entity_id,
            label=start.label,
            name=start.name,
            other_names=start.other_names,
            depth=0,
            properties=start.properties,
        ),
        nodes=nodes,
        edges=edges,
        truncated=bool(bounds),
        truncated_by=bounds,
    )


def _is_canonical_uuid(value: str) -> bool:
    """Return True when the value is a lowercase hyphenated UUID string."""
    try:
        return str(UUID(value)) == value
    except ValueError:
        return False


def _index_specs(
    labels: Iterable[str],
    legs: Sequence[EvidenceSearchLeg],
    *,
    vector_store: VectorStore | None = None,
) -> list[IndexSpec]:
    """Return the index each leg of each label searches, with its expected shape."""
    specs: list[IndexSpec] = []
    for label in labels:
        if EvidenceSearchLeg.LEXICAL in legs:
            specs.append(
                IndexSpec(
                    index_type=_FULLTEXT_TYPE,
                    label=label,
                    properties=(_NAME_PROPERTY,),
                )
            )
        if EvidenceSearchLeg.SEMANTIC in legs and vector_store is None:
            specs.append(
                IndexSpec(
                    index_type=_VECTOR_TYPE,
                    label=label,
                    properties=(_EMBEDDING_PROPERTY,),
                )
            )
    return specs


async def _leg_candidates(
    store: GraphStore,
    embedder: Embedder,
    *,
    leg: EvidenceSearchLeg,
    query: str,
    labels: Sequence[str],
    count: int,
    vector_store: VectorStore | None,
    hybrid: bool,
    alpha: float,
    timeout: float | None,
) -> _Ranked:
    """Return the candidates of one leg over every label, best first, once each.

    The per-label queries run together. One failing label fails the leg.
    """
    terms = ""
    vector: list[float] = []
    if leg is EvidenceSearchLeg.LEXICAL:
        terms = lucene_terms(query)
        if not terms:
            return _Ranked(candidates=[], hit_search_limit=False)
    else:
        [embedded] = await embedder.embed([query])
        vector = list(embedded)

    if leg is EvidenceSearchLeg.SEMANTIC and vector_store is not None:
        if hybrid:
            store_hits = await run_with_timeout(
                lambda: vector_store.hybrid_search(
                    VectorKind.ENTITY,
                    vector,
                    query,
                    limit=count,
                    alpha=alpha,
                    labels=labels,
                ),
                timeout,
            )
        else:
            store_hits = await run_with_timeout(
                lambda: vector_store.search(
                    VectorKind.ENTITY, vector, limit=count, labels=labels
                ),
                timeout,
            )
        rows = (
            await store.execute_read(
                entity_candidates_from_rows_query(),
                {
                    "rows": [
                        {"id": str(hit.id), "score": hit.score} for hit in store_hits
                    ],
                    "labels": list(labels),
                },
                timeout=timeout,
            )
            if store_hits
            else []
        )
        found = [_Candidate(str(row["entity_id"]), float(row["score"])) for row in rows]
        return _ranked(found, hit_search_limit=len(store_hits) >= count)

    async def read_label(label: str) -> Sequence[Mapping[str, Any]]:
        if leg is EvidenceSearchLeg.LEXICAL:
            call = await store.fulltext_search_call(
                label=label, properties=[_NAME_PROPERTY]
            )
            statement = entity_candidates_query(label, call.text)
            parameters: dict[str, Any] = {
                **call.params,
                "fulltext_terms": terms,
                "k": count,
            }
        else:
            call = await store.vector_search_call(
                label=label, vector_property=_EMBEDDING_PROPERTY
            )
            statement = entity_candidates_query(label, call.text)
            parameters = {**call.params, "vector": vector, "k": count}
        return await store.execute_read(statement, parameters, timeout=timeout)

    label_results = await asyncio.gather(
        *(read_label(label) for label in labels), return_exceptions=True
    )
    found = []
    hit_search_limit = False
    for _label, result in zip(labels, label_results, strict=True):
        if isinstance(result, BaseException):
            raise result
        hit_search_limit = hit_search_limit or len(result) >= count
        found.extend(
            _Candidate(str(row["entity_id"]), float(row["score"])) for row in result
        )
    return _ranked(found, hit_search_limit=hit_search_limit)


def _ranked(candidates: list[_Candidate], *, hit_search_limit: bool) -> _Ranked:
    """Order the candidates best first and keep the first entry of each id."""
    candidates.sort(key=lambda candidate: (-candidate.score, candidate.entity_id))
    first_seen: dict[str, _Candidate] = {}
    for candidate in candidates:
        first_seen.setdefault(candidate.entity_id, candidate)
    return _Ranked(
        candidates=list(first_seen.values()), hit_search_limit=hit_search_limit
    )


async def _load_visible(
    store: GraphStore,
    entity_ids: Iterable[str],
    resolved: ResolvedScope,
    support_limit: int,
    *,
    schema: GraphSchema,
    allowed: frozenset[str] | None = None,
    bodies: bool = True,
    current_only: bool = False,
    timeout: float | None = None,
) -> dict[str, _VisibleEntity]:
    """Return visible entities that have a passage in scope, with their support.

    An entity with no passage in scope is left out. An entity whose leaf label
    has no declared type or retained ancestor is hidden entirely, so none of
    its rows contribute support. With ``allowed``, an entity that shows as any
    other type is hidden too.
    """
    ids = sorted(set(entity_ids))
    if not ids:
        return {}
    rows = await store.execute_read(
        entity_mentions_query(bodies=bodies, current_only=current_only),
        {
            "entity_ids": ids,
            "scope_ids": sorted(resolved.node_ids),
            "all_documents": resolved.all_documents,
            "support_limit": support_limit,
        },
        timeout=timeout,
    )
    visible: dict[str, _VisibleEntity] = {}
    for row in rows:
        entity_id = str(row["entity_id"])
        entry = visible.get(entity_id)
        if entry is None:
            entity = row["entity"]
            merge_key = entity.get("merge_key")
            if not merge_key:
                continue
            label = schema.visible_type(leaf_label_of_merge_key(str(merge_key)))
            if label is None or (allowed is not None and label not in allowed):
                continue
            entry = _VisibleEntity(
                name=str(entity.get("name", "")),
                label=label,
                properties=_properties(entity),
            )
            visible[entity_id] = entry
        if row["visible"]:
            stored = stored_chunk(row)
            entry.supports.append(supporting_passage(stored.chunk, stored.document_key))
    return visible


async def read_mentions(
    store: GraphStore,
    entity_ids: Sequence[str],
    resolved: ResolvedScope,
    *,
    bodies: bool = True,
    timeout: float | None = None,
) -> list[tuple[str, StoredChunk]]:
    """Return every current passage in scope that mentions one of the entities.

    Args:
        store: The graph store to read.
        entity_ids: Stored entity ids.
        resolved: The document scope the passages must belong to.
        bodies: Whether to load the text of the passages.
        timeout: Timeout in seconds for the store read.

    Returns:
        One pair for each entity and passage, in document and reading order.
    """
    rows = await store.execute_read(
        entity_mentions_query(bodies=bodies, current_only=True),
        {
            "entity_ids": list(entity_ids),
            "scope_ids": sorted(resolved.node_ids),
            "all_documents": resolved.all_documents,
            "support_limit": _EVERY_PASSAGE,
        },
        timeout=timeout,
    )
    found = [
        (str(row["entity_id"]), stored_chunk(row)) for row in rows if row["visible"]
    ]
    found.sort(key=lambda item: (item[1].document_key, item[1].chunk.index, item[0]))
    return found


async def visible_groups(
    store: GraphStore,
    entity_ids: Sequence[str],
    resolved: ResolvedScope,
    support_limit: int,
    *,
    schema: GraphSchema,
    allowed: frozenset[str] | None = None,
    bodies: bool = True,
    current_only: bool = False,
    timeout: float | None = None,
) -> dict[str, VisibleGroup]:
    """Return the matched group of each id, with the members that are in scope.

    A member joins the group only when a passage in scope mentions it, so a
    member outside the scope adds no name, passage or edge. The group is shown
    by its member with the most passages in scope. An id with no member in
    scope is left out of the result. So is the id of a member that may not be
    shown, because its group would reveal what it was joined with.

    Args:
        store: The graph store to read.
        entity_ids: Entity ids or resolved entity ids.
        resolved: The document scope the passages must belong to.
        support_limit: The most passages listed for the group.
        schema: The schema the entities belong to.
        allowed: The labels that may show, or None for every declared type.
        bodies: Whether to load the text of the passages. No result holds it.
        current_only: Whether a passage counts only when it has the current
            content of its document. See ``entity_mentions_query``.
        timeout: Timeout in seconds for each store read.

    Returns:
        The group by requested id.
    """
    groups = await run_with_timeout(
        lambda: read_entity_groups(store, [UUID(item) for item in entity_ids]),
        timeout,
    )
    member_ids = sorted(
        {str(member.id) for group in groups.values() for member in group.members}
    )
    if not member_ids:
        return {}
    visible = await _load_visible(
        store,
        member_ids,
        resolved,
        support_limit,
        schema=schema,
        allowed=allowed,
        bodies=bodies,
        current_only=current_only,
        timeout=timeout,
    )
    count_rows = await store.execute_read(
        entity_scope_passage_counts_query(),
        {
            "entity_ids": member_ids,
            "scope_ids": sorted(resolved.node_ids),
            "all_documents": resolved.all_documents,
        },
        timeout=timeout,
    )
    counts = {str(row["entity_id"]): int(row["passage_count"]) for row in count_rows}
    result: dict[str, VisibleGroup] = {}
    for requested, group in groups.items():
        members = [
            GroupMember(
                id=member.id,
                name=member.name,
                passage_count=counts.get(str(member.id), 0),
            )
            for member in group.members
            if str(member.id) in visible
        ]
        members = [member for member in members if member.passage_count > 0]
        shown_ids = {member.id for member in members}
        hidden_ids = {member.id for member in group.members} - shown_ids
        if not members or requested in hidden_ids:
            continue
        scoped = EntityGroup(members=members)
        shown = visible[str(scoped.shown_id)]
        member_keys = [str(member_id) for member_id in scoped.member_ids]
        # One passage can mention several members of a group.
        supports = list(
            {
                support.evidence_id: support
                for key in member_keys
                for support in visible[key].supports
            }.values()
        )
        result[str(requested)] = VisibleGroup(
            entity_id=str(scoped.shown_id),
            name=scoped.shown_name,
            other_names=scoped.other_names[:MAX_OTHER_NAMES],
            label=shown.label,
            properties=_merged_properties([visible[key] for key in member_keys]),
            member_ids=member_keys,
            supports=supports[:support_limit],
        )
    return result


def _merged_properties(members: Sequence[_VisibleEntity]) -> dict[str, object]:
    """Return the properties of a group, one value per key.

    The first member that has a key gives its value. Distinct descriptions are
    joined with " | " in member order.
    """
    merged: dict[str, object] = {}
    for member in members:
        for key, value in member.properties.items():
            merged.setdefault(key, value)
    descriptions = dict.fromkeys(
        str(member.properties.get("description") or "") for member in members
    )
    descriptions.pop("", None)
    if descriptions:
        merged["description"] = " | ".join(descriptions)
    return merged


def _properties(entity: Mapping[str, Any]) -> dict[str, object]:
    """Return the schema properties of an entity map, without internal fields."""
    return {
        key: value
        for key, value in entity.items()
        if key not in _INTERNAL_PROPERTIES and value is not None
    }


def supporting_passage(
    chunk: Chunk, document_key: str, quote: str | None = None
) -> SupportingPassage:
    """Build the public support entry for a visible chunk."""
    return SupportingPassage(
        evidence_id=encode_evidence_id(chunk_reference(chunk)),
        document_key=document_key,
        location=chunk_location(chunk),
        heading_path=list(chunk.heading_path),
        quote=quote,
    )


async def _load_derived_relationships(
    store: GraphStore,
    members_by_hit: Mapping[str, Sequence[str]],
    *,
    schema: GraphSchema,
    resolved: ResolvedScope,
    relation_types: Sequence[str],
    support_limit: int,
    timeout: float | None,
) -> tuple[dict[str, list[ExplorationEdge]], bool]:
    """Read bounded derived relations adjacent to the members of each hit.

    The rows are grouped under the hit, and an end that is a member of its group
    is reported as the hit's id.
    """
    if not members_by_hit:
        return {}, False
    scope_ids = sorted(resolved.node_ids)
    hit_by_member = {
        member_id: hit_id
        for hit_id, member_ids in members_by_hit.items()
        for member_id in member_ids
    }
    node_ids = list(hit_by_member)
    per_origin_limit = max(1, _EXPLORE_ROW_LIMIT // len(node_ids))
    row_limit = per_origin_limit + 1
    rows = await store.execute_read(
        explore_edges_query(),
        {
            "node_ids": node_ids,
            "relation_types": list(relation_types),
            "scope_ids": scope_ids,
            "all_documents": resolved.all_documents,
            "support_limit": support_limit,
            "row_limit": row_limit,
            "total_limit": min(len(node_ids) * row_limit, _EXPLORE_ROW_LIMIT + 1),
            "include_derived": True,
            "derived_only": True,
        },
        timeout=timeout,
    )
    candidate_counts: dict[str, int] = defaultdict(int)
    for row in rows:
        candidate_counts[str(row["origin_id"])] += 1
    truncated = len(rows) > _EXPLORE_ROW_LIMIT or any(
        count > per_origin_limit for count in candidate_counts.values()
    )
    rows = rows[:_EXPLORE_ROW_LIMIT]
    rows = await _derived_evidence(
        store,
        rows,
        scope_ids=scope_ids,
        all_documents=resolved.all_documents,
        support_limit=support_limit,
        timeout=timeout,
    )
    grouped: dict[str, list[ExplorationEdge]] = defaultdict(list)
    for row in rows:
        kind = _edge_kind(row)
        source_type = schema.visible_type(
            leaf_label_of_merge_key(str(row["source_merge_key"]))
        )
        target_type = schema.visible_type(
            leaf_label_of_merge_key(str(row["target_merge_key"]))
        )
        if kind is None or source_type is None or target_type is None:
            continue
        hit_id = hit_by_member[str(row["origin_id"])]
        if len(grouped[hit_id]) < _DERIVED_EDGE_LIMIT:
            edge = _edge(row, kind)
            ends = {
                end: hit_id
                for end, member_id in (
                    ("source_id", edge.source_id),
                    ("target_id", edge.target_id),
                )
                if hit_by_member.get(member_id) == hit_id
            }
            grouped[hit_id].append(edge.model_copy(update=ends))
        else:
            truncated = True
    return dict(grouped), truncated


def _combine(
    rankings: Mapping[EvidenceSearchLeg, _Ranked],
    visible: Mapping[str, VisibleGroup],
    *,
    mode: EvidenceSearchMode,
    limit: int,
    rrf_k: int,
) -> list[EntityHit]:
    """Fuse the legs over the visible entities, and build the best hits."""
    kept: dict[EvidenceSearchLeg, list[_Candidate]] = {
        leg: [
            candidate
            for candidate in ranked.candidates
            if candidate.entity_id in visible
        ]
        for leg, ranked in rankings.items()
    }
    legs_by_id: dict[str, list[EvidenceSearchLeg]] = defaultdict(list)
    raw_score: dict[str, float] = {}
    for leg in EvidenceSearchLeg:
        for candidate in kept.get(leg, []):
            legs_by_id[candidate.entity_id].append(leg)
            raw_score.setdefault(candidate.entity_id, candidate.score)

    if mode is EvidenceSearchMode.HYBRID:
        scores = reciprocal_rank_fusion(
            [
                [candidate.entity_id for candidate in kept[leg]]
                for leg in EvidenceSearchLeg
                if leg in kept
            ],
            rrf_k=rrf_k,
        )
    else:
        scores = raw_score
    ordered = sorted(scores, key=lambda entity_id: (-scores[entity_id], entity_id))
    return [
        EntityHit(
            entity_id=entity_id,
            label=visible[entity_id].label,
            name=visible[entity_id].name,
            other_names=visible[entity_id].other_names,
            properties=visible[entity_id].properties,
            kind=visible[entity_id].kind,
            score=scores[entity_id],
            legs=legs_by_id[entity_id],
            support=visible[entity_id].supports,
        )
        for entity_id in ordered[:limit]
    ]


async def _walk(  # noqa: PLR0912, PLR0915
    store: GraphStore,
    start: VisibleGroup,
    *,
    schema: GraphSchema,
    resolved: ResolvedScope,
    relation_types: Sequence[str],
    depth: int,
    max_nodes: int,
    max_edges: int,
    include_derived: bool,
    timeout: float | None = None,
) -> tuple[list[ExplorationNode], list[ExplorationEdge], list[ExplorationBound]]:
    """Walk the entity relations breadth first and return the bounded result.

    The walk starts from every member of the start group and reads each reached
    group through all of its members. Groups are counted before the bounds apply,
    so ``max_nodes`` and ``max_edges`` limit what is shown. One extra step after
    ``depth`` looks for connections from the last entities to entities not yet
    reached. It only sets the depth bound, and it adds nothing.
    """
    scope_ids = sorted(resolved.node_ids)
    all_documents = resolved.all_documents
    followed_types = list(relation_types)
    groups_by_member: dict[str, VisibleGroup] = dict.fromkeys(start.member_ids, start)
    visited = {start.entity_id}
    frontier = list(start.member_ids)
    edge_index: dict[tuple[str, str, str], int] = {}
    nodes: list[ExplorationNode] = []
    edges: list[ExplorationEdge] = []
    bounds: set[ExplorationBound] = set()
    for level in range(1, depth + 2):
        per_origin_limit = max(1, _EXPLORE_ROW_LIMIT // len(frontier))
        row_limit = per_origin_limit + 1
        rows = await store.execute_read(
            explore_edges_query(),
            {
                "node_ids": frontier,
                "relation_types": followed_types,
                "scope_ids": scope_ids,
                "all_documents": all_documents,
                "support_limit": _EDGE_SUPPORT_LIMIT,
                "row_limit": row_limit,
                "total_limit": min(len(frontier) * row_limit, _EXPLORE_ROW_LIMIT + 1),
                "include_derived": include_derived,
                "derived_only": False,
            },
            timeout=timeout,
        )
        candidate_counts: dict[str, int] = defaultdict(int)
        for row in rows:
            candidate_counts[str(row["origin_id"])] += 1
        if len(rows) > _EXPLORE_ROW_LIMIT or any(
            count > per_origin_limit for count in candidate_counts.values()
        ):
            bounds.add(ExplorationBound.CANDIDATES)
        rows = rows[:_EXPLORE_ROW_LIMIT]
        rows = await _derived_evidence(
            store,
            rows,
            scope_ids=scope_ids,
            all_documents=all_documents,
            support_limit=_EDGE_SUPPORT_LIMIT,
            timeout=timeout,
        )
        unknown = sorted(
            {str(row["entity_id"]) for row in rows} - groups_by_member.keys()
        )
        if unknown:
            groups_by_member.update(
                await visible_groups(
                    store, unknown, resolved, 1, schema=schema, timeout=timeout
                )
            )
        next_frontier: list[str] = []
        for row in rows:
            kind = _edge_kind(row)
            other_id = str(row["entity_id"])
            other = groups_by_member.get(other_id)
            if kind is None or other is None or other_id not in other.member_ids:
                continue
            relation_type = str(row["relation_type"])
            source_type = schema.visible_type(
                leaf_label_of_merge_key(str(row["source_merge_key"]))
            )
            target_type = schema.visible_type(
                leaf_label_of_merge_key(str(row["target_merge_key"]))
            )
            if (
                source_type is None
                or target_type is None
                or (
                    not row.get("derived")
                    and not schema.allows(relation_type, source_type, target_type)
                )
            ):
                continue
            source = groups_by_member[str(row["source_id"])].entity_id
            target = groups_by_member[str(row["target_id"])].entity_id
            if source == target:
                continue
            if level > depth:
                if other.entity_id not in visited:
                    bounds.add(ExplorationBound.DEPTH)
                continue
            if other.entity_id not in visited:
                if len(nodes) >= max_nodes:
                    bounds.add(ExplorationBound.NODES)
                    continue
                visited.add(other.entity_id)
                next_frontier.extend(other.member_ids)
                groups_by_member.update(dict.fromkeys(other.member_ids, other))
                nodes.append(
                    ExplorationNode(
                        entity_id=other.entity_id,
                        label=other.label,
                        name=other.name,
                        other_names=other.other_names,
                        depth=level,
                        properties=other.properties,
                    )
                )
            edge = _edge(row, kind).model_copy(
                update={"source_id": source, "target_id": target}
            )
            edge_key = (source, target, relation_type)
            if edge_key in edge_index:
                index = edge_index[edge_key]
                edges[index] = _merge_edges(edges[index], edge)
                continue
            if len(edges) >= max_edges:
                bounds.add(ExplorationBound.EDGES)
                return nodes, edges, _ordered(bounds)
            edge_index[edge_key] = len(edges)
            edges.append(edge)
        if level > depth or not next_frontier:
            break
        frontier = next_frontier
    return nodes, edges, _ordered(bounds)


def _proof_key(edge: ExplorationEdge) -> tuple[str, tuple[tuple[str, str, str], ...]]:
    """Return a derived edge's rule and premises as comparable strings."""
    return (
        edge.rule_id or "",
        tuple(
            (premise.source_id, premise.relation_type, premise.target_id)
            for premise in edge.premises
        ),
    )


def _merge_edges(existing: ExplorationEdge, new: ExplorationEdge) -> ExplorationEdge:
    """Combine two edges with the same ends, type and direction.

    The passages of both are kept once each, up to the per-edge support limit.
    The edge is an assertion when either edge is one. When only one edge is
    derived, the stated edge is returned alone if it is an assertion, because the
    premise passages of a derived edge do not state the relation.
    """
    if existing.derived != new.derived:
        stated, derived = (new, existing) if existing.derived else (existing, new)
        return stated if stated.kind is EdgeKind.ASSERTION else derived
    if existing.derived and _proof_key(existing) != _proof_key(new):
        return min(existing, new, key=_proof_key)
    evidence = list(existing.evidence)
    known = {passage.evidence_id for passage in evidence}
    for passage in new.evidence:
        if len(evidence) >= _EDGE_SUPPORT_LIMIT:
            break
        if passage.evidence_id not in known:
            evidence.append(passage)
            known.add(passage.evidence_id)
    kind = (
        EdgeKind.ASSERTION
        if EdgeKind.ASSERTION in (existing.kind, new.kind)
        else EdgeKind.PATH
    )
    return existing.model_copy(update={"kind": kind, "evidence": evidence})


async def _derived_evidence(
    store: GraphStore,
    raw_rows: Sequence[Mapping[str, Any]],
    *,
    scope_ids: Sequence[str],
    all_documents: bool,
    support_limit: int,
    timeout: float | None,
) -> list[dict[str, Any]]:
    """Load scoped source evidence for a page of derived relation rows."""
    rows = [dict(raw_row) for raw_row in raw_rows]
    premise_by_key: dict[tuple[str, str, str], RelationPremise] = {}
    for row in rows:
        if not row.get("derived"):
            continue
        raw_premises = row.get("premises", [])
        if isinstance(raw_premises, str):
            raw_premises = json.loads(raw_premises)
        premises = _PREMISES.validate_python(raw_premises)
        row["premises"] = premises
        source_premises = [
            premise for premise in premises if premise.relation_type != RESOLVED_AS
        ]
        row["source_count"] = len(source_premises)
        for premise in source_premises:
            key = (premise.source_id, premise.relation_type, premise.target_id)
            premise_by_key.setdefault(key, premise)
    if not premise_by_key:
        return rows

    evidence_rows = await store.execute_read(
        derived_premise_evidence_query(),
        {
            "premises": [premise.model_dump() for premise in premise_by_key.values()],
            "scope_ids": list(scope_ids),
            "all_documents": all_documents,
            "support_limit": max(1, support_limit),
        },
        timeout=timeout,
    )
    supports_by_premise = {
        (
            str(result["premise"]["source_id"]),
            str(result["premise"]["relation_type"]),
            str(result["premise"]["target_id"]),
        ): [support for support in result["supports"] if support is not None]
        for result in evidence_rows
    }
    for row in rows:
        if not row.get("derived"):
            continue
        proof = [
            supports_by_premise.get(
                (premise.source_id, premise.relation_type, premise.target_id), []
            )
            for premise in row["premises"]
            if premise.relation_type != RESOLVED_AS
        ]
        if any(not premise_supports for premise_supports in proof):
            row["source_count"] = 0
            row["supports"] = []
            continue
        row["supports"] = [premise_supports[0] for premise_supports in proof]
        extra_count = 0
        for support_index in range(1, max(1, support_limit)):
            extra = [
                premise_supports[support_index]
                for premise_supports in proof
                if len(premise_supports) > support_index
            ]
            extra = extra[: max(0, support_limit - extra_count)]
            row["supports"].extend(extra)
            extra_count += len(extra)
            if extra_count >= support_limit:
                break
    return rows


def _ordered(bounds: set[ExplorationBound]) -> list[ExplorationBound]:
    """Return the bounds in a fixed order, so results compare equal."""
    return [bound for bound in ExplorationBound if bound in bounds]


def _edge_kind(row: Mapping[str, Any]) -> EdgeKind | None:
    """Return the kind of a relation row, or None when the relation is dropped.

    A relation with no source passages is a path. A relation with source passages
    is an assertion when one of them is visible in scope. A relation whose source
    passages are all hidden is dropped.
    """
    if row.get("derived") and not row["supports"]:
        return None
    if row["source_count"] == 0:
        return EdgeKind.PATH
    if row["supports"]:
        return EdgeKind.ASSERTION
    return None


def _edge(row: Mapping[str, Any], kind: EdgeKind) -> ExplorationEdge:
    """Build the public edge for one relation row."""
    quotes = quotes_by_chunk(row.get("quotes") or [])
    evidence = [
        supporting_passage(
            stored.chunk, stored.document_key, quotes.get(str(stored.chunk.id))
        )
        for stored in (stored_chunk(support) for support in row["supports"])
    ]
    return ExplorationEdge(
        source_id=str(row["source_id"]),
        target_id=str(row["target_id"]),
        relation_type=str(row["relation_type"]),
        kind=kind,
        evidence=evidence if kind is EdgeKind.ASSERTION else [],
        derived=bool(row.get("derived", False)),
        rule_id=str(row["rule_id"]) if row.get("rule_id") is not None else None,
        premises=list(row.get("premises", [])),
    )
