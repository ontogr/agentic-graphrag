"""Write stored records and original text as short rows or in full, for a model.

A row holds stored words only and is never cut inside a sentence. What a row leaves
out is named at its end. Extracted records and original text have different labels.
"""

import re
from collections.abc import Iterable, Mapping, Sequence

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.claim import (
    ClaimParticipant,
    ClaimRecord,
    ClaimSource,
)
from agrag.common.data_models.discovery import (
    DiscoveredEntity,
    DiscoveredRelation,
    DiscoveryStatus,
    RelationEndpoint,
)
from agrag.common.data_models.entity_search import EntityKind
from agrag.common.data_models.evidence import (
    EvidenceLocation,
    EvidenceSearchHit,
    FetchOutcome,
)
from agrag.common.data_models.expansion import Expansion, SourceRef
from agrag.common.data_models.navigation import NavigationItem
from agrag.common.data_models.record_view import HandleKind
from agrag.common.text import sentence_spans
from agrag.evidence._shared import chunk_location, chunk_reference
from agrag.evidence.ids import decode_evidence_id, encode_evidence_id
from agrag.evidence.view import EvidenceView, ViewDocument


Record = (
    DiscoveredEntity
    | DiscoveredRelation
    | ClaimRecord
    | EvidenceSearchHit
    | FetchOutcome
    | SourceRef
    | ViewDocument
)

_ROW_SENTENCES = 2
_WORD = re.compile(r"\w{4,}")


def record_rows(
    view: EvidenceView, records: Sequence[Record], *, query: str = ""
) -> list[str]:
    """Return one row for each record, and give each of them a handle.

    The records must come from reads in the scope of the view. Call ``check_view``
    between those reads and this function.

    Args:
        view: The view that gives the handles.
        records: The records to write. A fetched passage must have text.
        query: The question. The row of a passage then shows the sentence that shares
            the most words with it, instead of the first one.

    Returns:
        The rows, in the order of the records.
    """
    return [_row(view, record, query) for record in records]


def row_documents(view: EvidenceView, record: Record) -> tuple[str, ...]:
    """Return the documents that the row of a record shows.

    A row names a document by a handle that can come after the cut of a piece. The
    reply lists these keys on the item, so the document is remembered even when its
    handle is not delivered. An entity with no visible support can still have a row,
    when its only passages are superseded. Such a row names no document, so every
    document of the view counts.

    Args:
        view: The view that holds the documents.
        record: The record that the row shows.

    Returns:
        The document keys, in the order of the support or of the row. Empty for a
        document, whose row starts with its own handle.
    """
    match record:
        case DiscoveredEntity() if not record.support:
            return tuple(view.documents)
        case DiscoveredEntity() | DiscoveredRelation():
            return tuple(dict.fromkeys(item.document_key for item in record.support))
        case ClaimRecord():
            return (record.document_key,)
        case EvidenceSearchHit() | FetchOutcome() | SourceRef():
            return (record.document_key,) if record.document_key else ()
        case _:
            return ()


def _row(view: EvidenceView, record: Record, query: str) -> str:
    """Return the row of one record."""
    match record:
        case DiscoveredEntity():
            return _entity_row(view, record)
        case DiscoveredRelation():
            return _relation_row(view, record)
        case ClaimRecord():
            return _claim_row(view, record)
        case SourceRef():
            return _quoted_source(view, record, record.quote)
        case ViewDocument():
            handle = view.handle(HandleKind.DOCUMENT, record.key)
            return f"{handle}  {_ended(record.title)} Document."
        case _:
            return _passage_row(view, record, query)


def _entity_row(view: EvidenceView, entity: DiscoveredEntity) -> str:
    """Return the row of an entity with the start of its stored description."""
    handle = view.handle(HandleKind.ENTITY, entity.entity_id)
    sentences = [
        text[start:end]
        for text in _descriptions(entity)
        for start, end in sentence_spans(text)
    ]
    more = [
        *_count(len(sentences) - _ROW_SENTENCES, "more sentence"),
        *_count(len(_more_names(entity)), "other name"),
        *sorted(entity.properties),
        *_count(len(entity.shared_name_ids), "other entity", "with one of its names"),
    ]
    row = " ".join(
        [
            f"{handle}  {_ended(entity.name)}",
            _ended(entity.label),
            *sentences[:_ROW_SENTENCES],
        ]
    )
    if entity.kind is EntityKind.UNSUPPORTED:
        row += " No current passage mentions it."
    return row + _rest(handle, more)


