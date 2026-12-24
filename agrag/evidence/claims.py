"""Read claims with their participants and the sources of their sentences.

A claim is a statement a passage makes about entities, and it is visible exactly
when its passage is. Each read takes a resolved document scope. A claim names only
the entities that a passage in scope mentions, and cites the runs of its own
sentences in the document text when the offsets can be checked against it.
"""

import math
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.claim import (
    ClaimParticipant,
    ClaimRecord,
    ClaimSource,
)
from agrag.common.data_models.evidence import (
    CONTENT_HASH_PREFIX_LENGTH,
    EvidenceKind,
    EvidenceReference,
)
from agrag.common.data_models.extraction import ClaimModality, ClaimPolarity
from agrag.cypher.claims import (
    claims_about_entities_query,
    claims_by_id_query,
    claims_of_chunks_query,
    visible_claims_query,
)
from agrag.evidence._shared import (
    ResolvedScope,
    chunk_from_row,
    chunk_reference,
    source_range,
)
from agrag.evidence.entities import VisibleGroup, visible_groups
from agrag.evidence.ids import encode_evidence_id
from agrag.graphdb.base import GraphStore
from agrag.schema.stored import require_stored_schema


_EVERY_CLAIM = 2**31 - 1


@dataclass(frozen=True)
class _Candidate:
    """One claim row as a search leg returned it."""

    claim_id: str
    text: str
    polarity: ClaimPolarity
    modality: ClaimModality
    spans: list[tuple[int, int]]
    chunk: Chunk
    document_key: str
    version_id: str | None
    title: str
    entity_ids: list[str]
    holder_id: str | None
    embedding: list[float] | None
    words_end: dict[int, int] | None
    """Where the words before each cited span end, for a chunk loaded without text."""

    def blank(self, start: int, end: int) -> bool:
        """Return whether the passage has no words from ``start`` to a cited span."""
        if self.words_end is not None:
            return self.words_end[end] <= start
        return not self.chunk.text[start:end].strip()


def _candidate(row: Mapping[str, Any]) -> _Candidate:
    """Build a candidate from one claim row."""
    embedding = row.get("embedding")
    words_end = row.get("words_end")
    return _Candidate(
        claim_id=str(row["claim_id"]),
        text=row["text"],
        polarity=row["polarity"],
        modality=row["modality"],
        spans=list(zip(row["span_starts"], row["span_ends"], strict=True)),
        chunk=chunk_from_row(row["chunk"]),
        document_key=row["document_key"],
        version_id=row["version_id"],
        title=row["title"] or "",
        entity_ids=list(row["entity_ids"]),
        holder_id=row["holder_id"],
        embedding=list(embedding) if embedding is not None else None,
        words_end=None
        if words_end is None
        else dict(zip(row["span_starts"], words_end, strict=True)),
    )


async def _shown_entities(
    store: GraphStore,
    items: Sequence[_Candidate],
    resolved: ResolvedScope,
    *,
    timeout: float | None,
) -> dict[str, VisibleGroup]:
    """Return the visible group of each entity that the claims link, by stored id."""
    linked = {entity_id for item in items for entity_id in item.entity_ids}
    linked |= {item.holder_id for item in items if item.holder_id}
    if not linked:
        return {}
    schema = await require_stored_schema(store, timeout=timeout)
    return await visible_groups(
        store,
        sorted(linked),
        resolved,
        1,
        schema=schema,
        current_only=True,
        timeout=timeout,
    )


async def _records(
    store: GraphStore,
    items: Sequence[_Candidate],
    resolved: ResolvedScope,
    *,
    timeout: float | None,
) -> list[ClaimRecord]:
    """Build the public records of some claims, in order."""
    shown = await _shown_entities(store, items, resolved, timeout=timeout)
    return [_record(item, shown) for item in items]


ClaimChoice = Literal["id", "about", "holder", "passage"]


