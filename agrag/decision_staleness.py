"""Compute how far the cited passages of decision supports have drifted.

Staleness is computed when a decision is read and is never stored. Each read
batches its documents into one state query and, for documents that changed, one
chunk query, whatever the number of supports.
"""

from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from difflib import SequenceMatcher

from agrag.common.data_models.decision import (
    Decision,
    DocumentSupport,
    DocumentSupportStaleness,
    SupportStaleness,
)
from agrag.common.data_models.evidence import (
    EvidenceKind,
    EvidenceReference,
    FetchStatus,
)
from agrag.common.data_models.scope import DocumentScope
from agrag.cypher.decisions_read import (
    document_staleness_chunks_query,
    document_staleness_state_query,
)
from agrag.evidence._shared import StoredChunk, source_range, stored_chunk
from agrag.evidence.contract import SNIPPET_CHARS
from agrag.evidence.fetch import _span_outcome
from agrag.graphdb.base import GraphStore


CHANGED_PASSAGE_UNCHANGED_LABEL = "document changed, cited passage unchanged"
PASSAGE_CHANGED_LABEL = "cited passage changed"
SECTION_NOT_FOUND_LABEL = (
    "cited passage changed; section not found in the current document"
)


@dataclass(frozen=True)
class _DocumentState:
    """The stored state of a cited document.

    Attributes:
        current_content_hash: The full hash of the current version, or None
            after a delete.
        activation_sequence: The activation sequence of the current version.
        header_changed_at: When header values last changed, or None.
        has_open_chunk: Whether the document has a committed open chunk.
    """

    current_content_hash: str | None
    activation_sequence: int | None
    header_changed_at: datetime | None
    has_open_chunk: bool


@dataclass(frozen=True)
class _Candidate:
    """A current document support that needs a staleness value.

    Attributes:
        decision_index: The position of the decision in the read result.
        support_index: The position of the support in its decision.
        support: The stored document support.
        baseline: The time after which a header change counts, which is the
            review time of the support or the creation time of the decision.
    """

    decision_index: int
    support_index: int
    support: DocumentSupport
    baseline: datetime


def _in_scope(scope: DocumentScope | None, document_key: str) -> bool:
    """Return whether a document key is visible under the scope.

    Mirrors the visibility rule of decision reads: an exact key or a folder
    prefix matches, and a null scope allows every document.
    """
    if scope is None or scope.all_documents:
        return True
    return document_key in scope.keys or any(
        document_key.startswith(prefix) for prefix in scope.prefixes
    )


def _header_changed(state: _DocumentState, baseline: datetime) -> bool:
    """Return whether a header value changed after the baseline time."""
    return state.header_changed_at is not None and state.header_changed_at > baseline


def _settled_staleness(
    candidate: _Candidate, state: _DocumentState | None
) -> DocumentSupportStaleness | None:
    """Return the staleness that needs no text comparison, or None.

    Returns None when the cited version may differ from the current one, so the
    passage text decides the result.
    """
    support = candidate.support
    if state is None or state.current_content_hash is None or not state.has_open_chunk:
        return DocumentSupportStaleness(status=SupportStaleness.SOURCE_REMOVED)
    if support.recorded_activation_sequence is not None:
        same_version = state.activation_sequence == support.recorded_activation_sequence
    else:
        same_version = state.current_content_hash == support.content_hash
    if same_version and not _header_changed(state, candidate.baseline):
        return DocumentSupportStaleness(status=SupportStaleness.CURRENT)
    return None


def _passage_text(support: DocumentSupport, row: StoredChunk) -> str:
    """Return the text a support reads from a current chunk."""
    if support.reference_kind is EvidenceKind.CHUNK:
        return row.chunk.text
    return row.chunk.body_text


def _cited_passage(
    support: DocumentSupport, cited: list[StoredChunk]
) -> tuple[str, list[str]] | None:
    """Return the cited text and its heading path, or None when unreadable.

    A chunk reference reads the chunk text that fetch returns, including any
    inline headings. A span reference is built from the body text of the chunks
    of the cited version the same way fetch builds it.
    """
    if support.reference_kind is EvidenceKind.CHUNK:
        for row in cited:
            if row.chunk.id == support.chunk_id:
                return _passage_text(support, row), list(row.chunk.heading_path)
        return None
    if support.char_start is None or support.char_end is None:
        raise ValueError("a span support needs char_start and char_end")
    reference = EvidenceReference(
        kind=EvidenceKind.SPAN,
        document_node_id=support.document_node_id,
        content_hash_prefix=support.content_hash_prefix,
        char_start=support.char_start,
        char_end=support.char_end,
    )
    outcome = _span_outcome(
        support.evidence_id,
        reference,
        cited,
        max_chars=support.char_end - support.char_start,
    )
    if outcome.status is not FetchStatus.OK or outcome.text is None:
        return None
    return outcome.text, list(outcome.heading_path)


def _passage_unchanged(
    support: DocumentSupport, old_text: str, current: Sequence[StoredChunk]
) -> bool:
    """Return whether a current passage still holds the cited text.

    A chunk reference needs a current chunk with the same text. A span may
    cross overlapping or adjacent chunks with contiguous source offsets.
    """
    if support.reference_kind is EvidenceKind.CHUNK:
        return any(_passage_text(support, row) == old_text for row in current)
    if any(old_text in row.chunk.body_text for row in current):
        return True
    ranged = sorted(
        (bounds, row.chunk.body_text)
        for row in current
        if (bounds := source_range(row.chunk)) is not None
    )
    tail = ""
    covered_end = -1
    for (start, end), body in ranged:
        if start > covered_end:
            tail = ""
            covered_end = start
        if end <= covered_end:
            continue
        text = tail + body[covered_end - start :]
        if old_text in text:
            return True
        tail = text[-len(old_text) :]
        covered_end = end
    return False


