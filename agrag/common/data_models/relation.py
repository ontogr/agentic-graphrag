"""The canonical, deduped graph relationship that merge mechanics produces."""

import base64
import sys
from array import array
from collections.abc import Sequence
from uuid import NAMESPACE_OID, UUID, uuid5

from pydantic import Field

from agrag.common.data_models.data_point import DataPoint
from agrag.common.data_models.graph_record import RelationRecord


QUOTES_PROPERTY = "quotes"
TEXTS_PROPERTY = "_texts"
OUT_OF_DATE_MARK = "-"


def stored_quote(chunk_id: UUID, quote: str) -> str:
    """Return one quote as a relation stores it, after the id of its chunk.

    Args:
        chunk_id: The id of the chunk that holds the quote.
        quote: The words of that chunk.

    Returns:
        The chunk id and the quote, separated by one space.
    """
    return f"{chunk_id} {quote}"


def quotes_by_chunk(stored: Sequence[str]) -> dict[str, str]:
    """Return the stored quote of each chunk, by chunk id.

    A chunk has at most one stored quote. If a list still holds more than one
    for a chunk, the first one listed is returned.

    Args:
        stored: The quotes as a relation stores them.

    Returns:
        The quote of each chunk, keyed by the chunk id as a string.
    """
    quotes: dict[str, str] = {}
    for entry in stored:
        chunk_id, _, quote = entry.partition(" ")
        quotes.setdefault(chunk_id, quote)
    return quotes


def relation_text_id(relation_id: str, text: str) -> UUID:
    """Return the id of one text of a relation.

    The id changes with the text, so a stored vector that is found by it is the
    vector of that exact text.

    Args:
        relation_id: The id of the relation that has the text.
        text: The text, as the search builds it.

    Returns:
        A UUID that is the same for the same relation and text.
    """
    return uuid5(NAMESPACE_OID, f"{relation_id}\n{text}")


def stored_text(text_id: UUID, vector: Sequence[float]) -> str:
    """Return one text of a relation as the relation stores it, with its vector.

    Args:
        text_id: The id from ``relation_text_id``.
        vector: The embedding of the text. Values are stored as float32.

    Returns:
        The id, a space, and the vector as base64 of little-endian float32 values.
    """
    values = array("f", vector)
    if sys.byteorder == "big":
        values.byteswap()
    return f"{text_id} {base64.b64encode(values.tobytes()).decode('ascii')}"


def vectors_of_stored_texts(stored: Sequence[str]) -> dict[UUID, list[float]]:
    """Return the vector of each stored text that carries one.

    Args:
        stored: The entries of the ``_texts`` property of a relation.

    Returns:
        The vectors by text id. Out-of-date entries, which keep only the id, and
        entries without a vector are left out.
    """
    vectors: dict[UUID, list[float]] = {}
    for entry in stored:
        text_id, _, encoded = entry.partition(" ")
        if not encoded:
            continue
        values = array("f")
        values.frombytes(base64.b64decode(encoded))
        if sys.byteorder == "big":
            values.byteswap()
        vectors[UUID(text_id)] = values.tolist()
    return vectors


class Relation(DataPoint):
    """A resolved relationship between two Entity nodes.

    Attributes:
        type: The RelationType label this relationship was resolved as.
        source_id: The id of the source Entity.
        target_id: The id of the target Entity.
        properties: Field-resolved property values.
        source_chunk_ids: Ids of every Chunk a mention contributing to this
            relationship came from. A relationship attested by more than one
            source has more than one id here, rather than existing as
            parallel edges.
    """

    type: str
    source_id: UUID
    target_id: UUID
    properties: dict[str, object] = Field(default_factory=dict)
    source_chunk_ids: list[UUID] = Field(default_factory=list)

    def to_relation_record(self) -> RelationRecord:
        """Return this relationship as a GraphStore write record."""
        properties: dict[str, object] = {
            **self.properties,
            "source_chunk_ids": [str(chunk_id) for chunk_id in self.source_chunk_ids],
            "created_at": self.created_at.isoformat(),
        }
        return RelationRecord(
            id=self.id,
            type=self.type,
            start_id=self.source_id,
            end_id=self.target_id,
            properties=properties,
        )
