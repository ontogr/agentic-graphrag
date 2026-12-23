"""Models for reading stored relations under a document scope."""

from enum import StrEnum

from pydantic import BaseModel, Field

from agrag.common.data_models.claim import ClaimSource
from agrag.common.data_models.entity_search import SupportingPassage


class DiscoveryStatus(StrEnum):
    """The outcome of one list, one route or one lookup.

    Attributes:
        OK: It ran and found something.
        EMPTY: It ran and found nothing.
        EMPTY_SCOPE: The scope matched no document, so nothing was searched.
        UNAVAILABLE: It cannot run on this graph, or the named entity is not in
            scope. ``detail`` says which.
        PARTIAL: At least one list failed and at least one did not.
        FAILED: It was tried and failed.
    """

    OK = "ok"
    EMPTY = "empty"
    EMPTY_SCOPE = "empty_scope"
    UNAVAILABLE = "unavailable"
    PARTIAL = "partial"
    FAILED = "failed"


class RelationEndpoint(BaseModel):
    """One end of a stored relation.

    Attributes:
        stored_id: The entity the relation is stored on.
        entity_id: The id that shows the matched group of that entity.
        name: The name the group is shown by.
        other_names: Every other member name.
        label: The effective schema type.
    """

    stored_id: str
    entity_id: str
    name: str
    other_names: list[str] = Field(default_factory=list)
    label: str


class RelationSupport(SupportingPassage):
    """A current passage that states a relation.

    Attributes:
        version_id: The id of the document version the passage was read from, or
            None when the graph stores none.
        quote_source: Where the quote stands in the document. The whole passage
            when the quote is missing or does not occur exactly once.
    """

    version_id: str | None = None
    quote_source: ClaimSource


class DiscoveredRelation(BaseModel):
    """One stored relation that a current passage in scope states.

    Attributes:
        relation_id: The id of the stored relation. Relations that repeat a fact
            in another passage keep their own ids.
        mirror_id: The id of the stored relation that says the same in the other
            direction, or None. A symmetric relation can be stored once each way.
            Both ids name this record when every other stored field agrees.
        relation_type: The schema type.
        meaning: The type's description in the schema.
        symmetric: Whether the relation holds in both directions.
        source: The stored start of the relation.
        target: The stored end of the relation.
        properties: The other stored fields of the relation.
        support: The passages that state it, with their quotes.
    """

    relation_id: str
    mirror_id: str | None = None
    relation_type: str
    meaning: str
    symmetric: bool
    source: RelationEndpoint
    target: RelationEndpoint
    properties: dict[str, object] = Field(default_factory=dict)
    support: list[RelationSupport]


class RelationLookup(BaseModel):
    """The stored relations that fit given ends, types or ids. They are not ranked.

    Attributes:
        status: The outcome. An entity outside the scope is ``unavailable``.
        relations: The relations that fit, ordered by id. All of them unless the call
            set a limit.
        total: The number of relations that fit.
        next_cursor: Continues after these relations, or None when none follow.
        detail: Why nothing was looked up, or None.
    """

    status: DiscoveryStatus
    relations: list[DiscoveredRelation] = Field(default_factory=list)
    total: int = 0
    next_cursor: str | None = None
    detail: str | None = None
