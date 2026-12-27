"""Navigate from one evidence passage to the passage before or after it.

A navigation call starts from an evidence id and returns the passage before or after
it in reading order, within one document version. Every returned passage belongs to
a document in the caller's scope, and it is read in the version the starting id
names, so a superseded id keeps its own neighbors.
"""

import logging
from typing import Any
from uuid import UUID

from agrag.common.data_models.evidence import (
    EvidenceKind,
    EvidenceReference,
    VersionStatus,
)
from agrag.common.data_models.navigation import (
    NavigationItem,
    NavigationRelation,
    NavigationResult,
    NavigationStatus,
    TruncationReason,
)
from agrag.cypher.evidence import (
    evidence_chunk_at_offset_query,
    evidence_chunks_query,
    navigation_chunks_query,
)
from agrag.evidence._shared import (
    StoredChunk,
    choose_chunk_set,
    chunk_location,
    chunk_reference,
    resolve_document_scope,
    source_range,
    stored_chunk,
)
from agrag.evidence.contract import (
    DEFAULT_NAV_LIMIT,
    DEFAULT_NAV_MAX_CHARS,
    MAX_NAV_MAX_CHARS,
)
from agrag.evidence.ids import (
    MalformedEvidenceIdError,
    decode_evidence_id,
    encode_evidence_id,
)
from agrag.graphdb.base import GraphStore


_LOGGER = logging.getLogger(__name__)
_STORE_ERROR_MESSAGE = "navigation store error"
_MAX_NAV_LIMIT = 50


async def navigate_document_tree(  # noqa: PLR0911
    store: GraphStore,
    evidence_id: str,
    relation: NavigationRelation,
    *,
    scope: frozenset[str],
    limit: int = DEFAULT_NAV_LIMIT,
    max_chars: int | None = DEFAULT_NAV_MAX_CHARS,
    timeout: float | None = None,
) -> NavigationResult:
    """Return the passages before or after one evidence id in reading order.

    A span id starts from the chunk of its version that covers the first
    character of the span. A chunk id starts from that chunk. Neighbors are read
    in the version of the starting chunk, whether or not that version is current.
    An id that names no evidence in scope, and a missing id, both give
    ``unavailable``.

    Every item holds its whole passage. Items that do not fit in ``max_chars`` in
    total, and items beyond ``limit``, are dropped. Either bound sets
    ``truncated`` and the reason. The first item is always returned.

    Args:
        store: The graph store to read.
        evidence_id: The evidence id of the starting passage.
        relation: ``previous`` or ``next``.
        scope: Keys of the documents the caller may read. An empty scope makes
            every id unavailable.
        limit: The most items to return. Must be between 1 and 50.
        max_chars: The most characters of item text to return, between 1 and 20000.
            None returns every item whole.
        timeout: Server-side transaction timeout in seconds for each store read.
            None uses the server's default.

    Returns:
        The items, the status and the truncation information.

    Raises:
        ValueError: ``limit`` or ``max_chars`` is outside its range.
    """
    if not 1 <= limit <= _MAX_NAV_LIMIT:
        raise ValueError(f"limit must be between 1 and {_MAX_NAV_LIMIT}, got {limit}")
    if max_chars is not None and not 1 <= max_chars <= MAX_NAV_MAX_CHARS:
        raise ValueError(
            f"max_chars must be between 1 and {MAX_NAV_MAX_CHARS}, got {max_chars}"
        )
    try:
        reference = decode_evidence_id(evidence_id)
    except MalformedEvidenceIdError as exc:
        return NavigationResult(status=NavigationStatus.MALFORMED, detail=str(exc))
    if not scope:
        return _unavailable()
    try:
        resolved = await resolve_document_scope(store, scope, timeout=timeout)
    except Exception:
        _LOGGER.exception("Navigation document scope read failed")
        return NavigationResult(
            status=NavigationStatus.FAILED, detail=_STORE_ERROR_MESSAGE
        )
    if not resolved.allows(str(reference.document_node_id)):
        return _unavailable()

    is_chunk = reference.kind is EvidenceKind.CHUNK
    rows = await _read_rows(
        store,
        evidence_chunks_query(by_chunk_id=True)
        if is_chunk
        else evidence_chunk_at_offset_query(),
        _anchor_parameters(reference),
        reference.document_node_id,
        timeout=timeout,
    )
    if rows is None:
        return NavigationResult(
            status=NavigationStatus.FAILED, detail=_STORE_ERROR_MESSAGE
        )
    anchor = (
        _anchor(reference, [stored_chunk(row) for row in rows])
        if is_chunk
        else stored_chunk(rows[0])
        if rows
        else None
    )
    if anchor is None:
        return _unavailable()

    neighbors = await _neighbors(store, relation, anchor, limit, timeout=timeout)
    if neighbors is None:
        return NavigationResult(
            status=NavigationStatus.FAILED, detail=_STORE_ERROR_MESSAGE
        )
    overflow = len(neighbors) > limit
    items = [_navigation_item(stored) for stored in neighbors[:limit]]
    selected, dropped = (
        (items, False) if max_chars is None else _within_budget(items, max_chars)
    )
    truncated_by: list[TruncationReason] = []
    if overflow:
        truncated_by.append(TruncationReason.LIMIT)
    if dropped:
        truncated_by.append(TruncationReason.CHARS)
    return NavigationResult(
        status=NavigationStatus.OK if selected else NavigationStatus.NO_MATCH,
        items=selected,
        truncated=bool(truncated_by),
        truncated_by=truncated_by,
        version_status=version_status_of(anchor),
    )


