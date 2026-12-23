"""Find visible passages by full-text search, vector search, or both.

A passage is a chunk. Only current text is visible: a chunk needs an open
``HAS_PART`` edge, must not be written by an in-flight job, and must belong to a
document in the caller's scope. Those rules are part of each search query, so
out-of-scope and superseded chunks never take a result slot.
"""

import asyncio
import logging
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from agrag.common.data_models.chunk import CHUNK_FULLTEXT_PROPERTIES, CHUNK_LABEL, Chunk
from agrag.common.data_models.evidence import (
    EvidenceCoverage,
    EvidenceSearchHit,
    EvidenceSearchLeg,
    EvidenceSearchMode,
    EvidenceSearchResult,
    EvidenceSearchStatus,
    IndexState,
    LegFailure,
)
from agrag.common.data_models.index_record import IndexInfo
from agrag.common.data_models.vector_record import VectorKind
from agrag.cypher.evidence import (
    lexical_candidates_query,
    semantic_candidates_from_rows_query,
    semantic_candidates_query,
)
from agrag.cypher.schema import vector_index_name
from agrag.embedding.base import Embedder, EmbeddingUnavailableError
from agrag.evidence._shared import (
    EMBEDDING_MISMATCH_MESSAGE,
    IndexSpec,
    chunk_from_row,
    chunk_location,
    chunk_reference,
    embedding_matches,
    indexes_ready,
    lucene_terms,
    resolve_document_scope,
    run_with_timeout,
    stores_ready,
)
from agrag.evidence.contract import DEFAULT_SEARCH_LIMIT
from agrag.evidence.cursors import (
    SearchCursorError,
    _digest,
    _read_cursor,
    _write_cursor,
)
from agrag.evidence.ids import encode_evidence_id
from agrag.evidence.rerank import Reranker
from agrag.evidence.run_status import run_statuses
from agrag.graphdb.base import GraphStore
from agrag.retrieval.settings import RetrievalSettings
from agrag.vectordb.base import VectorStore


_LOGGER = logging.getLogger(__name__)
_LEG_FAILED_MESSAGE = "search leg failed"
_RERANK_FAILED_MESSAGE = "rerank failed"
_RUN_STATUS_FAILED_MESSAGE = "run status read failed"
_MAX_CANDIDATES = 1000
_FULLTEXT_TYPE = "FULLTEXT"
_VECTOR_TYPE = "VECTOR"
_EMBEDDING_PROPERTY = "embedding"


@dataclass(frozen=True)
class _VisibleChunk:
    """One visible chunk as one search leg returned it."""

    evidence_id: str
    chunk: Chunk
    document_key: str
    version_id: str | None
    title: str
    published_at: date | None
    score: float


@dataclass(frozen=True)
class _Fused:
    """One visible chunk with its fused score and the legs that found it."""

    visible: _VisibleChunk
    score: float
    legs: list[EvidenceSearchLeg]


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[str]], *, rrf_k: int = 60
) -> dict[str, float]:
    """Fuse ranked id lists into one score per id.

    Each list adds ``1 / (rrf_k + rank)`` to the score of every id it contains,
    with ranks starting at 1. An id that several lists rank highly scores highest.

    Args:
        rankings: Lists of ids, best first. An id should appear once per list.
        rrf_k: The damping constant of the formula. The value 60 is the one
            from the original RRF paper, and it damps the effect of the top
            ranks.

    Returns:
        The fused score of each id that appears in any list.
    """
    scores: dict[str, float] = defaultdict(float)
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] += 1.0 / (rrf_k + rank)
    return dict(scores)


