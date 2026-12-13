"""Build the short list of similar entities that each question asks about."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from uuid import UUID

from rapidfuzz import fuzz

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.entity_group import EntityGroup
from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.match_question import MatchCandidate, MatchQuestion
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.text import normalize_text
from agrag.cypher.evidence import entity_candidates_query
from agrag.cypher.match_questions import match_question_edges_query
from agrag.cypher.resolution_read import (
    fetch_active_matches_among_ids_query,
    fetch_decided_pairs_query,
)
from agrag.embedding.base import Embedder
from agrag.evidence._shared import lucene_terms
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.graphdb.entity_groups import read_entity_groups
from agrag.ingestion.resolve.candidate_source import GraphCandidateSource
from agrag.ingestion.resolve.zone_classifier import DISCARD_THRESHOLD, name_pair_gate
from agrag.ingestion.resolved_entities import MatchDecision
from agrag.observability import record_stage_failure
from agrag.vectordb.base import VectorStore


PER_SOURCE = 3
MAX_CANDIDATES = 2 * PER_SOURCE
NEAR_IDENTICAL = 0.97
_SEARCH_LIMIT = 20


@dataclass
class ShortLists:
    """The questions to ask and the matches that need none.

    Attributes:
        questions: One per entity with a non-empty list, in the input order.
        near_identical: Matches between near-identical names.
        failures: Entities whose search failed. They get no question.
    """

    questions: list[MatchQuestion] = field(default_factory=list)
    near_identical: list[MatchDecision] = field(default_factory=list)
    failures: list[StageFailure] = field(default_factory=list)


async def build_short_lists(
    entities: Sequence[Entity],
    *,
    graph_store: GraphStore,
    embedder: Embedder,
    vector_store: VectorStore | None = None,
    pool: Sequence[Entity] | None = None,
) -> ShortLists:
    """List the similar entities of the same type for each entity.

    A search list holds the first three full-text hits on the name and the first
    three by name similarity, after leaving out entities of the same group, pairs
    stopped by the name gate or a keep apart block, and pairs already answered. A
    pair with a pending question is listed again. A pair is listed once, for the
    entity that comes first.

    Args:
        entities: The entities that ask.
        graph_store: Where the entities live.
        embedder: Embeds names.
        vector_store: External dense index. None uses the graph's index.
        pool: When set, candidates come only from these entities, and pairs that
            are matched or already answered are listed again.

    Returns:
        The questions, the near-identical matches and the failed searches.
    """
    result = ShortLists()
    source = GraphCandidateSource(
        graph_store=graph_store,
        embedder=embedder,
        vector_store=vector_store,
        limit=_SEARCH_LIMIT,
    )
    seen: set[frozenset[UUID]] = set()
    vectors: dict[str, list[float]] = {}
    for entity in entities:
        try:
            await _add_question(
                entity,
                result,
                seen,
                graph_store=graph_store,
                embedder=embedder,
                source=source,
                pool=pool,
                vectors=vectors,
            )
        except Exception as exc:  # noqa: BLE001
            trace_id, span_id = record_stage_failure(exc)
            result.failures.append(
                StageFailure(
                    item_id=str(entity.id),
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                    trace_id=trace_id,
                    span_id=span_id,
                )
            )
    return result


async def _add_question(
    entity: Entity,
    result: ShortLists,
    seen: set[frozenset[UUID]],
    *,
    graph_store: GraphStore,
    embedder: Embedder,
    source: GraphCandidateSource,
    pool: Sequence[Entity] | None,
    vectors: dict[str, list[float]],
) -> None:
    """Add one entity's question and near-identical matches to the result."""
    if pool is None:
        text_hits = await _text_hits(graph_store, entity)
        vector_hits = [
            candidate
            for candidate, _ in await source.global_candidates_for(_mention(entity))
        ]
        active: set[UUID] = set()
    else:
        text_hits = []
        vector_hits = [item for item in pool if item.label == entity.label]
        rows = await graph_store.execute_read(
            fetch_active_matches_among_ids_query(),
            {"ids": [str(item.id) for item in vector_hits], "job_id": None},
        )
        active = {
            UUID(str(row[other]))
            for row in rows
            for own, other in (
                ("entity_a_id", "entity_b_id"),
                ("entity_b_id", "entity_a_id"),
            )
            if str(row[own]) == str(entity.id)
        }
    found = {
        item.id: item
        for item in (*text_hits, *vector_hits)
        if item.id != entity.id
        and item.label == entity.label
        and normalize_text(item.name) != normalize_text(entity.name)
        and name_pair_gate(entity.name, item.name) is None
    }
    if not found:
        return
    groups = await read_entity_groups(graph_store, [entity.id, *found])
    own = _member_ids(groups, entity.id)
    refused = await _blocked(graph_store, own, groups, found)
    if pool is None:
        rows = await graph_store.execute_read(
            match_question_edges_query(), {"ids": [str(item) for item in own]}
        )
        answered = {
            UUID(str(row[key]))
            for row in rows
            if row["state"] == "answered"
            for key in ("entity_id", "candidate_id")
        } - own
        refused |= {
            item
            for item in found
            if answered & _member_ids(groups, item) or item in own
        }
    similarity = await _similarities(embedder, vectors, entity, list(found.values()))
    open_ids = [item for item in found if item not in refused]

    def first_per_group(ids: Sequence[UUID], limit: int) -> list[UUID]:
        kept: dict[UUID, UUID] = {}
        for item in ids:
            key = min(_member_ids(groups, item), key=str) if pool is None else item
            kept.setdefault(key, item)
        return list(kept.values())[:limit]

    by_similarity = sorted(open_ids, key=lambda item: (-similarity[item], str(item)))
    similar = [item for item in by_similarity if similarity[item] >= DISCARD_THRESHOLD]
    if pool is None:
        text_order = [item.id for item in text_hits if item.id in open_ids]
        chosen = first_per_group(
            [
                *first_per_group(text_order, PER_SOURCE),
                *first_per_group(similar, PER_SOURCE),
            ],
            MAX_CANDIDATES,
        )
    else:
        matched = [item for item in by_similarity if item in active]
        chosen = list(dict.fromkeys([*matched, *similar[:MAX_CANDIDATES]]))
    listed: list[MatchCandidate] = []
    for item in chosen:
        pair = frozenset(
            (min(own, key=str), min(_member_ids(groups, item), key=str))
            if pool is None
            else (entity.id, item)
        )
        if pair in seen:
            continue
        seen.add(pair)
        score = (
            fuzz.token_sort_ratio(
                normalize_text(entity.name), normalize_text(found[item].name)
            )
            / 100
        )
        if score >= NEAR_IDENTICAL:
            result.near_identical.append(
                MatchDecision(
                    entity_a_id=entity.id,
                    entity_b_id=item,
                    comparator="fuzzy_fast_path",
                    score=score,
                    similarity=similarity[item],
                    decided_at=datetime.now(UTC),
                )
            )
        else:
            listed.append(MatchCandidate(entity_id=item, similarity=similarity[item]))
    if listed:
        result.questions.append(MatchQuestion(entity_id=entity.id, candidates=listed))


