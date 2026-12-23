"""Helpers shared by search, fetch, navigation and citation checks."""

import asyncio
import json
import re
from collections import defaultdict
from collections.abc import Callable, Coroutine, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, TypeVar

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.document import Document
from agrag.common.data_models.evidence import (
    CONTENT_HASH_PREFIX_LENGTH,
    EvidenceKind,
    EvidenceLocation,
    EvidenceReference,
    IndexState,
)
from agrag.common.data_models.index_record import INDEX_STATE_ONLINE, IndexInfo
from agrag.common.data_models.provenance import PageProvenance, TextProvenance
from agrag.common.data_models.scope import parse_document_scope
from agrag.common.data_models.vector_record import VectorKind
from agrag.cypher.documents import document_scope_query
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.vectordb.base import VectorStore


EMBEDDING_MISMATCH_MESSAGE = (
    "the query embedding model does not match the stored vectors; set the same "
    "EMBEDDING_* settings that ingestion used or use lexical mode"
)

_T = TypeVar("_T")


async def run_with_timeout(
    factory: Callable[[], Coroutine[Any, Any, _T]], timeout: float | None
) -> _T:
    """Run one external store call, cutting the wait off at the timeout.

    External vector stores have no server-side timeout, so the wait itself is
    bounded here. A timeout raises ``TimeoutError``, which the caller treats as
    a failure of the leg that made the call.

    Args:
        factory: Builds the call to run. It is invoked inside the timeout, so a
            timed-out call is never started twice.
        timeout: The most seconds the call may take. None runs without a
            wrapper timeout.

    Returns:
        Whatever the call returns.
    """
    if timeout is None:
        return await factory()
    async with asyncio.timeout(timeout):
        return await factory()


async def embedding_matches(
    embedder: Embedder,
    *,
    indexes: Sequence[IndexInfo],
    index_name: str,
    vector_store: VectorStore | None,
    kind: VectorKind,
    timeout: float | None = None,
) -> bool:
    """Return whether the query embedder matches the dimension of stored vectors.

    Equal dimensions do not establish that the embedding models are the same;
    they only catch the common mismatch of changed ``EMBEDDING_*`` settings. A
    missing index or collection reports a match, so readiness reporting still
    names it.

    Args:
        embedder: Embeds queries for the semantic leg.
        indexes: The graph indexes, as returned by one ``store.list_indexes``
            call shared with ``indexes_ready``.
        index_name: The name of the graph vector index to compare against. Only
            read when ``vector_store`` is None.
        vector_store: The external vector store, or None for graph-native
            search.
        kind: The external collection to compare against.
        timeout: The most seconds a collection read may take. None runs
            without a wrapper timeout.

    Returns:
        True when the dimensions match, or when no stored vectors were found.

    Raises:
        Exception: The embedder could not report its dimensions, or the
            external collection could not be read. The caller treats this as a
            failed leg.
    """
    if vector_store is not None:
        info = await run_with_timeout(
            lambda: vector_store.collection_info(kind, exact_count=False), timeout
        )
        if info is None:
            return True
        stored_dimensions = info.dimensions
    else:
        matching_index = next(
            (index for index in indexes if index.name == index_name), None
        )
        if matching_index is None:
            return True
        stored_dimensions = matching_index.dimensions
    return stored_dimensions == await embedder.dimensions()


@dataclass(frozen=True)
class ResolvedScope:
    """The documents a scope allows, and the entries that matched none.

    Attributes:
        all_documents: True when the scope selects every document.
        node_ids: Document node ids the scope allows. Empty when all documents
            are allowed.
        unmatched: Scope entries that matched no stored document, in a stable
            order. It is empty when all documents are allowed.
    """

    all_documents: bool
    node_ids: frozenset[str]
    unmatched: tuple[str, ...]

    def allows(self, document_node_id: str) -> bool:
        """Return whether a document node id is in scope."""
        return self.all_documents or document_node_id in self.node_ids