async def read_claims(
    store: GraphStore,
    choice: ClaimChoice,
    ids: Collection[str],
    resolved: ResolvedScope,
    *,
    shown: Callable[[Collection[str]], Awaitable[Mapping[str, VisibleGroup]]],
    timeout: float | None = None,
) -> list[ClaimRecord]:
    """Return the visible claims that some ids choose, without loading passage text.

    Args:
        store: The graph store to read.
        choice: What ``ids`` holds: claims, entities that the claims are about,
            entities that hold them, or the chunks that own them.
        ids: The ids to look up.
        resolved: The document scope the owning passages must belong to.
        shown: Returns the visible groups of some stored entity ids.
        timeout: Timeout in seconds for the store read.

    Returns:
        The claims, ordered by id. None are left out.
    """
    parameters: dict[str, Any] = {
        "scope_ids": sorted(resolved.node_ids),
        "all_documents": resolved.all_documents,
    }
    if choice == "id":
        query, name = claims_by_id_query(bodies=False), "claim_ids"
    elif choice == "passage":
        query, name = claims_of_chunks_query(), "chunk_ids"
    else:
        query, name = (
            claims_about_entities_query(role=choice, bodies=False),
            "entity_ids",
        )
        parameters["limit"] = _EVERY_CLAIM
    parameters[name] = sorted(ids)
    rows = await store.execute_read(query, parameters, timeout=timeout)
    items = [_candidate(row) for row in rows]
    linked = {i for item in items for i in (*item.entity_ids, item.holder_id) if i}
    visible = await shown(linked) if linked else {}
    return [_record(item, visible) for item in items]


def _record(item: _Candidate, shown: Mapping[str, VisibleGroup]) -> ClaimRecord:
    """Build the public record of one claim, without the ids that may not show."""
    linked_as: dict[Literal["about", "holder"], list[str]] = {
        "about": item.entity_ids,
        "holder": [item.holder_id] if item.holder_id else [],
    }
    linked = sorted({i for ids in linked_as.values() for i in ids if i in shown})
    return ClaimRecord(
        claim_id=item.claim_id,
        text=item.text,
        polarity=item.polarity,
        modality=item.modality,
        document_key=item.document_key,
        version_id=item.version_id,
        title=item.title,
        chunk_evidence_id=encode_evidence_id(chunk_reference(item.chunk)),
        sources=_sources(item),
        entity_ids=sorted(i for i in item.entity_ids if i in shown),
        holder_id=item.holder_id if item.holder_id in shown else None,
        participants=[
            ClaimParticipant(
                stored_id=stored_id,
                entity_id=shown[stored_id].entity_id,
                name=shown[stored_id].name,
                label=shown[stored_id].label,
                roles=[role for role, ids in linked_as.items() if stored_id in ids],
            )
            for stored_id in linked
        ],
    )


async def read_visible_claims(
    store: GraphStore, resolved: ResolvedScope, *, timeout: float | None = None
) -> list[tuple[ClaimRecord, list[float] | None]]:
    """Return every visible claim in scope with its stored vector, ordered by id.

    Args:
        store: The graph store to read.
        resolved: The document scope the owning passages must belong to.
        timeout: Timeout in seconds for the store read.

    Returns:
        Each claim and its vector, or None when the graph stores none for it.
    """
    rows = await store.execute_read(
        visible_claims_query(),
        {
            "scope_ids": sorted(resolved.node_ids),
            "all_documents": resolved.all_documents,
        },
        timeout=timeout,
    )
    items = [_candidate(row) for row in rows]
    records = await _records(store, items, resolved, timeout=timeout)
    return [
        (record, item.embedding) for record, item in zip(records, items, strict=True)
    ]