def _mention(entity: Entity) -> ExtractedEntity:
    """Return the name of an entity as the mention the vector search takes."""
    return ExtractedEntity(
        chunk_id=entity.id,
        label=entity.label,
        text=entity.name,
        char_start=0,
        char_end=len(entity.name),
    )


def _member_ids(groups: dict[UUID, EntityGroup], entity_id: UUID) -> set[UUID]:
    """Return the ids in an entity's group, or the entity alone."""
    group = groups.get(entity_id)
    return set(group.member_ids) if group is not None else {entity_id}


async def _text_hits(graph_store: GraphStore, entity: Entity) -> list[Entity]:
    """Return the entities the full-text index on names finds, best first."""
    terms = lucene_terms(entity.name)
    if not terms:
        return []
    call = await graph_store.fulltext_search_call(
        label=entity.label, properties=["name"]
    )
    rows = await graph_store.execute_read(
        entity_candidates_query(entity.label, call.text),
        {**call.params, "fulltext_terms": terms, "k": _SEARCH_LIMIT},
    )
    ids = [UUID(str(row["entity_id"])) for row in rows]
    loaded = await load_entities(graph_store, ids)
    return [loaded[item] for item in ids if item in loaded]


def _ordered(first: object, second: object) -> tuple[str, str]:
    """Return a pair of ids in one order."""
    low, high = sorted((str(first), str(second)))
    return low, high


async def _blocked(
    graph_store: GraphStore,
    own: set[UUID],
    groups: dict[UUID, EntityGroup],
    found: dict[UUID, Entity],
) -> set[UUID]:
    """Return the candidates that a keep apart block separates from the group."""
    candidates_of: dict[tuple[str, str], set[UUID]] = {}
    for item in found:
        for left in own:
            for right in _member_ids(groups, item):
                if left != right:
                    candidates_of.setdefault(_ordered(left, right), set()).add(item)
    if not candidates_of:
        return set()
    rows = await graph_store.execute_read(
        fetch_decided_pairs_query(),
        {"pairs": [list(pair) for pair in sorted(candidates_of)], "job_id": None},
    )
    blocked_pairs = (
        _ordered(row["entity_a_id"], row["entity_b_id"])
        for row in rows
        if row.get("kind") == "block"
    )
    return {item for pair in blocked_pairs for item in candidates_of.get(pair, ())}


async def _similarities(
    embedder: Embedder,
    vectors: dict[str, list[float]],
    entity: Entity,
    candidates: list[Entity],
) -> dict[UUID, float]:
    """Return the cosine similarity of each candidate's name with the entity's.

    Vectors are kept by name in ``vectors``, so a name embedded for one entity
    is reused for every later entity in the same call.
    """
    names = list(dict.fromkeys([entity.name, *(item.name for item in candidates)]))
    missing = [name for name in names if name not in vectors]
    if missing:
        vectors.update(zip(missing, await embedder.embed(missing), strict=True))
    own = vectors[entity.name]
    return {item.id: _cosine(own, vectors[item.name]) for item in candidates}


def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
    """Return the cosine similarity of two vectors, or 0.0 on a zero vector."""
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norm = (sum(a * a for a in left) * sum(b * b for b in right)) ** 0.5
    return dot / norm if norm else 0.0
