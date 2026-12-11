"""Fetch the exact text behind evidence ids, limited to the caller's scope."""

import logging
from collections.abc import Sequence
from typing import Any

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.evidence import (
    EvidenceKind,
    EvidenceLocation,
    EvidenceReference,
    FetchOutcome,
    FetchResult,
    FetchStatus,
    VersionStatus,
)
from agrag.cypher.evidence import evidence_chunks_query
from agrag.evidence._shared import (
    ResolvedScope,
    StoredChunk,
    choose_chunk_set,
    chunk_location,
    resolve_document_scope,
    source_range,
    stored_chunk,
    text_range,
)
from agrag.evidence.contract import DEFAULT_FETCH_MAX_CHARS
from agrag.evidence.ids import MalformedEvidenceIdError, decode_evidence_id
from agrag.graphdb.base import GraphStore


_LOGGER = logging.getLogger(__name__)
_STORE_ERROR_MESSAGE = "evidence store error"


async def fetch_evidence(
    store: GraphStore,
    evidence_ids: Sequence[str],
    *,
    scope: frozenset[str],
    max_chars: int | None = None,
    timeout: float | None = None,
) -> FetchResult:
    """Return the text of each evidence id, in the order given.

    A span id returns the text of its range. Fetch reads the chunks of one chunk
    set for the content hash in the id, so the range is never assembled from two
    sets. A range that no chunk covers is cut to the covered part, which is marked
    ``partial``. Text is never padded. An id that names no readable evidence gives
    ``unavailable``. A missing id and an id outside the scope give the same
    outcome. A chunk reference returns the stored text of that chunk.

    Chunks with open version edges and the current content hash report
    ``latest_ingest``. Chunks from closed versions remain fetchable as
    ``earlier_ingest`` while the source is live. Publication date and metadata
    come from the currently stored document record, so they are returned only
    for ``latest_ingest`` outcomes. Soft deletion hides its text.

    Args:
        store: The graph store to read.
        evidence_ids: Evidence ids to fetch.
        scope: Keys of the documents the caller may read. An empty scope makes
            every id unavailable.
        max_chars: The most characters returned for each id. None uses the
            default cap. Must be positive when given. Longer text is cut and
            marked ``truncated``.
        timeout: Server-side transaction timeout in seconds for each store read.
            None uses the server's default.

    Returns:
        One outcome for each id, in the same order. A serving layer may drop
        trailing outcomes to stay within a size limit.

    Raises:
        ValueError: ``max_chars`` is not positive.
    """
    if max_chars is None:
        max_chars = DEFAULT_FETCH_MAX_CHARS
    if max_chars <= 0:
        raise ValueError(f"max_chars must be positive, got {max_chars}")
    if scope:
        try:
            resolved = await resolve_document_scope(store, scope, timeout=timeout)
        except Exception:
            _LOGGER.exception("Evidence fetch document scope read failed")
            return FetchResult(
                outcomes=[
                    FetchOutcome(
                        evidence_id=evidence_id,
                        status=FetchStatus.FAILED,
                        detail=_STORE_ERROR_MESSAGE,
                    )
                    for evidence_id in evidence_ids
                ],
                truncated=False,
            )
    else:
        resolved = ResolvedScope(False, frozenset(), ())
    outcomes = [
        await _fetch_one(store, evidence_id, resolved, max_chars, timeout)
        for evidence_id in evidence_ids
    ]
    return FetchResult(outcomes=outcomes, truncated=False)


async def _fetch_one(
    store: GraphStore,
    evidence_id: str,
    resolved: ResolvedScope,
    max_chars: int,
    timeout: float | None,
) -> FetchOutcome:
    """Fetch one evidence id."""
    try:
        reference = decode_evidence_id(evidence_id)
    except MalformedEvidenceIdError as exc:
        return FetchOutcome(
            evidence_id=evidence_id, status=FetchStatus.MALFORMED, detail=str(exc)
        )
    if not resolved.allows(str(reference.document_node_id)):
        return _unavailable(evidence_id)

    by_chunk = reference.kind is EvidenceKind.CHUNK
    parameters: dict[str, Any] = {
        "document_node_id": str(reference.document_node_id),
        "content_hash_prefix": reference.content_hash_prefix,
    }
    if reference.chunk_id is not None:
        parameters["chunk_id"] = str(reference.chunk_id)
    try:
        rows = await store.execute_read(
            evidence_chunks_query(by_chunk_id=by_chunk), parameters, timeout=timeout
        )
    except Exception:
        _LOGGER.exception(
            "Evidence fetch failed for an id of document %s", reference.document_node_id
        )
        return FetchOutcome(
            evidence_id=evidence_id,
            status=FetchStatus.FAILED,
            detail=_STORE_ERROR_MESSAGE,
        )
    stored = [stored_chunk(row) for row in rows]
    if not stored:
        return _unavailable(evidence_id)
    if by_chunk:
        return _chunk_outcome(evidence_id, reference, stored[0], max_chars)
    return _span_outcome(evidence_id, reference, stored, max_chars)


def _unavailable(evidence_id: str) -> FetchOutcome:
    """Return the outcome shared by missing ids and ids outside the scope."""
    return FetchOutcome(evidence_id=evidence_id, status=FetchStatus.UNAVAILABLE)


def _version_status(stored: StoredChunk, content_hash: str) -> VersionStatus:
    """Return whether a version's full content hash is the document's current one."""
    if stored.closed_at is None and stored.current_content_hash == content_hash:
        return VersionStatus.LATEST_INGEST
    return VersionStatus.EARLIER_INGEST