def _relation_row(view: EvidenceView, relation: DiscoveredRelation) -> str:
    """Return the row of a stated relation in its stored direction."""
    handle = view.handle(HandleKind.RELATIONSHIP, relation.relation_id)
    sources = "; ".join(_source(view, item) for item in _relation_sources(relation))
    row = f"{handle}  {_arrow(view, relation)}. Stated in {sources}."
    if relation.mirror_id:
        row += " Stored in both directions."
    # Which extractor found it says nothing about the relation, so only the full record
    # has it.
    return row + _rest(handle, sorted(relation.properties.keys() - {"extractors"}))


def _claim_row(view: EvidenceView, claim: ClaimRecord) -> str:
    """Return the row of a claim with how its passage presents it."""
    sources = "; ".join(_source(view, item) for item in _claim_sources(claim))
    return f"{_claim_head(view, claim)} From {sources}."


def _passage_row(
    view: EvidenceView, passage: EvidenceSearchHit | FetchOutcome, query: str
) -> str:
    """Return the row of a passage with one of its sentences."""
    handle = view.handle(HandleKind.PASSAGE, passage.evidence_id)
    text = passage.text or ""
    words = set(_WORD.findall(query.casefold()))
    sentences = [text[start:end] for start, end in sentence_spans(text)]
    best = max(
        sentences,
        key=lambda item: sum(word in item.casefold() for word in words),
        default="",
    )
    row = f'{handle}  Passage of {place(view, passage)}. Original text: "{best}"'
    return row + _rest(handle, _count(len(sentences) - 1, "more sentence"))


def entity_text(
    view: EvidenceView, entity: DiscoveredEntity, links: Expansion
) -> tuple[str, bool]:
    """Return everything stored about an entity, with the number of its links.

    Args:
        view: The view that gives the handles.
        entity: The entity.
        links: Its expansion with the ``assertion``, ``participant``, ``holder`` and
            ``mention`` connections.

    Returns:
        The text, and whether every kind of link could be read.
    """
    lines = [
        f"{_ended(entity.name)} Graph entity.",
        f"Type: {entity.label}",
        *_listed("Other names", _more_names(entity)),
        *(f"Description: {text}" for text in _descriptions(entity)),
        *_fields(entity.properties),
    ]
    if entity.shared_name_ids:
        others = [view.handle(HandleKind.ENTITY, i) for i in entity.shared_name_ids]
        lines.append(
            f"Separate entities with one of its names: {', '.join(others)}. "
            "The graph does not say that they are the same."
        )
    if entity.kind is EntityKind.UNSUPPORTED:
        lines.append("No current passage mentions it. The text is of an older version.")
    links_read, missing = [], []
    for name, inventory in {
        "relationship": links.assertion,
        "claim about it": links.participant,
        "claim held by it": links.holder,
        "passage naming it": links.mention,
    }.items():
        if inventory is None or inventory.status is DiscoveryStatus.FAILED:
            missing.append(name)
            continue
        ids = {
            (item.backing.id if item.backing else item.target.id)
            for item in inventory.records
        }
        noun, _, rest = name.partition(" ")
        links_read.append(f"{counted(len(ids), noun)} {rest}".strip())
    if links_read:
        lines.append(f"Links: {', '.join(links_read)}")
    if missing:
        lines.append(
            f"Not counted, because the read failed: {', '.join(missing)}. "
            "This is not a zero."
        )
    documents = sorted(
        {item.document_key for item in entity.support},
        key=lambda key: (_title(view, key), key),
    )
    lines += _listed("Documents", [document_name(view, key) for key in documents])
    return "\n".join(lines), not missing


