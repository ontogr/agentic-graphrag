"""Models for reading records by the short ids that one view of the graph gives out.

A handle such as ``E1`` stands for one stored record as long as a view is open. The
view keeps the stored ids, so no text for a model has to hold them.
"""

from dataclasses import dataclass
from enum import StrEnum

from pydantic import BaseModel, Field

from agrag.common.data_models.discovery import DiscoveryRoute
from agrag.common.data_models.evidence import EvidenceCoverage


class HandleKind(StrEnum):
    """The kinds of record that a handle can stand for, by its first letter.

    Attributes:
        ENTITY: A matched entity group.
        RELATIONSHIP: A stated relation.
        CLAIM: An extracted claim.
        SPAN: The exact place of a quote or of cited sentences.
        PASSAGE: A whole passage.
        DOCUMENT: The current version of a document.
    """

    ENTITY = "E"
    RELATIONSHIP = "R"
    CLAIM = "C"
    SPAN = "S"
    PASSAGE = "P"
    DOCUMENT = "D"


@dataclass(frozen=True)
class RecordAddress:
    """The stored record behind a handle.

    Attributes:
        kind: The kind of the record.
        id: Its stored id: a graph id, an evidence id, or the key of a document.
        passage_id: For a span, the evidence id of the passage that holds it.
    """

    kind: HandleKind
    id: str
    passage_id: str | None = None


class SourceScope(StrEnum):
    """How much original text to return for a span or a passage.

    Attributes:
        EXACT: The words of the span, or the whole passage for a passage.
        WINDOW: The span with the sentence before it and the one after it.
        PASSAGE: The whole passage.
        PREVIOUS: The passage before it in the same version of the document.
        NEXT: The passage after it in the same version of the document.
    """

    EXACT = "exact"
    WINDOW = "window"
    PASSAGE = "passage"
    PREVIOUS = "previous"
    NEXT = "next"


class ItemStatus(StrEnum):
    """What happened to one requested handle.

    Attributes:
        OK: The record was read whole.
        PARTIAL: The record was read, and a part of it could not be.
        REPEATED: The same record is an earlier item of the reply.
        UNAVAILABLE: No such handle is open to the caller. A record that was never
            shown, does not exist or is out of scope gives the same answer.
        MALFORMED: The text is not a handle.
        STALE: The handle belongs to an earlier view.
        FAILED: The read failed and can be tried again.
    """

    OK = "ok"
    PARTIAL = "partial"
    REPEATED = "repeated"
    UNAVAILABLE = "unavailable"
    MALFORMED = "malformed"
    STALE = "stale"
    FAILED = "failed"


class ReplyItem(BaseModel):
    """One item that a reply delivers, whole or in part.

    Attributes:
        handle: The handle as the caller gave it, or the handle of a listed record.
        status: What happened to it.
        whole: Whether this reply holds the text of the item from start to end.
        documents: Keys of the documents that the item shows without a document
            handle, such as the support of an entity.
        read_evidence_id: The evidence id of the original text that this reply
            delivers, in part or whole. None for an item without original text.
        evidence_id: The evidence id that the item prints for its original text,
            set once the reply holds all of that text. None otherwise.
    """

    handle: str
    status: ItemStatus
    whole: bool = True
    documents: list[str] = Field(default_factory=list)
    read_evidence_id: str | None = None
    evidence_id: str | None = None


class RecordReply(BaseModel):
    """Records as text for a model, or a part of them that can be continued.

    ``next_cursor`` is about the delivery: more of the same answer is waiting.
    ``coverage`` is about the answer: whether everything it needed could be read.

    Attributes:
        view_id: The view that the handles in the text belong to.
        text: The rendered records. When an item is split, its piece follows the
            first line, and the pieces of all replies join without a gap.
        items: The items with text in this reply, in order.
        total: The number of items in the whole answer, as far as it could be read.
        next_cursor: Continues the answer, or None at its end.
        coverage: ``exhausted`` when every read for this reply finished, else
            ``interrupted``. The text names what is missing.
    """

    view_id: str
    text: str
    items: list[ReplyItem] = Field(default_factory=list)
    total: int
    next_cursor: str | None = None
    coverage: EvidenceCoverage


class RecordGroup(RecordReply):
    """The rows of one kind of record that a search found.

    Attributes:
        route: The kind of record.
        searched: Whether the search for this kind ran. When it is False, an empty
            group says nothing about the graph, and the text gives the reason.
        total: For entities, relationships and claims, all that were ranked. For
            passages, the rows that this page of the passage search returned, because
            the search does not count all matches.
        unavailable: The message of the embedder when it could not answer this
            search, or None.
        hits_complete: Whether every hit of the search is in the group, even when a
            part of the search failed.
    """

    route: DiscoveryRoute
    searched: bool
    unavailable: str | None = None
    hits_complete: bool = False