async def search_evidence(  # noqa: PLR0911, PLR0912
    store: GraphStore,
    embedder: Embedder,
    query: str,
    *,
    mode: EvidenceSearchMode = EvidenceSearchMode.HYBRID,
    limit: int = DEFAULT_SEARCH_LIMIT,
    cursor: str | None = None,
    scope: frozenset[str],
    vector_store: VectorStore | None = None,
    reranker: Reranker | None = None,
    settings: RetrievalSettings | None = None,
    timeout: float | None = None,
) -> EvidenceSearchResult:
    """Find up to ``limit`` visible passages that match a query.

    The lexical leg matches the words of the query against chunk text. The
    semantic leg embeds the query and searches the chunk embeddings. The hybrid
    mode runs both and fuses them, or delegates fusion to an external store.
    Every mode reads each index once, at the same candidate depth for every
    limit. Passages with equal scores are ordered by evidence id before a page
    is cut and before fusion, so a smaller limit gives the start of the same
    ranking. In hybrid mode with an external store, passages with equal scores
    keep the order the store returned.

    The tie rule covers only the candidates that were read. When equal scores
    cross the candidate ceiling, the index chooses which of them it returns.

    ``next_cursor`` continues the ranking with any limit. Each page runs the
    whole search again, and is returned only when the ranked passages, their
    order and their document versions are unchanged.

    Hybrid mode with a reranker reorders the top fused hits with the
    cross-encoder, and lexical and semantic modes never rerank. Search returns
    status ``index_not_ready`` when a needed index or external collection is
    missing. It returns ``empty_scope`` without searching when ``scope`` is
    empty.

    Args:
        store: The graph store to search.
        embedder: Embeds the query for the semantic leg. The lexical leg does not
            use it.
        query: The query text. Lucene syntax is not applied: each word is
            searched as a plain term.
        mode: Which legs to run.
        limit: The most hits to return. Must be positive.
        cursor: The ``next_cursor`` of an earlier result for the same query, mode
            and scope. None starts at the best passage.
        scope: Keys of the documents that may be searched.
        vector_store: Optional external vector store. Placement is not validated
            by this function.
        reranker: Scores passage texts against the query to reorder the top
            fused hits of hybrid mode. None runs hybrid search without rerank.
        settings: Fusion and rerank configuration. None uses the defaults.
        timeout: Server-side transaction timeout in seconds for each store read.
            None uses the server's default.

    Returns:
        The hits, best first, with the status, truncation flag, index state and
        any failed legs. ``has_more`` says whether the search found visible
        passages that rank after these hits, and ``coverage`` says how far the index
        candidates were read. A result that stopped before reading an index has
        coverage ``unknown``. A failed rerank stage is recorded in the failures
        and leaves the status and the fused order unchanged. A failed run status
        read is recorded in the failures and leaves the status and the hits
        unchanged, with ``run`` set to None. A search with a cursor that stops
        early or fails returns the same result as one without a cursor.

    Raises:
        ValueError: ``limit`` is not positive.
        SearchCursorError: The cursor is malformed, belongs to another query,
            mode or scope, or the ranked passages, their order or their document
            versions changed since it was written. A leg or rerank that fails on
            one page makes the cursor stale only when it changes those. Otherwise
            the page is returned with the failure in ``failures``.
    """
    retrieval = settings or RetrievalSettings()
    if limit <= 0:
        raise ValueError(f"limit must be positive, got {limit}")
    request = _digest([query, mode.value, sorted(scope)])
    offset, expected_ranking = _read_cursor(cursor, request)
    if not scope:
        return EvidenceSearchResult(status=EvidenceSearchStatus.EMPTY_SCOPE)

    try:
        resolved = await resolve_document_scope(store, scope, timeout=timeout)
    except Exception:
        _LOGGER.exception("Evidence document scope read failed")
        return EvidenceSearchResult(status=EvidenceSearchStatus.FAILED)
    unmatched = list(resolved.unmatched)
    if not resolved.all_documents and not resolved.node_ids:
        return EvidenceSearchResult(
            status=EvidenceSearchStatus.EMPTY_SCOPE, unmatched_scope=unmatched
        )

    try:
        indexes = await store.list_indexes(timeout=timeout)
    except Exception:
        _LOGGER.exception("Evidence index state read failed")
        return EvidenceSearchResult(
            status=EvidenceSearchStatus.FAILED, unmatched_scope=unmatched
        )

    semantic_failure = await _semantic_guard_failure(
        embedder,
        mode=mode,
        indexes=indexes,
        vector_store=vector_store,
        timeout=timeout,
    )
    legs = _search_legs(mode, vector_store)
    if semantic_failure is not None:
        if mode is EvidenceSearchMode.HYBRID:
            legs = [EvidenceSearchLeg.LEXICAL]
        else:
            return EvidenceSearchResult(
                status=EvidenceSearchStatus.FAILED,
                failures=[semantic_failure],
                unmatched_scope=unmatched,
            )

    index_state, early_result = await _readiness(
        store, legs, vector_store=vector_store, indexes=indexes, timeout=timeout
    )
    if early_result is not None:
        return early_result.model_copy(update={"unmatched_scope": unmatched})

    rankings, leg_failures, at_ceiling = await _gather_legs(
        store,
        embedder,
        legs,
        query,
        mode=mode,
        scope_ids=sorted(resolved.node_ids),
        all_documents=resolved.all_documents,
        vector_store=vector_store,
        alpha=retrieval.hybrid_alpha,
        timeout=timeout,
    )
    failures: list[LegFailure] = []
    if semantic_failure is not None:
        failures.append(semantic_failure)
    failures.extend(leg_failures)

    fused = _combine(rankings, mode=mode)
    status = _result_status(leg_failures, len(legs), semantic_failure, fused)

    reranked = False
    if mode is EvidenceSearchMode.HYBRID and reranker is not None and len(fused) >= 2:
        fused, reranked = await _rerank(fused, query, reranker, retrieval, failures)

    ranking = _digest(
        [
            [
                entry.visible.evidence_id,
                entry.visible.chunk.content_hash,
                entry.visible.version_id,
            ]
            for entry in fused
        ]
    )
    # A failed search has no ranking to compare, so its failures are returned.
    if (
        cursor is not None
        and status is not EvidenceSearchStatus.FAILED
        and (ranking != expected_ranking or offset >= len(fused))
    ):
        raise SearchCursorError("stale")
    end = offset + limit
    has_more = end < len(fused)

    hits = [_hit(entry) for entry in fused[offset:end]]
    try:
        runs = await run_statuses(store, [hit.document_key for hit in hits])
    except Exception:
        _LOGGER.exception("Evidence run status read failed")
        failures.append(
            LegFailure(
                leg=EvidenceSearchLeg.RUN_STATUS, message=_RUN_STATUS_FAILED_MESSAGE
            )
        )
        runs = {}
    return EvidenceSearchResult(
        status=status,
        hits=[
            hit.model_copy(update={"run": runs.get(hit.document_key)}) for hit in hits
        ],
        has_more=has_more,
        next_cursor=_write_cursor(end, request, ranking) if has_more else None,
        coverage=_coverage(
            interrupted=bool(leg_failures) or semantic_failure is not None,
            no_index_read=(
                mode is EvidenceSearchMode.LEXICAL and not lucene_terms(query)
            ),
            at_ceiling=at_ceiling,
        ),
        truncated=at_ceiling and len(hits) < limit,
        index_state=index_state,
        failures=failures,
        reranked=reranked,
        unmatched_scope=unmatched,
    )