def relation_text(view: EvidenceView, relation: DiscoveredRelation) -> str:
    """Return everything stored about a relation, with every quote."""
    lines = [
        f"{_arrow(view, relation)}. Graph relationship.",
        f"Meaning of {relation.relation_type}: {relation.meaning}",
        *_fields(relation.properties),
    ]
    if relation.symmetric:
        lines.append("It holds in both directions.")
    if relation.mirror_id:
        lines.append("The graph stores it once in each direction, with these sources.")
    lines.append("Stated in, with the stored quote:")
    lines += [
        _quoted_source(view, source, source.quote)
        for source in _relation_sources(relation)
    ]
    return "\n".join(lines)


def claim_text(view: EvidenceView, claim: ClaimRecord, cited: Sequence[str]) -> str:
    """Return a claim with the original words that it cites."""
    quoted = [
        _quoted_source(view, source, words)
        for source, words in zip(_claim_sources(claim), cited, strict=True)
    ]
    head = _claim_head(view, claim).split("  ", 1)[1]
    return "\n".join([head, "Cites these original words:", *quoted])


def document_text(
    view: EvidenceView, document: ViewDocument, passages: Sequence[Chunk]
) -> str:
    """Return what is stored about the current version of a document.

    Args:
        view: The view that gives the handles.
        document: The document.
        passages: Its current passages, in reading order.

    Returns:
        The stored fields, and the address and headings of each passage.
    """
    lines = [
        f"{_ended(document.title)} Document.",
        f"Key: {document.key}",
        *([f"Address: {document.uri}"] if document.uri else []),
        *([f"Published: {document.published_at}"] if document.published_at else []),
        *_fields(document.metadata),
        f"Passages in the current version, in reading order: {len(passages)}",
    ]
    for chunk in passages:
        evidence_id = encode_evidence_id(chunk_reference(chunk))
        handle = view.handle(HandleKind.PASSAGE, evidence_id)
        headings = [" > ".join(chunk.heading_path)] if chunk.heading_path else []
        where = _position(chunk_location(chunk))
        lines.append(f"{handle}  {', '.join([*headings, where])}")
    return "\n".join(lines)


def place(
    view: EvidenceView,
    passage: EvidenceSearchHit | FetchOutcome | NavigationItem,
    location: EvidenceLocation | None = None,
) -> str:
    """Return the document and headings of a passage, and where its text stands.

    Args:
        view: The view that gives the handles.
        passage: The passage.
        location: The place of a part of it. None gives the whole passage.

    Returns:
        The place in words.
    """
    return ", ".join(
        [
            document_name(view, passage.document_key or ""),
            *([" > ".join(passage.heading_path)] if passage.heading_path else []),
            _position(location or passage.location),
        ]
    )


def _position(location: EvidenceLocation | None) -> str:
    """Return a stored position in words."""
    if location and location.char_start is not None and location.char_end is not None:
        return f"characters {location.char_start} to {location.char_end}"
    if location and location.page_numbers:
        return f"page {', '.join(map(str, location.page_numbers))}"
    return "no position stored"


def document_name(view: EvidenceView, document_key: str) -> str:
    """Return the title and the handle of a document."""
    handle = view.handle(HandleKind.DOCUMENT, document_key)
    return f"{_title(view, document_key)} [{handle}]"


def _title(view: EvidenceView, document_key: str) -> str:
    """Return the title of a document, or its key when the view does not hold it."""
    document = view.documents.get(document_key)
    return document.title if document else document_key


def _arrow(view: EvidenceView, relation: DiscoveredRelation) -> str:
    """Return the ends of a relation, joined by its type in the stored direction.

    A symmetric relation has no direction, so the names decide which end is first.
    """
    if relation.symmetric:
        start, end = _by_name(view, [relation.source, relation.target])
        return f"{start} ←─{relation.relation_type}─→ {end}"
    start, end = (_end(view, item) for item in (relation.source, relation.target))
    return f"{start} ──{relation.relation_type}──→ {end}"


def _by_name(
    view: EvidenceView, items: Iterable[RelationEndpoint | ClaimParticipant]
) -> list[str]:
    """Return the names and handles of entities that have no order of their own.

    The stored ids change when a graph is built again, so they do not decide the order.
    Entities with the same name and type stand in the order of their handles.
    """
    # The first sort decides which entity gets the next free handle.
    ordered = sorted(items, key=lambda item: (item.name, item.label))
    return sorted(_end(view, item) for item in ordered)