async def read_claim_sentences(
    store: GraphStore,
    claim_id: str,
    resolved: ResolvedScope,
    *,
    timeout: float | None = None,
) -> tuple[ClaimRecord, list[str]] | None:
    """Return one visible claim with the text of each of its sources, in order.

    Args:
        store: The graph store to read.
        claim_id: The id of the claim.
        resolved: The document scope the owning passage must belong to.
        timeout: Timeout in seconds for the store read.

    Returns:
        The claim and one text for each entry of its ``sources``, or None when the
        claim is missing or not visible in scope.
    """
    rows = await store.execute_read(
        claims_by_id_query(),
        {
            "claim_ids": [claim_id],
            "scope_ids": sorted(resolved.node_ids),
            "all_documents": resolved.all_documents,
        },
        timeout=timeout,
    )
    if not rows:
        return None
    item = _candidate(rows[0])
    [record] = await _records(store, [item], resolved, timeout=timeout)
    text = item.chunk.text
    return record, [text[a:b] for a, b in _merge_runs(item)]


async def read_linked_claims(
    store: GraphStore,
    entity_ids: Sequence[str],
    resolved: ResolvedScope,
    *,
    role: Literal["about", "holder"] = "about",
    timeout: float | None = None,
) -> list[ClaimRecord]:
    """Return every visible claim that links one of the entities, ordered by id.

    Args:
        store: The graph store to read.
        entity_ids: The stored entity ids. Pass every member of a matched group.
        resolved: The document scope the owning passages must belong to.
        role: ``about`` for the claims about the entities, ``holder`` for the claims
            that the entities hold.
        timeout: Timeout in seconds for the store read.

    Returns:
        The claims. None are left out.
    """
    rows = await store.execute_read(
        claims_about_entities_query(role=role),
        {
            "entity_ids": list(entity_ids),
            "limit": _EVERY_CLAIM,
            "scope_ids": sorted(resolved.node_ids),
            "all_documents": resolved.all_documents,
        },
        timeout=timeout,
    )
    items = [_candidate(row) for row in rows]
    return await _records(store, items, resolved, timeout=timeout)


def _sources(item: _Candidate) -> list[ClaimSource]:
    """Return one source per contiguous run of the claim's cited sentences."""
    chunk = item.chunk
    return [passage_source(start, end, chunk) for start, end in _merge_runs(item)]


def _merge_runs(item: _Candidate) -> list[tuple[int, int]]:
    """Join the cited spans whose gap in the chunk text is only whitespace."""
    runs: list[tuple[int, int]] = []
    for start, end in sorted(item.spans):
        if runs and item.blank(runs[-1][1], start):
            runs[-1] = (runs[-1][0], max(runs[-1][1], end))
        else:
            runs.append((start, end))
    return runs


def passage_source(start: int, end: int, chunk: Chunk) -> ClaimSource:
    """Return the span id of a run, or the chunk id when offsets cannot be checked."""
    prefix_length = len(chunk.text) - len(chunk.body_text)
    bounds = source_range(chunk)
    if (
        bounds is None
        or not chunk.text.endswith(chunk.body_text)
        or start < prefix_length
        or end > len(chunk.text)
        or end <= start
    ):
        reference = EvidenceReference(
            kind=EvidenceKind.CHUNK,
            document_node_id=chunk.document_node_id,
            content_hash_prefix=chunk.content_hash[:CONTENT_HASH_PREFIX_LENGTH],
            chunk_id=chunk.id,
        )
        return ClaimSource(evidence_id=encode_evidence_id(reference), exact=False)
    reference = EvidenceReference(
        kind=EvidenceKind.SPAN,
        document_node_id=chunk.document_node_id,
        content_hash_prefix=chunk.content_hash[:CONTENT_HASH_PREFIX_LENGTH],
        char_start=bounds[0] + start - prefix_length,
        char_end=bounds[0] + end - prefix_length,
    )
    return ClaimSource(evidence_id=encode_evidence_id(reference), exact=True)


def cosine(left: Sequence[float], right: Sequence[float]) -> float:
    """Return the cosine similarity of two vectors, or 0.0 for a zero vector."""
    dot = sum(a * b for a, b in zip(left, right, strict=True))
    norm = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return dot / norm if norm else 0.0