def _search_legs(
    mode: EvidenceSearchMode, vector_store: VectorStore | None
) -> list[EvidenceSearchLeg]:
    """Return the search legs the mode and backend support."""
    if mode is not EvidenceSearchMode.HYBRID:
        return [EvidenceSearchLeg(mode.value)]
    if vector_store is not None:
        return [EvidenceSearchLeg.SEMANTIC]
    return [EvidenceSearchLeg.LEXICAL, EvidenceSearchLeg.SEMANTIC]


async def _readiness(
    store: GraphStore,
    legs: Sequence[EvidenceSearchLeg],
    *,
    vector_store: VectorStore | None,
    indexes: Sequence[IndexInfo],
    timeout: float | None,
) -> tuple[IndexState, EvidenceSearchResult | None]:
    """Return the index state, or the error result of an unreadable store.

    The result is None when the needed indexes and collections were checked.
    """
    try:
        index_state = await indexes_ready(
            store,
            _index_specs(legs, vector_store=vector_store),
            timeout=timeout,
            indexes=indexes,
        )
        store_state = await stores_ready(
            vector_store,
            [VectorKind.CHUNK]
            if vector_store is not None and EvidenceSearchLeg.SEMANTIC in legs
            else [],
            timeout=timeout,
        )
        if store_state is IndexState.NOT_READY:
            index_state = IndexState.NOT_READY
    except Exception:
        _LOGGER.exception("Evidence index state read failed")
        return IndexState.READY, EvidenceSearchResult(
            status=EvidenceSearchStatus.FAILED
        )
    if index_state is IndexState.NOT_READY:
        return index_state, EvidenceSearchResult(
            status=EvidenceSearchStatus.INDEX_NOT_READY, index_state=index_state
        )
    return index_state, None


