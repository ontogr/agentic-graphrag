"""Find themes: entity communities with the passages that mention their members.

A theme comes from the last community detection run, so its membership can be
stale. Membership that has since become invisible is filtered by the query, so
no hidden or out-of-scope passage can appear; documents added after the last
run are absent until the next run. Only passages and typed members are returned,
never community report text, because a community node carries no document
scope. A report is hidden when one of its members has no effective type, or
when a relation or endpoint pair used to build it is no longer allowed by the
stored schema.
"""

import json
import logging
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.community import COMMUNITY_LABEL
from agrag.common.data_models.entity import leaf_label_of_merge_key
from agrag.common.data_models.entity_search import SupportingPassage
from agrag.common.data_models.evidence import (
    EvidenceSearchLeg,
    EvidenceSearchStatus,
    IndexState,
    LegFailure,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.index_record import INDEX_STATE_ONLINE
from agrag.common.data_models.theme_search import ThemeEntity, ThemeHit, ThemeResult
from agrag.common.data_models.vector_record import VectorKind
from agrag.cypher.community_read import community_candidates_query, theme_passages_query
from agrag.cypher.schema import vector_index_name
from agrag.embedding.base import Embedder, EmbeddingUnavailableError
from agrag.evidence._shared import (
    EMBEDDING_MISMATCH_MESSAGE,
    chunk_location,
    chunk_reference,
    embedding_matches,
    resolve_document_scope,
    run_with_timeout,
    stored_chunk,
    stores_ready,
)
from agrag.evidence.contract import DEFAULT_SUPPORT_LIMIT, DEFAULT_THEME_LIMIT
from agrag.evidence.ids import encode_evidence_id
from agrag.graphdb.base import GraphStore
from agrag.retrieval.settings import RetrievalSettings
from agrag.schema.errors import StoredSchemaMissingError
from agrag.schema.stored import require_stored_schema
from agrag.vectordb.base import VectorStore


_LOGGER = logging.getLogger(__name__)
_FAILED_MESSAGE = "theme search failed"
_EMBEDDING_PROPERTY = "embedding"
_MAX_ENTITIES = 5


async def search_themes(  # noqa: PLR0911, PLR0912
    store: GraphStore,
    embedder: Embedder,
    query: str,
    *,
    scope: frozenset[str],
    limit: int = DEFAULT_THEME_LIMIT,
    support_limit: int = DEFAULT_SUPPORT_LIMIT,
    vector_store: VectorStore | None = None,
    settings: RetrievalSettings | None = None,
    timeout: float | None = None,
) -> ThemeResult:
    """Find up to ``limit`` themes whose member passages match a query.

    The query is embedded and searched against the community report embeddings
    of the last detection run, so a theme matches by meaning only. Each theme is
    returned with the visible in-scope passages that mention its member
    entities, and a community with no such passage is dropped. Communities come
    from the last ``detect_communities`` run: membership that has since become
    hidden or out of scope is filtered out, so no such passage can appear, and
    documents ingested after that run are absent until the next run.

    Args:
        store: The graph store to search.
        embedder: Embeds the query for the community vector search.
        query: The query text.
        scope: Keys of the documents whose passages may be used.
        limit: The most themes to return. Must be positive.
        support_limit: The most passages listed for each theme. Must be
            positive.
        vector_store: Optional external vector store holding the community
            embeddings. Placement is not validated by this function.
        settings: Retrieval configuration. None uses the defaults. Theme search
            reads no rerank or fusion setting; the parameter keeps the call
            shape of the other retrieval tools.
        timeout: Server-side transaction timeout in seconds for each store
            read. None uses the server's default.

    Returns:
        The themes, best first, with the status, truncation flag, index state
        and any failed leg.

    Raises:
        ValueError: ``limit`` or ``support_limit`` is not positive.
    """
    if limit <= 0:
        raise ValueError(f"limit must be positive, got {limit}")
    if support_limit <= 0:
        raise ValueError(f"support_limit must be positive, got {support_limit}")
    if not scope:
        return ThemeResult(status=EvidenceSearchStatus.EMPTY_SCOPE)

    try:
        schema = await require_stored_schema(store, timeout=timeout)
    except StoredSchemaMissingError:
        raise
    except Exception:
        _LOGGER.exception("Theme schema read failed")
        return ThemeResult(status=EvidenceSearchStatus.FAILED)
    try:
        resolved = await resolve_document_scope(store, scope, timeout=timeout)
    except Exception:
        _LOGGER.exception("Theme document scope read failed")
        return ThemeResult(status=EvidenceSearchStatus.FAILED)
    unmatched = list(resolved.unmatched)
    if not resolved.all_documents and not resolved.node_ids:
        return ThemeResult(
            status=EvidenceSearchStatus.EMPTY_SCOPE, unmatched_scope=unmatched
        )

    try:
        indexes = await store.list_indexes(timeout=timeout)
    except Exception:
        _LOGGER.exception("Theme index state read failed")
        return ThemeResult(status=EvidenceSearchStatus.FAILED)

    failure = await _semantic_failure(
        embedder,
        indexes=indexes,
        vector_store=vector_store,
        timeout=timeout,
    )
    if failure is not None:
        return ThemeResult(status=EvidenceSearchStatus.FAILED, failures=[failure])

    index_name = vector_index_name(COMMUNITY_LABEL, _EMBEDDING_PROPERTY)
    index_state = IndexState.NOT_READY
    if vector_store is None:
        if any(
            index.name == index_name and index.state == INDEX_STATE_ONLINE
            for index in indexes
        ):
            index_state = IndexState.READY
    else:
        index_state = await stores_ready(
            vector_store, [VectorKind.COMMUNITY], timeout=timeout
        )
    if index_state is IndexState.NOT_READY:
        return ThemeResult(
            status=EvidenceSearchStatus.INDEX_NOT_READY,
            index_state=index_state,
            unmatched_scope=unmatched,
        )

    candidate_count = min(limit * 3, 100)
    try:
        [vector] = await embedder.embed([query])
        candidates, pool_full = await _community_candidates(
            store,
            vector,
            count=candidate_count,
            vector_store=vector_store,
            timeout=timeout,
        )
        rows = await store.execute_read(
            theme_passages_query(),
            {
                "community_ids": [candidate.theme_id for candidate in candidates],
                "scope_ids": sorted(resolved.node_ids),
                "all_documents": resolved.all_documents,
                "support_limit": support_limit,
            },
            timeout=timeout,
        )
    except EmbeddingUnavailableError:
        raise
    except Exception:
        _LOGGER.exception("Theme search read failed")
        return ThemeResult(
            status=EvidenceSearchStatus.FAILED,
            index_state=index_state,
            failures=[
                LegFailure(leg=EvidenceSearchLeg.SEMANTIC, message=_FAILED_MESSAGE)
            ],
            unmatched_scope=unmatched,
        )

    themes = _combine(candidates, rows, schema=schema, limit=limit)
    truncated = pool_full and len(themes) < limit
    return ThemeResult(
        status=EvidenceSearchStatus.OK if themes else EvidenceSearchStatus.NO_MATCH,
        themes=themes,
        truncated=truncated,
        index_state=index_state,
        unmatched_scope=unmatched,
    )


async def _semantic_failure(
    embedder: Embedder,
    *,
    indexes: list[Any],
    vector_store: VectorStore | None,
    timeout: float | None,
) -> LegFailure | None:
    """Return the failure recorded by the dimension guard, or None."""
    try:
        matched = await embedding_matches(
            embedder,
            indexes=indexes,
            index_name=vector_index_name(COMMUNITY_LABEL, _EMBEDDING_PROPERTY),
            vector_store=vector_store,
            kind=VectorKind.COMMUNITY,
            timeout=timeout,
        )
    except EmbeddingUnavailableError:
        raise
    except Exception:
        _LOGGER.exception("The query embedder could not report its dimensions")
        return LegFailure(leg=EvidenceSearchLeg.SEMANTIC, message=_FAILED_MESSAGE)
    if not matched:
        return LegFailure(
            leg=EvidenceSearchLeg.SEMANTIC, message=EMBEDDING_MISMATCH_MESSAGE
        )
    return None


async def _community_candidates(
    store: GraphStore,
    vector: list[float],
    *,
    count: int,
    vector_store: VectorStore | None,
    timeout: float | None,
) -> tuple[list[ThemeHit], bool]:
    """Return the community candidates, best first, and whether the read filled up.

    Graph-native search reads the Community vector index. External search reads
    the external collection and returns the hit ids as they are; the passage
    query re-checks that each community is committed.
    """
    if vector_store is not None:
        hits = await run_with_timeout(
            lambda: vector_store.search(VectorKind.COMMUNITY, vector, limit=count),
            timeout,
        )
        seen: set[str] = set()
        candidates: list[ThemeHit] = []
        for hit in hits:
            theme_id = str(hit.id)
            if theme_id in seen:
                continue
            seen.add(theme_id)
            candidates.append(ThemeHit(theme_id=theme_id, score=hit.score))
        return candidates, len(hits) >= count
    call = await store.vector_search_call(
        label=COMMUNITY_LABEL, vector_property=_EMBEDDING_PROPERTY
    )
    rows = await store.execute_read(
        community_candidates_query(call.text),
        {**call.params, "vector": vector, "k": count},
        timeout=timeout,
    )
    candidates = [
        ThemeHit(theme_id=str(row["community_id"]), score=float(row["score"]))
        for row in rows
    ]
    return candidates, len(rows) >= count


def _combine(
    candidates: Iterable[ThemeHit],
    rows: Iterable[Mapping[str, Any]],
    *,
    schema: GraphSchema,
    limit: int,
) -> list[ThemeHit]:
    """Attach visible passages and typed members to the themes that remain.

    Rows of one community are kept in the query order, which ranks the chunks
    by member count and then by chunk position. A community id absent from the
    rows has no visible passage and is dropped. A report is also dropped when a
    member has no effective type, a stored relation type is no longer declared,
    or a stored endpoint pair is no longer allowed. The candidate score orders
    the themes; passages and members do not rank them.
    """
    passages_by_theme: dict[str, list[SupportingPassage]] = {}
    members_by_theme: dict[str, dict[tuple[str, str], ThemeEntity]] = {}
    inputs_by_theme: dict[str, tuple[Sequence[str], Sequence[str], Sequence[str]]] = {}
    hidden: set[str] = set()
    for row in rows:
        theme_id = str(row["community_id"])
        stored = stored_chunk(row)
        passages_by_theme.setdefault(theme_id, []).append(
            _passage(stored.chunk, stored.document_key)
        )
        inputs_by_theme.setdefault(
            theme_id,
            (
                row.get("member_types") or [],
                row.get("relation_types") or [],
                row.get("endpoint_triples") or [],
            ),
        )
        members = members_by_theme.setdefault(theme_id, {})
        for member in row.get("members") or []:
            if not isinstance(member, (list, tuple)) or len(member) < 2:
                continue
            name = str(member[0])
            member_type = schema.visible_type(leaf_label_of_merge_key(str(member[1])))
            if member_type is None:
                hidden.add(theme_id)
            else:
                members[(name, member_type)] = ThemeEntity(name=name, type=member_type)

    declared = {relation.label for relation in schema.relations}
    hits: list[ThemeHit] = []
    for candidate in candidates:
        theme_id = candidate.theme_id
        if theme_id not in passages_by_theme or theme_id in hidden:
            continue
        member_types, relation_types, endpoint_triples = inputs_by_theme[theme_id]
        if any(
            schema.visible_type(member_type) is None for member_type in member_types
        ):
            continue
        if any(str(relation) not in declared for relation in relation_types):
            continue
        if any(not _triple_allowed(schema, str(triple)) for triple in endpoint_triples):
            continue
        hits.append(
            ThemeHit(
                theme_id=theme_id,
                score=candidate.score,
                entities=list(members_by_theme[theme_id].values())[:_MAX_ENTITIES],
                passages=passages_by_theme[theme_id],
            )
        )
        if len(hits) == limit:
            break
    return hits


def _triple_allowed(schema: GraphSchema, triple: str) -> bool:
    """Return whether a stored endpoint triple is still allowed by the schema.

    The endpoints are stored as leaf labels, so each one is mapped to the
    type it now shows as. An endpoint with no visible type is not allowed.
    """
    try:
        source, relation, target = json.loads(triple)
    except (TypeError, ValueError):
        return True
    visible_source = schema.visible_type(str(source))
    visible_target = schema.visible_type(str(target))
    if visible_source is None or visible_target is None:
        return False
    return schema.allows(str(relation), visible_source, visible_target)


def _passage(chunk: Chunk, document_key: str) -> SupportingPassage:
    """Build the public passage entry for a visible chunk."""
    return SupportingPassage(
        evidence_id=encode_evidence_id(chunk_reference(chunk)),
        document_key=document_key,
        location=chunk_location(chunk),
        heading_path=list(chunk.heading_path),
    )
