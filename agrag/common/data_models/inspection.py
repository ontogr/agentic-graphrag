"""Models for inspecting one entity, relation or claim.

An inspection returns the record and one complete inventory for each requested
category. Each kind of link stays in its own category, because a shared entity or
a shared passage does not show that two statements agree.
"""

from enum import StrEnum
from typing import Generic, TypeVar

from pydantic import BaseModel, Field

from agrag.common.data_models.claim import (
    ClaimParticipant,
    ClaimRecord,
    ClaimSource,
)
from agrag.common.data_models.discovery import DiscoveredRelation, DiscoveryStatus
from agrag.common.data_models.entity_search import EntityKind, SupportingPassage


RecordT = TypeVar("RecordT")


class EntityCategory(StrEnum):
    """What can be read about an entity.

    Attributes:
        MEMBERS: The stored entities that resolution joined into this one.
        SAME_NAME: Other entities that carry one of its names.
        OUTGOING: Stated relations that start at it.
        INCOMING: Stated relations that end at it.
        SYMMETRIC: Stated relations that hold in both directions.
        CLAIMS_ABOUT: Claims that name it as a participant.
        CLAIMS_HELD: Claims that it says, believes, plans or attempts.
        MENTIONS: Current passages that mention it.
    """

    MEMBERS = "members"
    SAME_NAME = "same_name"
    OUTGOING = "outgoing"
    INCOMING = "incoming"
    SYMMETRIC = "symmetric"
    CLAIMS_ABOUT = "claims_about"
    CLAIMS_HELD = "claims_held"
    MENTIONS = "mentions"


class RelationshipCategory(StrEnum):
    """What can be read about a relation, besides the relation and its quotes.

    Attributes:
        PARALLEL: Other stated relations between the same two entities.
        CLAIMS: Claims that cite the quoted words and link one of the ends.
    """

    PARALLEL = "parallel"
    CLAIMS = "claims"


class ClaimCategory(StrEnum):
    """What can be read about a claim, besides the claim and its sentences.

    Attributes:
        PARTICIPANTS: The entities that the claim links, with their roles.
        SHARED: Other claims about one of the same participants.
    """

    PARTICIPANTS = "participants"
    SHARED = "shared"


class Inventory(BaseModel, Generic[RecordT]):
    """The records of one category, all of them unless the call set a limit.

    Attributes:
        status: ``ok``, ``empty`` or ``failed``. A failure leaves the other categories
            as they are. A linked record that is not visible is left out without a
            sign, like one that does not exist.
        records: The records, in a fixed order.
        total: The number of records in the whole category.
        next_cursor: Continues after these records, or None when none follow.
        detail: What is missing or went wrong, or None.
    """

    status: DiscoveryStatus
    records: list[RecordT] = Field(default_factory=list)
    total: int = 0
    next_cursor: str | None = None
    detail: str | None = None


class InspectedEntity(BaseModel):
    """The identity of one matched entity group.

    Attributes:
        entity_id: The id of the member that shows the group.
        label: The effective schema type.
        name: The name the group is shown by.
        description: The distinct member descriptions.
        kind: Whether a current passage mentions the entity.
        member_ids: The members with a passage in scope, the shown one first.
    """

    entity_id: str
    label: str
    name: str
    description: str = ""
    kind: EntityKind
    member_ids: list[str]


class EntityMember(BaseModel):
    """One stored entity of a matched group, as extraction wrote it.

    Attributes:
        entity_id: The id of the stored entity.
        name: Its name.
        aliases: Other names that its passages give it.
        description: Its description.
    """

    entity_id: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    description: str = ""


class SameNameEntity(BaseModel):
    """Another entity that carries one of the names. Resolution did not join them.

    Attributes:
        entity_id: The id that shows the other group.
        label: Its effective schema type.
        name: The name it is shown by.
        description: Its distinct member descriptions.
        shared_names: Its names and aliases that match.
        support: Every current passage in scope that mentions it.
    """

    entity_id: str
    label: str
    name: str
    description: str = ""
    shared_names: list[str]
    support: list[SupportingPassage] = Field(default_factory=list)


class EntityMention(SupportingPassage):
    """A current passage that mentions an entity. It need not state a relation.

    Attributes:
        version_id: The id of the document version the passage was read from, or
            None when the graph stores none.
        member_id: The stored entity that the passage mentions.
    """

    version_id: str | None = None
    member_id: str


class QuotedClaim(BaseModel):
    """A claim that cites words which a relation quotes.

    The basis is the shared words. It does not say that the claim supports or
    denies the relation.

    Attributes:
        claim: The claim.
        end_ids: The ends of the relation that the claim links.
        source_ids: The claim's sources that overlap a quote of the relation.
    """

    claim: ClaimRecord
    end_ids: list[str]
    source_ids: list[str]


class ClaimSentence(ClaimSource):
    """One run of sentences that a claim cites, with its exact text.

    Attributes:
        text: The text as the passage has it.
    """

    text: str


class InspectedClaim(ClaimRecord):
    """One claim with the text of the sentences it cites.

    Attributes:
        sentences: The cited sentences. Same order and ids as ``sources``.
    """

    sentences: list[ClaimSentence]


class SharedClaim(BaseModel):
    """A lead: another claim about one of the same participants.

    Attributes:
        claim: The other claim.
        shared_entity_ids: The participants that both claims are about. Nothing
            else is known to join them.
    """

    claim: ClaimRecord
    shared_entity_ids: list[str]


class Inspection(BaseModel, Generic[RecordT]):
    """The outcome of one inspection.

    Attributes:
        status: ``ok``, ``partial`` when a category failed,
            ``empty_scope`` when the scope matches no document, ``unavailable``, or
            ``failed``. A missing record and one outside the scope are both
            ``unavailable``, with the same detail.
        record: What was inspected, or None.
        unmatched_scope: Scope entries that matched no stored document.
        detail: Why there is no record, or None.
    """

    status: DiscoveryStatus
    record: RecordT | None = None
    unmatched_scope: list[str] = Field(default_factory=list)
    detail: str | None = None


class EntityInspection(Inspection[InspectedEntity]):
    """One entity. A category that was not requested is None."""

    members: Inventory[EntityMember] | None = None
    same_name: Inventory[SameNameEntity] | None = None
    outgoing: Inventory[DiscoveredRelation] | None = None
    incoming: Inventory[DiscoveredRelation] | None = None
    symmetric: Inventory[DiscoveredRelation] | None = None
    claims_about: Inventory[ClaimRecord] | None = None
    claims_held: Inventory[ClaimRecord] | None = None
    mentions: Inventory[EntityMention] | None = None


class RelationshipInspection(Inspection[DiscoveredRelation]):
    """One stated relation with every quote. Categories not requested are None."""

    parallel: Inventory[DiscoveredRelation] | None = None
    claims: Inventory[QuotedClaim] | None = None


class ClaimInspection(Inspection[InspectedClaim]):
    """One claim with its cited sentences. Categories not requested are None."""

    participants: Inventory[ClaimParticipant] | None = None
    shared: Inventory[SharedClaim] | None = None