async def _gather_legs(
    store: GraphStore,
    embedder: Embedder,
    legs: Sequence[EvidenceSearchLeg],
    query: str,
    *,
    mode: EvidenceSearchMode,
    scope_ids: list[str],
    all_documents: bool,
    vector_store: VectorStore | None,
    alpha: float,
    timeout: float | None,
) -> tuple[dict[EvidenceSearchLeg, list[_VisibleChunk]], list[LegFailure], bool]:
    """Run the legs together and collect their rankings and failures.

    The flag tells whether a completed leg got as many candidates as it may ask for.
    """
    results = await asyncio.gather(
        *(
            _run_leg(
                store,
                embedder,
                leg,
                query,
                mode=mode,
                scope_ids=scope_ids,
                all_documents=all_documents,
                vector_store=vector_store,
                alpha=alpha,
                timeout=timeout,
            )
            for leg in legs
        ),
        return_exceptions=True,
    )
    rankings: dict[EvidenceSearchLeg, list[_VisibleChunk]] = {}
    leg_failures: list[LegFailure] = []
    at_ceiling = False
    for leg, result in zip(legs, results, strict=True):
        if isinstance(result, (asyncio.CancelledError, EmbeddingUnavailableError)):
            raise result
        if isinstance(result, BaseException):
            _LOGGER.error(
                "Evidence search leg %s failed",
                leg.value,
                exc_info=(type(result), result, result.__traceback__),
            )
            leg_failures.append(LegFailure(leg=leg, message=_LEG_FAILED_MESSAGE))
            continue
        rankings[leg], leg_at_ceiling = result
        at_ceiling = at_ceiling or leg_at_ceiling
    return rankings, leg_failures, at_ceiling


def _result_status(
    leg_failures: Sequence[LegFailure],
    leg_count: int,
    semantic_failure: LegFailure | None,
    fused: Sequence[_Fused],
) -> EvidenceSearchStatus:
    """Return the aggregate status from the completed legs.

    A withdrawn semantic leg makes a completed search partial even without a
    failed leg.
    """
    if leg_failures and len(leg_failures) == leg_count:
        return EvidenceSearchStatus.FAILED
    if leg_failures or semantic_failure is not None:
        return EvidenceSearchStatus.PARTIAL
    if fused:
        return EvidenceSearchStatus.OK
    return EvidenceSearchStatus.NO_MATCH


def _coverage(
    *, interrupted: bool, no_index_read: bool, at_ceiling: bool
) -> EvidenceCoverage:
    """Return how far a search that ran its legs read the index candidates."""
    if interrupted:
        return EvidenceCoverage.INTERRUPTED
    if no_index_read:
        return EvidenceCoverage.UNKNOWN
    return EvidenceCoverage.CEILING if at_ceiling else EvidenceCoverage.EXHAUSTED


async def _rerank(
    fused: list[_Fused],
    query: str,
    reranker: Reranker,
    retrieval: RetrievalSettings,
    failures: list[LegFailure],
) -> tuple[list[_Fused], bool]:
    """Reorder the top fused hits with the reranker.

    On any reranker failure the fused order and scores stand, the failure is
    recorded, and the status is left alone.

    Returns:
        The hits in their final order and whether the reranker rescored them.
    """
    top = fused[: min(len(fused), retrieval.rerank_candidates)]
    try:
        async with asyncio.timeout(retrieval.rerank_timeout_seconds):
            scores = await reranker(
                query, [entry.visible.chunk.contextual_text for entry in top]
            )
    except asyncio.CancelledError:
        raise
    except Exception:
        _LOGGER.exception("Evidence rerank stage failed")
        failures.append(
            LegFailure(leg=EvidenceSearchLeg.RERANK, message=_RERANK_FAILED_MESSAGE)
        )
        return fused, False
    rescored = [
        replace(entry, score=float(score))
        for entry, score in zip(top, scores, strict=True)
    ]
    rescored.sort(key=lambda entry: (-entry.score, entry.visible.evidence_id))
    return [*rescored, *fused[len(top) :]], True