async def resolve_document_scope(
    store: GraphStore, scope: Iterable[str], *, timeout: float | None = None
) -> ResolvedScope:
    """Resolve a document scope against the stored documents.

    An ``*`` entry resolves without a store read. Otherwise exact keys are
    converted to document node ids and folder prefixes are matched against
    stored document keys. A key or prefix that matches no document is reported
    in ``unmatched`` so a caller can tell a wrong key from an empty result.

    Args:
        store: The graph store holding the documents.
        scope: Document keys, folder prefixes or ``*``.
        timeout: Server-side transaction timeout in seconds. None uses the
            server's default.

    Returns:
        The resolved scope.
    """
    parsed = parse_document_scope(scope)
    if parsed.all_documents:
        return ResolvedScope(True, frozenset(), ())
    exact_ids = {
        str(Document.node_id_for(document_key=key)): key for key in sorted(parsed.keys)
    }
    rows = await store.execute_read(
        document_scope_query(),
        {"exact_ids": sorted(exact_ids), "prefixes": sorted(parsed.prefixes)},
        timeout=timeout,
    )
    node_ids = frozenset(str(row["id"]) for row in rows)
    document_keys = [str(row["key"]) for row in rows]
    unmatched = [
        document_key
        for node_id, document_key in exact_ids.items()
        if node_id not in node_ids
    ]
    unmatched.extend(
        prefix
        for prefix in sorted(parsed.prefixes)
        if not any(key.startswith(prefix) for key in document_keys)
    )
    return ResolvedScope(False, node_ids, tuple(unmatched))


def chunk_from_row(properties: Mapping[str, Any]) -> Chunk:
    """Build a Chunk from the properties of a stored Chunk node.

    Null properties are dropped, because the writer omits empty optional fields.

    A row of a query that leaves the text out gives a chunk whose text is filler of
    the stored size. Its ids and offsets are right, and its words must not be used.

    Args:
        properties: The node properties, including the ``id`` property.

    Returns:
        The validated chunk.
    """
    data = {key: value for key, value in properties.items() if value is not None}
    if "text_size" in data:
        data["text"] = "." * data.pop("text_size")
        filler = "." if data.pop("body_ends_text") else "?"
        data["body_text"] = filler * data.pop("body_size")
    return Chunk.from_node(data)


def text_offsets(chunk: Chunk) -> tuple[int, int] | None:
    """Return the stored text offsets of a chunk, or None without text offsets.

    The offsets are the provenance as written. They do not show that the chunk
    text equals the document text at those offsets. Use ``text_range`` for that.

    Args:
        chunk: The chunk.

    Returns:
        ``(char_start, char_end)`` for text provenance, else None.
    """
    if isinstance(chunk.provenance, TextProvenance):
        return chunk.provenance.char_start, chunk.provenance.char_end
    return None


def text_range(chunk: Chunk) -> tuple[int, int] | None:
    """Return the offsets of a chunk whose text is exactly the range it names.

    A chunk under a heading holds the heading line in its text, but its offsets
    cover only the body. Its display text cannot be sliced from the document by
    those offsets, so this helper reports no range. Span reads use
    ``source_range`` for the body text instead. The lengths must match, because
    the document text is not stored and the length is the only check that needs
    no document.

    Args:
        chunk: The chunk.

    Returns:
        ``(char_start, char_end)`` when the chunk text length equals the range
        length, else None.
    """
    bounds = text_offsets(chunk)
    if bounds is None or bounds[1] - bounds[0] != len(chunk.text):
        return None
    return bounds


def source_range(chunk: Chunk) -> tuple[int, int] | None:
    """Return the offsets of a chunk whose body text is exactly its range.

    A chunk with inline headings holds display text longer than its offsets. Its
    ``body_text`` still matches the source, so span reads can slice the body and
    leave the headings in ``heading_path``. Chunks without inline headings give
    the same range as ``text_range``.

    Args:
        chunk: The chunk.

    Returns:
        ``(char_start, char_end)`` when the body text length equals the range
        length, else None.
    """
    bounds = text_offsets(chunk)
    if bounds is None or bounds[1] - bounds[0] != len(chunk.body_text):
        return None
    return bounds


