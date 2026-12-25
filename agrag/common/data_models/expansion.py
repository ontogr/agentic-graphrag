"""Models for the immediate connections of one entity, relation, claim or passage.

A connection joins the record that was asked about to one other record. Nothing
is followed any further, and nothing is inferred: two records that share a
passage or an entity are not connected by that alone. No model here holds the
text of a passage. Fetch its id to read it.
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from agrag.common.data_models.claim import ClaimParticipant
from agrag.common.data_models.evidence import EvidenceLocation, VersionStatus
from agrag.common.data_models.extraction import ClaimModality, ClaimPolarity
from agrag.common.data_models.inspection import Inspection, Inventory


class RecordKind(StrEnum):
    """The kinds of record that a connection can join."""

    ENTITY = "entity"
    RELATIONSHIP = "relationship"
    CLAIM = "claim"
    PASSAGE = "passage"
    DOCUMENT = "document"


class ConnectionKind(StrEnum):
    """What joins two records. A kind has the same name seen from either side.

    Attributes:
        ASSERTION: Entity and entity. A passage states a relation between them.
        ENDPOINT: Relation and entity. The entity is one end of the relation.
        PARTICIPANT: Claim and entity. The claim is about the entity.
        HOLDER: Claim and entity. The entity says, believes, plans or attempts the
            claim. It need not have seen what the claim describes.
        MENTION: Passage and entity. The passage names the entity.
        MEMBER: Entity and stored entity. Resolution joined them into one.
        SUPPORT: Passage and relation. The passage states the relation.
        CLAIM: Passage and claim. The passage makes the claim.
        DOCUMENT: Passage and document. The passage is part of it.
        PREVIOUS: Passage and the passage before it in the same document version.
        NEXT: Passage and the passage after it in the same document version.
    """

    ASSERTION = "assertion"
    ENDPOINT = "endpoint"
    PARTICIPANT = "participant"
    HOLDER = "holder"
    MENTION = "mention"
    MEMBER = "member"
    SUPPORT = "support"
    CLAIM = "claim"
    DOCUMENT = "document"
    PREVIOUS = "previous"
    NEXT = "next"


class Direction(StrEnum):
    """Which asserted relations of an entity to return. Symmetric ones always are."""

    OUTGOING = "outgoing"
    INCOMING = "incoming"
    BOTH = "both"


class _Address(BaseModel):
    """What every reference to a record holds, besides its kind.

    Attributes:
        id: An existing id. For an entity, any member or the resolved entity. For a
            passage, its evidence id, or a source span that lies in one passage. For
            a document, its key.
        stored_id: For an entity in a connection, the stored entity that the
            connection is written on. ``id`` then shows its matched group.
    """

    id: str
    stored_id: str | None = None


class RecordKey(_Address):
    """The address of a record. Any record of an expansion can be expanded in turn.

    Attributes:
        kind: The kind of the record.
    """

    kind: RecordKind


class EntityRef(_Address):
    """An entity.

    Attributes:
        name: The name its matched group is shown by. For a member, its own name.
        other_names: Every other visible name of the group. Empty for a member.
        label: The effective schema type of the group.
        aliases: Other names that passages give a member. Only set for a member.
        description: The description of a member or of the expanded entity.
        properties: The other stored schema properties. Only set for the expanded
            entity.
        current: Whether a current passage mentions it. Only set for a member and for
            the expanded entity. When it is False, the name and description come from
            a superseded version.
    """

    kind: Literal[RecordKind.ENTITY] = RecordKind.ENTITY
    name: str
    other_names: list[str] = Field(default_factory=list)
    label: str
    aliases: list[str] = Field(default_factory=list)
    description: str | None = None
    properties: dict[str, object] | None = None
    current: bool | None = None


class RelationshipRef(_Address):
    """A stated relation. Relations that repeat a fact keep their own ids.

    Attributes:
        relation_type: The schema type.
        meaning: The type's description in the schema.
        symmetric: Whether the relation holds in both directions.
        mirror_id: The id of the same relation stored in the other direction, or None.
        source: The stored start.
        target: The stored end.
        properties: The other stored fields.
    """

    kind: Literal[RecordKind.RELATIONSHIP] = RecordKind.RELATIONSHIP
    relation_type: str
    meaning: str
    symmetric: bool
    mirror_id: str | None = None
    source: EntityRef
    target: EntityRef
    properties: dict[str, object] = Field(default_factory=dict)


class ClaimRef(_Address):
    """A claim. It is what a passage says, and not a fact by itself.

    Attributes:
        text: The claim as the extractor worded it.
        polarity: Whether the claim is affirmed or negated.
        modality: How the passage presents the claim.
        entity_ids: The stored ids of the visible entities it is about.
        holder_id: The stored id of the visible entity that holds it, or None.
        participants: The same entities and holder with their names.
    """

    kind: Literal[RecordKind.CLAIM] = RecordKind.CLAIM
    text: str
    polarity: ClaimPolarity
    modality: ClaimModality
    entity_ids: list[str]
    holder_id: str | None
    participants: list[ClaimParticipant] = Field(default_factory=list)


class PassageRef(_Address):
    """A passage, without its text.

    Attributes:
        document_key: The key of its document.
        version_id: The id of the document version it was read from, when stored.
        location: Its offsets or pages.
        heading_path: The headings above it, from the outermost to the innermost.
        version_status: Whether it belongs to the latest ingest of the document.
    """

    kind: Literal[RecordKind.PASSAGE] = RecordKind.PASSAGE
    document_key: str
    version_id: str | None = None
    location: EvidenceLocation
    heading_path: list[str] = Field(default_factory=list)
    version_status: VersionStatus = VersionStatus.LATEST_INGEST


class DocumentRef(_Address):
    """One version of a document. It cannot be expanded.

    Attributes:
        title: The title of the document.
        content_hash: The content hash of the version.
        version_id: The id of the version, when stored.
        version_status: Whether this is the latest ingest.
    """

    kind: Literal[RecordKind.DOCUMENT] = RecordKind.DOCUMENT
    title: str
    content_hash: str
    version_id: str | None
    version_status: VersionStatus


RecordRef = Annotated[
    EntityRef | RelationshipRef | ClaimRef | PassageRef | DocumentRef,
    Field(discriminator="kind"),
]


class SourceRef(BaseModel):
    """Where a passage states a connection.

    Attributes:
        evidence_id: The exact span, or the whole passage when no exact place is
            known. Fetch it to read the words.
        exact: Whether ``evidence_id`` is the exact span.
        passage_id: The evidence id of the whole passage.
        document_key: The key of the document.
        version_id: The id of the document version it was read from, when stored.
        quote: The stored words that state a relation, or None.
    """

    evidence_id: str
    exact: bool
    passage_id: str
    document_key: str
    version_id: str | None = None
    quote: str | None = None


class Connection(BaseModel):
    """One link between the expanded record and another.

    Attributes:
        kind: What joins them.
        basis: ``assertion`` for a relation that a passage states and for its ends.
            ``claim`` for an entity that a claim names, where the polarity, modality
            and holder of the claim decide what is said. ``navigation`` for a link
            that helps to find records and says nothing about the world.
        orientation: ``outgoing`` when the link runs from the origin to the target,
            ``incoming`` when it runs the other way, or ``symmetric``. Links run from
            the source to the target of a relation, from a passage to what it names,
            states or claims, from a claim to its entities, from a document to its
            passages, from an entity to its members, and in reading order.
        origin: The expanded record, with the stored entity that carries the link.
        target: The other record.
        role: For an end of a relation, which end it is as stored.
        backing: The relation or claim that holds the link, or None when the link is
            not part of one.
        stored_edge: The type of the graph edge between the two stored records, or
            None when the link is read from a property or through another node.
        sources: Every visible place that states the link. Empty when the link is
            not a statement of a passage.
    """

    kind: ConnectionKind
    basis: Literal["assertion", "claim", "navigation"]
    orientation: Literal["outgoing", "incoming", "symmetric"]
    origin: RecordKey
    target: RecordRef
    role: Literal["source", "target"] | None = None
    backing: RecordKey | None = None
    stored_edge: str | None = None
    sources: list[SourceRef] = Field(default_factory=list)


class Expansion(Inspection[RecordRef]):
    """The immediate connections of one record, one complete list for each kind.

    A kind that was not requested, or that the record cannot have, is None. A kind is
    ``unavailable`` when the passage is not current, because only current passages
    state anything.
    """

    assertion: Inventory[Connection] | None = None
    endpoint: Inventory[Connection] | None = None
    participant: Inventory[Connection] | None = None
    holder: Inventory[Connection] | None = None
    mention: Inventory[Connection] | None = None
    member: Inventory[Connection] | None = None
    support: Inventory[Connection] | None = None
    claim: Inventory[Connection] | None = None
    document: Inventory[Connection] | None = None
    previous: Inventory[Connection] | None = None
    next: Inventory[Connection] | None = None