def _snippet(text: str | None) -> str | None:
    """Cut a passage to the snippet length used by evidence search."""
    return None if text is None else text[:SNIPPET_CHARS]


def _text_staleness(
    support: DocumentSupport, chunks: Sequence[StoredChunk]
) -> DocumentSupportStaleness:
    """Compare the cited passage with the current chunks of its document."""
    cited = [row for row in chunks if row.chunk.content_hash == support.content_hash]
    current = sorted(
        (row for row in chunks if row.closed_at is None),
        key=lambda row: row.chunk.index,
    )
    passage = _cited_passage(support, cited)
    if passage is None:
        return DocumentSupportStaleness(
            status=SupportStaleness.PASSAGE_CHANGED, label=PASSAGE_CHANGED_LABEL
        )
    old_text, heading_path = passage
    if _passage_unchanged(support, old_text, current):
        return DocumentSupportStaleness(
            status=SupportStaleness.DOCUMENT_CHANGED_PASSAGE_UNCHANGED,
            label=CHANGED_PASSAGE_UNCHANGED_LABEL,
        )
    same_section = [
        row for row in current if list(row.chunk.heading_path) == heading_path
    ]
    if not same_section:
        return DocumentSupportStaleness(
            status=SupportStaleness.PASSAGE_CHANGED,
            label=SECTION_NOT_FOUND_LABEL,
            old_text=_snippet(old_text),
        )
    best = max(
        same_section,
        key=lambda row: SequenceMatcher(
            None, old_text, _passage_text(support, row)
        ).ratio(),
    )
    return DocumentSupportStaleness(
        status=SupportStaleness.PASSAGE_CHANGED,
        label=PASSAGE_CHANGED_LABEL,
        old_text=_snippet(old_text),
        new_text=_snippet(_passage_text(support, best)),
    )


async def _read_states(
    store: GraphStore, document_node_ids: Iterable[str]
) -> dict[str, _DocumentState]:
    """Read the stored state of each document in one query."""
    rows = await store.execute_read(
        document_staleness_state_query(),
        {"document_node_ids": sorted(set(document_node_ids))},
    )
    return {
        str(row["document_node_id"]): _DocumentState(
            current_content_hash=row["current_content_hash"],
            activation_sequence=row["activation_sequence"],
            header_changed_at=datetime.fromisoformat(row["header_changed_at"])
            if row["header_changed_at"]
            else None,
            has_open_chunk=row["open_chunk_count"] > 0,
        )
        for row in rows
    }


async def _read_chunks(
    store: GraphStore, prefixes_by_document: dict[str, set[str]]
) -> dict[str, list[StoredChunk]]:
    """Read the current and cited chunks of each changed document in one query."""
    documents = [
        {"document_node_id": node_id, "content_hash_prefixes": sorted(prefixes)}
        for node_id, prefixes in prefixes_by_document.items()
    ]
    rows = await store.execute_read(
        document_staleness_chunks_query(), {"documents": documents}
    )
    chunks: dict[str, list[StoredChunk]] = defaultdict(list)
    for row in rows:
        chunks[str(row["document_node_id"])].append(stored_chunk(row))
    return chunks


async def with_support_staleness(
    store: GraphStore,
    decisions: Sequence[Decision],
    *,
    scope: DocumentScope | None,
) -> list[Decision]:
    """Return the decisions with the staleness of each in-scope document support.

    Only current document supports get a staleness value. A support of a document
    outside the scope keeps none, so its text is never returned. A document that
    was deleted or purged gets ``source_removed`` and no text. A cited version that
    still matches the stored activation, with no later header change, is
    ``current``. Otherwise the cited passage is compared with the current chunks.

    Args:
        store: The graph store holding the documents.
        decisions: The decisions read by one call.
        scope: The document scope of the reader, or None to allow every document.

    Returns:
        The decisions in the same order, with ``staleness`` set on the supports
        that have one.
    """
    candidates = [
        _Candidate(
            decision_index=decision_index,
            support_index=support_index,
            support=support,
            baseline=support.reviewed_at or decision.created_at,
        )
        for decision_index, decision in enumerate(decisions)
        for support_index, support in enumerate(decision.supports)
        if isinstance(support, DocumentSupport)
        and support.current
        and _in_scope(scope, support.document_key)
    ]
    if not candidates:
        return list(decisions)

    states = await _read_states(
        store, (str(candidate.support.document_node_id) for candidate in candidates)
    )
    staleness: dict[tuple[int, int], DocumentSupportStaleness] = {}
    unsettled: list[_Candidate] = []
    for candidate in candidates:
        state = states.get(str(candidate.support.document_node_id))
        settled = _settled_staleness(candidate, state)
        if settled is None:
            unsettled.append(candidate)
        else:
            staleness[(candidate.decision_index, candidate.support_index)] = settled

    if unsettled:
        prefixes: dict[str, set[str]] = defaultdict(set)
        for candidate in unsettled:
            node_id = str(candidate.support.document_node_id)
            prefixes[node_id].add(candidate.support.content_hash_prefix)
        chunks = await _read_chunks(store, prefixes)
        for candidate in unsettled:
            node_id = str(candidate.support.document_node_id)
            staleness[(candidate.decision_index, candidate.support_index)] = (
                _text_staleness(candidate.support, chunks.get(node_id, []))
            )

    return [
        decision.model_copy(
            update={
                "supports": [
                    support.model_copy(
                        update={"staleness": staleness[(decision_index, support_index)]}
                    )
                    if (decision_index, support_index) in staleness
                    else support
                    for support_index, support in enumerate(decision.supports)
                ]
            }
        )
        for decision_index, decision in enumerate(decisions)
    ]