def _unavailable() -> NavigationResult:
    """Return the result shared by missing ids and ids outside the scope."""
    return NavigationResult(status=NavigationStatus.UNAVAILABLE)


def _anchor_parameters(reference: EvidenceReference) -> dict[str, Any]:
    """Return the parameters of the query that loads the starting chunk rows."""
    parameters: dict[str, Any] = {
        "document_node_id": str(reference.document_node_id),
        "content_hash_prefix": reference.content_hash_prefix,
    }
    if reference.chunk_id is not None:
        parameters["chunk_id"] = str(reference.chunk_id)
    if reference.char_start is not None:
        parameters["char_start"] = reference.char_start
    return parameters


async def _read_rows(
    store: GraphStore,
    statement: str,
    parameters: dict[str, Any],
    document_node_id: UUID,
    *,
    timeout: float | None = None,
) -> list[dict[str, Any]] | None:
    """Run one read, or return None and log the failure."""
    try:
        return await store.execute_read(statement, parameters, timeout=timeout)
    except Exception:
        _LOGGER.exception(
            "Navigation read failed for an id of document %s", document_node_id
        )
        return None


def _anchor(
    reference: EvidenceReference, rows: list[StoredChunk]
) -> StoredChunk | None:
    """Return the chunk that a reference starts from, or None when none is found.

    A chunk reference starts from its own chunk. A span starts from the text chunk
    of one chunk set that covers the first character of the span. A set with an
    open edge is preferred, as in fetch.
    """
    if reference.kind is EvidenceKind.CHUNK:
        chunk_set = choose_chunk_set(rows)
        return chunk_set[0] if chunk_set else None
    start = reference.char_start
    if start is None:
        raise ValueError("a span reference needs char_start")
    chunk_set = choose_chunk_set(
        [row for row in rows if source_range(row.chunk) is not None]
    )
    if chunk_set is None:
        return None
    for row in chunk_set:
        bounds = source_range(row.chunk)
        if bounds is not None and bounds[0] <= start < bounds[1]:
            return row
    return None


def version_status_of(anchor: StoredChunk) -> VersionStatus:
    """Return whether the version of the starting chunk is the current one."""
    if (
        anchor.closed_at is None
        and anchor.current_content_hash == anchor.chunk.content_hash
    ):
        return VersionStatus.LATEST_INGEST
    return VersionStatus.EARLIER_INGEST


async def _neighbors(
    store: GraphStore,
    relation: NavigationRelation,
    anchor: StoredChunk,
    limit: int,
    *,
    timeout: float | None = None,
) -> list[StoredChunk] | None:
    """Return the passage before or after the anchor, one more than limit at most.

    A query that fails gives None.
    """
    rows = await _read_rows(
        store,
        navigation_chunks_query(relation),
        _neighbor_parameters(anchor, limit),
        anchor.chunk.document_node_id,
        timeout=timeout,
    )
    if rows is None:
        return None
    return [stored_chunk(row) for row in rows]


def _neighbor_parameters(anchor: StoredChunk, limit: int) -> dict[str, Any]:
    """Return the parameters of the chunk neighbor query."""
    return {
        "chunk_id": str(anchor.chunk.id),
        "document_node_id": str(anchor.chunk.document_node_id),
        "version_id": anchor.version_id,
        "fetch": limit + 1,
    }


def _navigation_item(stored: StoredChunk) -> NavigationItem:
    """Build the public item for one passage."""
    chunk = stored.chunk
    return NavigationItem(
        evidence_id=encode_evidence_id(chunk_reference(chunk)),
        document_key=stored.document_key,
        heading_path=list(chunk.heading_path),
        kind=chunk.content_kind,
        text=chunk.text,
        location=chunk_location(chunk),
    )


def _within_budget(
    items: list[NavigationItem], max_chars: int
) -> tuple[list[NavigationItem], bool]:
    """Return the whole items that fit in the budget, and whether any was dropped.

    The first item is always kept. An item is never cut: the first later item that
    does not fit is dropped with the items after it.
    """
    selected: list[NavigationItem] = []
    remaining = max_chars
    for item in items:
        if selected and len(item.text) > remaining:
            return selected, True
        selected.append(item)
        remaining -= len(item.text)
    return selected, False