def chunk_reference(chunk: Chunk) -> EvidenceReference:
    """Return the reference a search hit uses for a chunk.

    A chunk whose text is exactly its text range gives a span over that range. Any
    other chunk, including a chunk under a heading, gives a chunk reference. Both
    forms name the same passage whichever search leg found it, so the hit has one
    evidence id.

    Args:
        chunk: The chunk.

    Returns:
        A span reference for a non-empty text range, else a chunk reference.
    """
    prefix = chunk.content_hash[:CONTENT_HASH_PREFIX_LENGTH]
    bounds = text_range(chunk)
    if bounds is not None and bounds[0] < bounds[1]:
        return EvidenceReference(
            kind=EvidenceKind.SPAN,
            document_node_id=chunk.document_node_id,
            content_hash_prefix=prefix,
            char_start=bounds[0],
            char_end=bounds[1],
        )
    return EvidenceReference(
        kind=EvidenceKind.CHUNK,
        document_node_id=chunk.document_node_id,
        content_hash_prefix=prefix,
        chunk_id=chunk.id,
    )


@dataclass(frozen=True)
class StoredChunk:
    """One chunk row of a document version, as the evidence queries return it.

    Attributes:
        chunk: The chunk.
        version_id: The id of the version the chunk belongs to, from its open or
            closed ``HAS_PART`` edge.
        closed_at: The time the ``HAS_PART`` edge closed, or None while it is open.
        document_key: The key of the document.
        title: Stored document title, when projected by the query.
        uri: Stored source URI, when projected by the query.
        current_content_hash: The full content hash of the current version, or None
            after the source has been deleted.
    """

    chunk: Chunk
    version_id: str | None
    closed_at: str | None
    document_key: str
    current_content_hash: str | None
    activation_sequence: int | None = None
    title: str | None = None
    uri: str | None = None
    published_at: date | None = None
    document_metadata: dict[str, str] | None = None


def stored_chunk(row: Mapping[str, Any]) -> StoredChunk:
    """Build a stored chunk from one row of an evidence query.

    Args:
        row: A row with the ``chunk``, ``version_id``, ``closed_at``,
            ``document_key`` and ``current_content_hash`` columns.

    Returns:
        The stored chunk.
    """
    return StoredChunk(
        chunk=chunk_from_row(row["chunk"]),
        version_id=row["version_id"],
        closed_at=row["closed_at"],
        document_key=row["document_key"],
        current_content_hash=row["current_content_hash"],
        activation_sequence=row.get("activation_sequence"),
        title=row.get("title"),
        uri=row.get("uri"),
        published_at=(
            date.fromisoformat(row["published_at"]) if row.get("published_at") else None
        ),
        document_metadata=json.loads(row["document_metadata"])
        if row.get("document_metadata")
        else {},
    )


def chunk_location(chunk: Chunk) -> EvidenceLocation:
    """Return where a chunk sits in its source.

    Args:
        chunk: The chunk.

    Returns:
        The stored offsets of a text chunk, the pages of a page chunk, or an empty
        location for any other chunk.
    """
    bounds = text_offsets(chunk)
    provenance = chunk.provenance
    location = EvidenceLocation(
        char_start=bounds[0] if bounds is not None else None,
        char_end=bounds[1] if bounds is not None else None,
    )
    if isinstance(provenance, (TextProvenance, PageProvenance)):
        location.line_start = provenance.line_start
        location.line_end = provenance.line_end
    if isinstance(provenance, PageProvenance):
        location.page_numbers = [span.page_no for span in provenance.page_spans]
    return location