def _end(view: EvidenceView, end: RelationEndpoint | ClaimParticipant) -> str:
    """Return the name and the handle of an entity."""
    return f"{end.name} [{view.handle(HandleKind.ENTITY, end.entity_id)}]"


def _claim_head(view: EvidenceView, claim: ClaimRecord) -> str:
    """Return a claim, how it is presented, and whom it links."""
    handle = view.handle(HandleKind.CLAIM, claim.claim_id)
    # A negated claim is worded as its opposite, so this stands before the text.
    parts = [
        f"{handle}  Extracted claim, {claim.polarity}, {claim.modality}:",
        _ended(claim.text),
    ]
    for label, role in (("About", "about"), ("Held by", "holder")):
        linked = _by_name(
            view, (item for item in claim.participants if role in item.roles)
        )
        if linked:
            parts.append(f"{label} {', '.join(linked)}.")
    return " ".join(parts)


def _relation_sources(relation: DiscoveredRelation) -> list[SourceRef]:
    """Return every place that states a relation."""
    return [
        _source_ref(item.quote_source, item.evidence_id, item.document_key, item.quote)
        for item in relation.support
    ]


def _claim_sources(claim: ClaimRecord) -> list[SourceRef]:
    """Return every place that a claim cites."""
    return [
        _source_ref(item, claim.chunk_evidence_id, claim.document_key)
        for item in claim.sources
    ]


def _source_ref(
    source: ClaimSource, passage_id: str, document_key: str, quote: str | None = None
) -> SourceRef:
    """Return a source with the passage that holds it."""
    return SourceRef(
        evidence_id=source.evidence_id,
        exact=source.exact,
        passage_id=passage_id,
        document_key=document_key,
        quote=quote,
    )


def _source(view: EvidenceView, source: SourceRef) -> str:
    """Return the handle of a source with its document.

    Without an exact place, the whole passage takes its place and the text says so.
    """
    document = document_name(view, source.document_key)
    if source.exact:
        handle = view.handle(HandleKind.SPAN, source.evidence_id, source.passage_id)
        return f"{handle}, {document}"
    handle = view.handle(HandleKind.PASSAGE, source.passage_id)
    return f"{handle}, {document}, whole passage, no exact place stored"


def _quoted_source(view: EvidenceView, source: SourceRef, words: str | None) -> str:
    """Return a source with its position and its stored words."""
    text = _source(view, source)
    if source.exact:
        reference = decode_evidence_id(source.evidence_id)
        text += f", characters {reference.char_start} to {reference.char_end}"
    return f'{text}: "{words}"' if words else text


def _descriptions(entity: DiscoveredEntity) -> list[str]:
    """Return the stored descriptions. A matched group joins those of its members."""
    return [text for text in entity.description.split(" | ") if text]


def _more_names(entity: DiscoveredEntity) -> list[str]:
    """Return every stored name of an entity besides the shown one."""
    names = dict.fromkeys([*entity.other_names, *entity.aliases])
    names.pop(entity.name, None)
    return list(names)


def _fields(properties: Mapping[str, object]) -> list[str]:
    """Return one line for each stored field."""
    return [f"{key}: {value}" for key, value in sorted(properties.items())]


def _listed(label: str, values: Sequence[str]) -> list[str]:
    """Return a labelled line, or nothing when there are no values."""
    return [f"{label}: {', '.join(values)}"] if values else []


def _rest(handle: str, more: Sequence[str]) -> str:
    """Return what a row leaves out."""
    return f" [Open {handle} for {', '.join(more)}.]" if more else ""


def _count(number: int, noun: str, rest: str = "") -> list[str]:
    """Return a counted noun as a list, which is empty when there are none."""
    if number <= 0:
        return []
    return [f"{counted(number, noun)} {rest}".strip()]


def counted(number: int, noun: str) -> str:
    """Return a number with its noun in the form that fits it."""
    if number != 1:
        noun = f"{noun[:-1]}ies" if noun.endswith("y") else f"{noun}s"
    return f"{number} {noun}"


def _ended(text: str) -> str:
    """Return a text that ends as a sentence."""
    return text if text.endswith((".", "!", "?")) else f"{text}."