async def _semantic_guard_failure(
    embedder: Embedder,
    *,
    mode: EvidenceSearchMode,
    indexes: Sequence[IndexInfo],
    vector_store: VectorStore | None,
    timeout: float | None,
) -> LegFailure | None:
    """Return the semantic failure recorded by the dimension guard, or None.

    A dimension mismatch and an unreadable embedder both withdraw the semantic
    leg; only the mismatch carries the mismatch message.
    """
    if mode is EvidenceSearchMode.LEXICAL:
        return None
    try:
        matched = await embedding_matches(
            embedder,
            indexes=indexes,
            index_name=vector_index_name(CHUNK_LABEL, _EMBEDDING_PROPERTY),
            vector_store=vector_store,
            kind=VectorKind.CHUNK,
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


def _index_specs(
    legs: Sequence[EvidenceSearchLeg], *, vector_store: VectorStore | None = None
) -> list[IndexSpec]:
    """Return the index each leg searches."""
    specs: list[IndexSpec] = []
    if EvidenceSearchLeg.LEXICAL in legs:
        specs.append(
            IndexSpec(
                index_type=_FULLTEXT_TYPE,
                label=CHUNK_LABEL,
                properties=CHUNK_FULLTEXT_PROPERTIES,
            )
        )
    if EvidenceSearchLeg.SEMANTIC in legs and vector_store is None:
        specs.append(
            IndexSpec(
                index_type=_VECTOR_TYPE,
                label=CHUNK_LABEL,
                properties=(_EMBEDDING_PROPERTY,),
            )
        )
    return specs


async def _run_leg(
    store: GraphStore,
    embedder: Embedder,
    leg: EvidenceSearchLeg,
    query: str,
    *,
    mode: EvidenceSearchMode,
    scope_ids: list[str],
    all_documents: bool,
    vector_store: VectorStore | None,
    alpha: float,
    timeout: float | None,
) -> tuple[list[_VisibleChunk], bool]:
    """Return the visible hits of one leg and whether it filled its candidate read.

    The leg reads candidates once, at the ceiling. A depth that followed the limit
    would let the page size change the ties at the cut and the results of an
    approximate vector index.
    """
    if leg is EvidenceSearchLeg.LEXICAL:
        terms = lucene_terms(query)
        if not terms:
            return [], False
        call = await store.fulltext_search_call(
            label=CHUNK_LABEL, properties=list(CHUNK_FULLTEXT_PROPERTIES)
        )
        statement = lexical_candidates_query(call.text)
        parameters: dict[str, Any] = {**call.params, "fulltext_terms": terms}
    else:
        [vector] = await embedder.embed([query])
        if vector_store is not None:
            return await _run_external_semantic_leg(
                store,
                vector_store,
                vector,
                query,
                mode=mode,
                scope_ids=scope_ids,
                all_documents=all_documents,
                alpha=alpha,
                timeout=timeout,
            )
        call = await store.vector_search_call(
            label=CHUNK_LABEL, vector_property=_EMBEDDING_PROPERTY
        )
        statement = semantic_candidates_query(call.text)
        parameters = {**call.params, "vector": list(vector)}
    rows = await store.execute_read(
        statement,
        {
            **parameters,
            "k": _MAX_CANDIDATES,
            "scope_ids": scope_ids,
            "all_documents": all_documents,
        },
        timeout=timeout,
    )
    return _visible_rows(rows), _candidate_count(rows) >= _MAX_CANDIDATES


async def _run_external_semantic_leg(
    store: GraphStore,
    vector_store: VectorStore,
    vector: Sequence[float],
    query: str,
    *,
    mode: EvidenceSearchMode,
    scope_ids: list[str],
    all_documents: bool,
    alpha: float,
    timeout: float | None,
) -> tuple[list[_VisibleChunk], bool]:
    """Fetch external vector candidates once, then join them to the graph.

    Out-of-scope store hits still take candidate slots, so the flag compares the
    count of store hits, and not of visible passages, with the ceiling.
    """
    ceiling = min(_MAX_CANDIDATES, vector_store.max_results)
    if mode is EvidenceSearchMode.HYBRID:
        store_hits = await run_with_timeout(
            lambda: vector_store.hybrid_search(
                VectorKind.CHUNK, vector, query, limit=ceiling, alpha=alpha
            ),
            timeout,
        )
    else:
        store_hits = await run_with_timeout(
            lambda: vector_store.search(VectorKind.CHUNK, vector, limit=ceiling),
            timeout,
        )
    if not store_hits:
        return [], False
    # A fused store list is ranked, so its order breaks ties between equal scores.
    positions: dict[str, int] = {}
    if mode is EvidenceSearchMode.HYBRID:
        for position, hit in enumerate(store_hits):
            positions.setdefault(str(hit.id), position)
    rows = await store.execute_read(
        semantic_candidates_from_rows_query(),
        {
            "rows": [{"id": str(hit.id), "score": hit.score} for hit in store_hits],
            "scope_ids": scope_ids,
            "all_documents": all_documents,
        },
        timeout=timeout,
    )
    return _visible_rows(rows, positions), len(store_hits) >= ceiling


def _candidate_count(rows: Sequence[Mapping[str, Any]]) -> int:
    """Return the number of distinct candidate chunks, visible or not."""
    return len({row["chunk_id"] for row in rows})


def _visible_rows(
    rows: Sequence[Mapping[str, Any]], positions: Mapping[str, int] | None = None
) -> list[_VisibleChunk]:
    """Return the visible passages among candidate rows, best first and unique.

    A candidate is visible when the query found its document. Other rows
    have null document fields and are skipped. Equal scores are ordered by
    the chunk's position in ``positions``, then by evidence id. Two rows of
    one evidence id keep the better one, so a passage takes one place and
    casts one vote.
    """
    positions = positions or {}
    visible: list[tuple[int, _VisibleChunk]] = []
    for row in rows:
        if row["document_key"] is None:
            continue
        chunk = chunk_from_row(row["chunk"])
        visible.append(
            (
                positions.get(str(row["chunk_id"]), 0),
                _VisibleChunk(
                    evidence_id=encode_evidence_id(chunk_reference(chunk)),
                    chunk=chunk,
                    document_key=row["document_key"],
                    version_id=row["version_id"],
                    title=row["title"] or "",
                    published_at=(
                        date.fromisoformat(row["published_at"])
                        if row.get("published_at")
                        else None
                    ),
                    score=float(row["score"]),
                ),
            )
        )
    visible.sort(key=lambda pair: (-pair[1].score, pair[0], pair[1].evidence_id))
    best: dict[str, _VisibleChunk] = {}
    for _, item in visible:
        best.setdefault(item.evidence_id, item)
    return list(best.values())


def _combine(
    rankings: Mapping[EvidenceSearchLeg, list[_VisibleChunk]],
    *,
    mode: EvidenceSearchMode,
) -> list[_Fused]:
    """Merge the legs into fused hits, one per evidence id, best first."""
    by_id: dict[str, _VisibleChunk] = {}
    legs_by_id: dict[str, list[EvidenceSearchLeg]] = defaultdict(list)
    for leg in EvidenceSearchLeg:
        for item in rankings.get(leg, []):
            by_id.setdefault(item.evidence_id, item)
            legs_by_id[item.evidence_id].append(leg)

    if mode is EvidenceSearchMode.HYBRID:
        ranked_ids = [
            [item.evidence_id for item in rankings[leg]]
            for leg in EvidenceSearchLeg
            if leg in rankings
        ]
        scores = reciprocal_rank_fusion(ranked_ids)
    else:
        scores = {evidence_id: item.score for evidence_id, item in by_id.items()}

    ordered = sorted(by_id, key=lambda evidence_id: (-scores[evidence_id], evidence_id))
    return [
        _Fused(
            visible=by_id[evidence_id],
            score=scores[evidence_id],
            legs=legs_by_id[evidence_id],
        )
        for evidence_id in ordered
    ]


def _hit(entry: _Fused) -> EvidenceSearchHit:
    """Build the public hit for one fused chunk."""
    chunk = entry.visible.chunk
    return EvidenceSearchHit(
        evidence_id=entry.visible.evidence_id,
        document_key=entry.visible.document_key,
        version_id=entry.visible.version_id,
        title=entry.visible.title,
        published_at=entry.visible.published_at,
        content_hash=chunk.content_hash,
        location=chunk_location(chunk),
        heading_path=list(chunk.heading_path),
        text=chunk.text,
        score=entry.score,
        legs=entry.legs,
    )
