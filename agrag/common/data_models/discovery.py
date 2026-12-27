"""Models for discovery of entities, relations, claims and passages.

Each route returns its own ranked lists. A score only orders the hits of its own
list. Scores of two lists are not on one scale and are never combined here.
"""

from enum import StrEnum
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, Field

from agrag.common.data_models.claim import ClaimRecord, ClaimSource
from agrag.common.data_models.entity_search import EntityKind, SupportingPassage
from agrag.common.data_models.evidence import EvidenceSearchResult


RecordT = TypeVar("RecordT")


class DiscoveryRoute(StrEnum):
    """What a route finds."""

    ENTITIES = "entities"
    RELATIONS = "relations"
    CLAIMS = "claims"
    PASSAGES = "passages"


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


class DiscoveredEntity(BaseModel):
    """One matched entity group.

    Attributes:
        entity_id: The id of the member that shows the group.
        label: The effective schema type.
        name: The name the group is shown by.
        other_names: Every other member name.
        aliases: Other names that passages give a member. An alias does not join
            two entities.
        member_ids: The members with a passage in scope, the shown one first.
        shared_name_ids: Other groups that carry one of the same names or aliases.
            They are separate things as far as the graph knows. Their order
            follows what they show, so it is the same when the graph is built
            again.
        description: The distinct member descriptions.
        properties: The other stored schema properties of the group.
        kind: Whether a current passage mentions the entity.
        support: Every current passage in scope that mentions the entity.
    """

    entity_id: str
    label: str
    name: str
    other_names: list[str] = Field(default_factory=list)
    aliases: list[str] = Field(default_factory=list)
    member_ids: list[str]
    shared_name_ids: list[str] = Field(default_factory=list)
    description: str = ""
    properties: dict[str, object] = Field(default_factory=dict)
    kind: EntityKind
    support: list[SupportingPassage] = Field(default_factory=list)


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


class DiscoveryHit(BaseModel, Generic[RecordT]):
    """One hit of one ranked list.

    Attributes:
        rank: The position in the list, from 1.
        score: The native score of the list's method. Higher ranks first.
        matched_text: The text of the record that got this score.
        matched_as: For an exact match, whether the text is the shown name, another
            name of the group, or an alias.
        matched_id: The group member the text belongs to, for an entity.
        record: What was found.
    """

    rank: int
    score: float
    matched_text: str
    matched_as: Literal["name", "group_name", "alias"] | None = None
    matched_id: str | None = None
    record: RecordT


class RankedList(BaseModel, Generic[RecordT]):
    """The hits of one method over one view of the records.

    Attributes:
        view: The text of the records that was compared with the query.
        method: How it was compared.
        status: The outcome of this list alone.
        searched: The records that have this view and were all compared.
        matched: The records that matched, before ``limit`` was applied.
        hits: The best matches, equal scores ordered by kind of match, then id.
        next_cursor: Continues this list after its last hit, or None when no match
            follows.
        detail: What went wrong, or None.
        unavailable: The message of the embedder when it could not answer, or None.
    """

    view: str
    method: Literal["exact", "lexical", "semantic"]
    status: DiscoveryStatus
    searched: int = 0
    matched: int = 0
    hits: list[DiscoveryHit[RecordT]] = Field(default_factory=list)
    next_cursor: str | None = None
    detail: str | None = None
    unavailable: str | None = None


class RouteResult(BaseModel, Generic[RecordT]):
    """Every ranked list of one route.

    Attributes:
        status: The outcome of the route.
        eligible: The visible records in scope.
        lists: One list for each view and method.
        unmatched_scope: Scope entries that matched no stored document.
        detail: Why the route did not run, or None.
    """

    status: DiscoveryStatus
    eligible: int = 0
    lists: list[RankedList[RecordT]] = Field(default_factory=list)
    unmatched_scope: list[str] = Field(default_factory=list)
    detail: str | None = None


class PassageRoute(BaseModel):
    """The unchanged passage search.

    Attributes:
        status: The outcome in the terms of the other routes.
        result: What passage search returned, or None when it raised.
        detail: What went wrong, or None.
    """

    status: DiscoveryStatus
    result: EvidenceSearchResult | None = None
    detail: str | None = None


class DiscoveryResult(BaseModel):
    """The separate results of the requested routes. A route not asked for is None.

    Attributes:
        query: The question, unchanged.
        scope: The document scope that every route applied.
        entities: Entities found by exact name, words and meaning.
        relations: Stored relations found by words and meaning, for each view.
        claims: Claims found by words and meaning.
        passages: Passages from the existing passage search.
    """

    query: str
    scope: list[str]
    entities: RouteResult[DiscoveredEntity] | None = None
    relations: RouteResult[DiscoveredRelation] | None = None
    claims: RouteResult[ClaimRecord] | None = None
    passages: PassageRoute | None = None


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
