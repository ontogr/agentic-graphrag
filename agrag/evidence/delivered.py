"""Record what a reader reply delivers, for the caller that keeps the record.

The reader keeps no memory of its replies. A caller that writes task history or
decisions keeps the documents that a reply shows, and the original text that an
open call delivers whole.
"""

import logging
import re
from collections.abc import Iterable, Sequence

from agrag.common.data_models.evidence import FetchOutcome, FetchStatus
from agrag.common.data_models.record_view import HandleKind, ReplyItem
from agrag.evidence.fetch import fetch_evidence
from agrag.evidence.view import EvidenceView
from agrag.graphdb.base import GraphStore


_LOGGER = logging.getLogger(__name__)
# A handle of a document, as it appears in the text of a reply.
_DOCUMENT_HANDLE = re.compile(r"\bD[1-9][0-9]{0,8}[a-z]{0,8}\b")


def shown_document_keys(
    view: EvidenceView, texts: Iterable[str], items: Iterable[ReplyItem]
) -> set[str]:
    """Return the keys of the documents that a reply shows.

    A document shows through its D handle in the text. A row that names no handle
    for its documents lists them on its item instead.

    Args:
        view: The view that gave the handles of the text.
        texts: The text of the reply, one entry for each group.
        items: The items of the reply.

    Returns:
        The document keys that the reply shows.
    """
    keys: set[str] = set()
    for text in texts:
        for handle in _DOCUMENT_HANDLE.findall(text):
            address = view.address(handle)
            if address is not None and address.kind is HandleKind.DOCUMENT:
                keys.add(address.id)
    for item in items:
        keys.update(item.documents)
    return keys


async def keep_delivered_text(
    store: GraphStore,
    items: Sequence[ReplyItem],
    *,
    scope: frozenset[str],
    timeout: float,
    fetches: dict[str, FetchOutcome],
    consulted: dict[tuple[str, int | None], FetchOutcome],
) -> bool:
    """Read the original text that an open call delivered and keep its outcomes.

    Every delivered piece counts as consulted, so a decision that read it is
    reviewed when the text changes. Only text delivered to its end is kept as
    fetched, which is what lets a decision cite it. The text is read again by its
    evidence id, so the caller holds the same record that a fetch of it would give.

    Args:
        store: The graph store to read.
        items: The items of the reply. Each names the text it delivered and, once
            that text reached its end, the evidence id that can be cited.
        scope: Document keys that the caller may read.
        timeout: The timeout of the read.
        fetches: The fetched outcomes of the caller, by evidence id. Complete outcomes
            are added to it.
        consulted: The text-bearing outcomes of the caller, by evidence id and
            activation sequence. Every outcome with text is added to it.

    Returns:
        Whether a part of the text could not be read. A failed read keeps nothing.
    """
    read_ids = list(
        dict.fromkeys(item.read_evidence_id for item in items if item.read_evidence_id)
    )
    if not read_ids:
        return False
    complete = {item.evidence_id for item in items if item.evidence_id}
    try:
        result = await fetch_evidence(store, read_ids, scope=scope, timeout=timeout)
    except Exception:
        _LOGGER.exception("Reading the original text of an open call failed")
        return True
    if any(outcome.text is None for outcome in result.outcomes):
        _LOGGER.error("Some original text of an open call could not be read")
    fetches.update(
        {
            outcome.evidence_id: outcome
            for outcome in result.outcomes
            if outcome.status is FetchStatus.OK and outcome.evidence_id in complete
        }
    )
    consulted.update(
        {
            (outcome.evidence_id, outcome.observed_activation_sequence): outcome
            for outcome in result.outcomes
            if outcome.text is not None
        }
    )
    return any(
        outcome.status in {FetchStatus.FAILED, FetchStatus.PARTIAL}
        for outcome in result.outcomes
    )
