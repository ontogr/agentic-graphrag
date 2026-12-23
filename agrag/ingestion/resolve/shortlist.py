"""Build the short list of similar entities that each question asks about."""

from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from agrag.common.data_models.entity import Entity, name_key
from agrag.common.data_models.entity_group import EntityGroup
from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.match_question import MatchCandidate, MatchQuestion
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.text import normalize_text
from agrag.cypher.evidence import entity_candidates_query
from agrag.cypher.match_questions import (
    alias_matches_query,
    match_question_edges_query,
    open_name_mentions_query,
)
from agrag.cypher.resolution_read import fetch_active_matches_among_ids_query
from agrag.embedding.base import Embedder
from agrag.evidence._shared import lucene_terms
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.graphdb.entity_groups import read_entity_groups
from agrag.ingestion.match_blocks import fetch_blocked_partners
from agrag.ingestion.resolve.candidate_source import GraphCandidateSource
from agrag.ingestion.resolve.zone_classifier import DISCARD_THRESHOLD, name_pair_gate
from agrag.observability import record_stage_failure
from agrag.vectordb.base import VectorStore


PER_SOURCE = 3
MAX_CANDIDATES = 2 * PER_SOURCE
# Several raw entities can be one thing, so one frequent name must not fill the
# list with its own mentions.
_SEARCH_LIMIT = 200


@dataclass
class ShortLists:
    """The questions to ask and the matches that need none.

    Attributes:
        questions: One per entity with a non-empty list, in the input order.
        failures: Entities whose search failed. They get no question.
    """

    questions: list[MatchQuestion] = field(default_factory=list)
    failures: list[StageFailure] = field(default_factory=list)


async def build_short_lists(
    entities: Sequence[Entity],
    *,
    graph_store: GraphStore,
    embedder: Embedder,
    vector_store: VectorStore | None = None,
    pool: Sequence[Entity] | None = None,
    waiting: Collection[str],
) -> ShortLists:
    """List the similar entities of the same type for each entity.

    A search picks names: the first three distinct names of the full-text hits
    and the first three distinct names by name similarity. Every stored entity
    with one of these names is listed, also when the search did not return it.
    Entities of the same group as the asking entity, pairs stopped by the name
    gate or a keep apart block, pairs whose answer was a match or no match, and
    all but one entity of each group are left out. Entities that an alias of the
    asking group names, or whose alias names the asking entity, are listed as
    well. The rest are ordered by similarity, then name, then id. A pair with a
    pending question is listed again. A pair is listed once, for the entity that
    comes first.

    Args:
        entities: The entities that ask.
        graph_store: Where the entities live.
        embedder: Embeds names.
        vector_store: External dense index. None uses the graph's index.
        pool: When set, candidates come only from these entities, and pairs that
            are matched or already answered are listed again. When None, the
            candidates are the entities that carry the picked names.
        waiting: Keys of documents whose mentions are left out.

    Returns:
        The questions and the failed searches.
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
                waiting=waiting,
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
    waiting: Collection[str],
) -> None:
    """Add one entity's question to the result."""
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
    alias_hits = (
        await _alias_entities(graph_store, entity, waiting) if pool is None else {}
    )
    if not found and not alias_hits:
        return
    similarity = await _similarities(embedder, vectors, entity, list(found.values()))
    found = (
        await _same_name_entities(
            graph_store,
            entity,
            found,
            text_hits=text_hits,
            similarity=similarity,
            waiting=waiting,
        )
        if pool is None
        else found
    )
    found = {**found, **alias_hits}
    similarity = await _similarities(embedder, vectors, entity, list(found.values()))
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
            if row["state"] == "answered" and row["verdict"] in ("match", "no_match")
            for key in ("entity_id", "candidate_id")
        } - own
        refused |= {
            item
            for item in found
            if answered & _member_ids(groups, item) or item in own
        }
    open_ids = [item for item in found if item not in refused]
    if pool is None:
        ordered = sorted(
            open_ids,
            key=lambda item: (-similarity[item], found[item].name, str(item)),
        )
        kept: dict[UUID, UUID] = {}
        for item in ordered:
            kept.setdefault(min(_member_ids(groups, item), key=str), item)
        chosen = list(kept.values())
    else:
        by_similarity = sorted(
            open_ids, key=lambda item: (-similarity[item], str(item))
        )
        similar = [
            item for item in by_similarity if similarity[item] >= DISCARD_THRESHOLD
        ]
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


async def _alias_entities(
    graph_store: GraphStore, entity: Entity, waiting: Collection[str]
) -> dict[UUID, Entity]:
    """Return the entities of the same type that an alias names, either way.

    The aliases of every member of the asking entity's group count, and so does
    the name of the asking entity.

    Args:
        graph_store: Where the entities live.
        entity: The asking entity.
        waiting: Keys of documents whose mentions are left out.
    """
    group = await read_entity_groups(graph_store, [entity.id])
    rows = await graph_store.execute_read(
        alias_matches_query(),
        {
            "members": [str(item) for item in _member_ids(group, entity.id)],
            "key": name_key(entity.label, entity.name),
            "waiting": sorted(waiting),
        },
    )
    ids = [UUID(str(row["entity_id"])) for row in rows]
    loaded = await load_entities(graph_store, ids) if ids else {}
    return {
        item: loaded[item]
        for item in ids
        if item in loaded
        and normalize_text(loaded[item].name) != normalize_text(entity.name)
    }


async def _same_name_entities(
    graph_store: GraphStore,
    entity: Entity,
    found: dict[UUID, Entity],
    *,
    text_hits: list[Entity],
    similarity: dict[UUID, float],
    waiting: Collection[str],
) -> dict[UUID, Entity]:
    """Return every entity that carries one of the names the search picks.

    The names are the first three distinct names of the full-text hits, then
    the first three distinct names of the similar candidates. Only entities with
    a visible mention outside ``waiting`` are kept, whichever search found them.
    """
    text_names = list(
        dict.fromkeys(
            name_key(item.label, item.name) for item in text_hits if item.id in found
        )
    )
    similar = sorted(
        found.values(), key=lambda item: (-similarity[item.id], str(item.id))
    )
    similar_names = list(
        dict.fromkeys(
            name_key(item.label, item.name)
            for item in similar
            if similarity[item.id] >= DISCARD_THRESHOLD
        )
    )
    names = list(dict.fromkeys([*text_names[:PER_SOURCE], *similar_names[:PER_SOURCE]]))
    if not names:
        return {}
    rows = await graph_store.execute_read(
        open_name_mentions_query(), {"waiting": sorted(waiting), "keys": names}
    )
    wanted = {UUID(str(row["entity_id"])) for row in rows} - {entity.id}
    missing = [item_id for item_id in wanted if item_id not in found]
    loaded = await load_entities(graph_store, missing) if missing else {}
    entities = {**loaded, **found}
    return {item_id: entities[item_id] for item_id in wanted if item_id in entities}


async def _blocked(
    graph_store: GraphStore,
    own: set[UUID],
    groups: dict[UUID, EntityGroup],
    found: dict[UUID, Entity],
) -> set[UUID]:
    """Return the candidates that a keep apart block separates from the group."""
    members = {member for item in found for member in _member_ids(groups, item)}
    partners = await fetch_blocked_partners(graph_store, [*own, *members])
    return {
        item
        for item in found
        if any(
            partners.get(member, set()) & own for member in _member_ids(groups, item)
        )
    }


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