def _limited(text: str, max_chars: int) -> tuple[str, bool]:
    """Return the text cut to max_chars, and whether it was cut."""
    if len(text) > max_chars:
        return text[:max_chars], True
    return text, False


def _chunk_outcome(
    evidence_id: str,
    reference: EvidenceReference,
    stored: StoredChunk,
    max_chars: int,
) -> FetchOutcome:
    """Return the outcome of a chunk reference."""
    text, cut = _limited(stored.chunk.text, max_chars)
    bounds = text_range(stored.chunk)
    covered = None if bounds is None else (bounds[0], bounds[0] + len(text))
    version_status = _version_status(stored, stored.chunk.content_hash)
    current = version_status is VersionStatus.LATEST_INGEST
    location = chunk_location(stored.chunk)
    if cut:
        # The chunk's lines describe its whole text, which the cut text does not hold.
        location = location.model_copy(update={"line_start": None, "line_end": None})
    return FetchOutcome(
        evidence_id=evidence_id,
        status=FetchStatus.TRUNCATED if cut else FetchStatus.OK,
        text=text,
        reference=reference,
        document_key=stored.document_key,
        title=stored.title,
        published_at=stored.published_at if current else None,
        document_metadata=(stored.document_metadata or {}) if current else {},
        uri=stored.uri,
        source_path=_local_source_path(stored.uri),
        location=location,
        heading_path=list(stored.chunk.heading_path),
        content_hash=stored.chunk.content_hash,
        version_status=version_status,
        observed_activation_sequence=stored.activation_sequence,
        covered_range=covered,
    )


def _span_outcome(
    evidence_id: str,
    reference: EvidenceReference,
    stored: list[StoredChunk],
    max_chars: int,
) -> FetchOutcome:
    """Return the outcome of a span reference, joined from one chunk set."""
    # A 16-character prefix can match two versions. Their chunks cannot be joined
    # safely, so the id is treated as naming nothing readable.
    if len({row.chunk.content_hash for row in stored}) > 1:
        return _unavailable(evidence_id)
    chunk_set = choose_chunk_set(
        [row for row in stored if source_range(row.chunk) is not None]
    )
    if chunk_set is None:
        return _unavailable(evidence_id)
    start = reference.char_start
    end = reference.char_end
    if start is None or end is None:
        raise ValueError("a span reference needs char_start and char_end")

    parts: list[str] = []
    covered_start: int | None = None
    covered_locations: list[EvidenceLocation] = []
    covered_heading: list[str] = []
    lines_exact = True
    cursor = start
    for row in sorted(chunk_set, key=lambda row: _source_bounds(row.chunk)[0]):
        if cursor >= end:
            break
        chunk_start, chunk_end = _source_bounds(row.chunk)
        if chunk_end <= cursor or chunk_start >= end:
            continue
        if covered_start is None:
            # Text before the first covered chunk is skipped, never padded.
            cursor = max(cursor, chunk_start)
            covered_start = cursor
            covered_heading = list(row.chunk.heading_path)
        elif chunk_start > cursor:
            # A gap ends the covered part.
            break
        covered_locations.append(chunk_location(row.chunk))
        stop = min(end, chunk_end)
        lines_exact = lines_exact and cursor == chunk_start and stop == chunk_end
        body = row.chunk.body_text
        parts.append(body[cursor - chunk_start : stop - chunk_start])
        cursor = stop

    if covered_start is None:
        return _unavailable(evidence_id)
    text, cut = _limited("".join(parts), max_chars)
    partial = (covered_start, cursor) != (start, end)
    # Lines are reported only when the returned text holds every covered chunk
    # in full, so the range never names lines that the quote does not contain.
    known_starts = [
        loc.line_start for loc in covered_locations if loc.line_start is not None
    ]
    known_ends = [loc.line_end for loc in covered_locations if loc.line_end is not None]
    lines_known = (
        lines_exact
        and not cut
        and len(known_starts) == len(known_ends) == len(covered_locations)
    )
    first = chunk_set[0]
    version_status = _version_status(first, first.chunk.content_hash)
    current = version_status is VersionStatus.LATEST_INGEST
    if cut:
        status = FetchStatus.TRUNCATED
    elif partial:
        status = FetchStatus.PARTIAL
    else:
        status = FetchStatus.OK
    return FetchOutcome(
        evidence_id=evidence_id,
        status=status,
        text=text,
        reference=reference,
        document_key=first.document_key,
        title=first.title,
        published_at=first.published_at if current else None,
        document_metadata=(first.document_metadata or {}) if current else {},
        uri=first.uri,
        source_path=_local_source_path(first.uri),
        location=EvidenceLocation(
            char_start=covered_start,
            char_end=covered_start + len(text),
            line_start=min(known_starts) if lines_known else None,
            line_end=max(known_ends) if lines_known else None,
        ),
        heading_path=covered_heading,
        content_hash=first.chunk.content_hash,
        version_status=version_status,
        observed_activation_sequence=first.activation_sequence,
        covered_range=(covered_start, covered_start + len(text)),
        partial=partial,
    )


def _source_bounds(chunk: Chunk) -> tuple[int, int]:
    """Return the offsets of a chunk whose body text is exactly its range."""
    bounds = source_range(chunk)
    if bounds is None:
        raise ValueError("only chunks with an exact source range have offsets")
    return bounds


def _local_source_path(uri: str | None) -> str | None:
    """Return a stored local path, excluding URI schemes used by other sources."""
    if not uri or "://" in uri:
        return None
    return uri