def choose_chunk_set(rows: Sequence[StoredChunk]) -> list[StoredChunk] | None:
    """Return the rows of one chunk set, preferring a set with an open edge.

    A chunk set is the chunks written by one ``(version_id, chunker_hash)`` pair.
    A set with an open edge wins. Otherwise the set closed most recently wins.

    Args:
        rows: Rows of chunks of one content hash. The caller filters the rows it
            needs.

    Returns:
        The rows of the chosen set, or None when ``rows`` is empty.
    """
    sets: dict[tuple[str | None, str | None], list[StoredChunk]] = defaultdict(list)
    for row in rows:
        sets[(row.version_id, row.chunk.chunker_hash)].append(row)
    if not sets:
        return None

    def recency(members: list[StoredChunk]) -> tuple[bool, str]:
        is_open = any(row.closed_at is None for row in members)
        latest_close = max((row.closed_at or "" for row in members), default="")
        return is_open, latest_close

    return max(sets.values(), key=recency)


def lucene_terms(query: str) -> str:
    """Return the query as plain terms that Lucene cannot read as operators.

    Only word characters survive, so no operator, field name, quote or escape
    reaches the parser. Words are lowercased, so ``AND`` and ``NOT`` are not
    operators in any case.

    Args:
        query: The query text as the caller wrote it.

    Returns:
        The words of the query joined by spaces. Empty when no word is present.
    """
    return " ".join(re.findall(r"\w+", query.lower()))


@dataclass(frozen=True)
class IndexSpec:
    """The type, label and properties a search leg's index must cover.

    Attributes:
        index_type: ``FULLTEXT`` or ``VECTOR``, as Neo4j reports it.
        label: The node label the index covers.
        properties: The indexed properties, in the order the search call uses them.
    """

    index_type: str
    label: str
    properties: tuple[str, ...]


async def indexes_ready(
    store: GraphStore,
    specs: Sequence[IndexSpec],
    *,
    timeout: float | None = None,
    indexes: Sequence[IndexInfo] | None = None,
) -> IndexState:
    """Return READY when every spec is covered by an ONLINE index.

    Some stores search by label and property rather than by index name. Require
    the exact name when the search call supplies one.

    Args:
        store: The graph store to ask.
        specs: The indexes that a call needs.
        timeout: Server-side transaction timeout in seconds. None uses the
            server's default.
        indexes: The graph indexes, as returned by one ``store.list_indexes``
            call. None reads them from the store.

    Returns:
        ``IndexState.READY`` or ``IndexState.NOT_READY``.
    """
    if indexes is None:
        indexes = await store.list_indexes(timeout=timeout)
    for spec in specs:
        search_call = (
            await store.fulltext_search_call(
                label=spec.label, properties=list(spec.properties)
            )
            if spec.index_type == "FULLTEXT"
            else await store.vector_search_call(
                label=spec.label, vector_property=spec.properties[0]
            )
        )
        expected_name = search_call.params.get("index")
        if isinstance(expected_name, str):
            ready = any(
                index.state == INDEX_STATE_ONLINE
                and index.type == spec.index_type
                and index.labels == [spec.label]
                and index.properties == list(spec.properties)
                and index.name == expected_name
                for index in indexes
            )
        else:
            ready = all(
                any(
                    index.state == INDEX_STATE_ONLINE
                    and index.type == spec.index_type
                    and index.labels == [spec.label]
                    and prop in index.properties
                    for index in indexes
                )
                for prop in spec.properties
            )
        if not ready:
            return IndexState.NOT_READY
    return IndexState.READY


async def stores_ready(
    vector_store: VectorStore | None,
    kinds: Sequence[VectorKind],
    *,
    timeout: float | None = None,
) -> IndexState:
    """Return READY when each external vector collection exists.

    Args:
        vector_store: External store for semantic search, or None when vector
            readiness is covered by graph indexes.
        kinds: Collections required by the requested search legs.
        timeout: The most seconds a collection read may take. None runs
            without a wrapper timeout.

    Returns:
        ``IndexState.READY`` or ``IndexState.NOT_READY``.
    """
    if vector_store is None:
        return IndexState.READY
    for kind in kinds:
        info = await run_with_timeout(
            lambda kind=kind: vector_store.collection_info(kind, exact_count=False),
            timeout,
        )
        if info is None:
            return IndexState.NOT_READY
    return IndexState.READY
