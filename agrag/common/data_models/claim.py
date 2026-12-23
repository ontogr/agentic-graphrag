"""Claims stored in the graph: statements a chunk makes about its entities."""

import json
from collections.abc import Mapping
from typing import Literal
from uuid import NAMESPACE_OID, UUID, uuid5

from pydantic import BaseModel, Field

from agrag.common.data_models.extraction import (
    ClaimModality,
    ClaimPolarity,
    ExtractedClaim,
)
from agrag.common.data_models.graph_record import NodeRecord, RelationRecord


CLAIM_LABEL = "Claim"
HAS_CLAIM = "HAS_CLAIM"
CLAIM_ABOUT = "CLAIM_ABOUT"
CLAIM_FULLTEXT_PROPERTIES = ("text",)


class Claim(BaseModel):
    """One claim of one chunk version, linked to the entities it names.

    A claim belongs to the chunk that states it, and it is visible exactly when
    that chunk is. Claims of different chunks are never merged, and claims take
    no part in entity resolution.

    Attributes:
        id: The claim id, derived from every field below except the embedding.
        chunk_id: The id of the chunk that states the claim.
        document_node_id: The id of the chunk's document.
        text: The claim as the extractor worded it.
        polarity: Whether the claim is affirmed or negated.
        modality: How the passage presents the claim.
        span_starts: The start offset in the chunk text of each cited sentence.
        span_ends: The end offset in the chunk text of each cited sentence.
        about_ids: The ids of the entities the claim is about, sorted. The graph
            stores them as ``CLAIM_ABOUT`` edges, so a claim read from its node
            alone has none.
        holder_id: The id of the entity that says, believes, plans or attempts
            the claim, or None. Stored on the edge like ``about_ids``.
        embedding: The claim's vector when the graph stores it, else None.
    """

    id: UUID
    chunk_id: UUID
    document_node_id: UUID
    text: str
    polarity: ClaimPolarity
    modality: ClaimModality
    span_starts: list[int]
    span_ends: list[int]
    about_ids: list[UUID] = Field(default_factory=list)
    holder_id: UUID | None = None
    embedding: list[float] | None = Field(default=None, repr=False)

    @classmethod
    def from_extracted(
        cls,
        claim: ExtractedClaim,
        *,
        document_node_id: UUID,
        entity_ids: Mapping[int, UUID],
    ) -> "Claim | None":
        """Return the stored claim of an extracted one, or None.

        Args:
            claim: The extracted claim. Its indexes point into the batch's
                mentions.
            document_node_id: The id of the document of the claim's chunk.
            entity_ids: The entity id each mention index resolved to.

        Returns:
            The claim, or None when any mention it names, including its holder,
            resolved to no entity. A claim is never kept with fewer links than
            it was extracted with.
        """
        indexes = [*claim.about_indexes]
        if claim.holder_index is not None:
            indexes.append(claim.holder_index)
        if any(index not in entity_ids for index in indexes):
            return None
        about_ids = sorted(
            {entity_ids[index] for index in claim.about_indexes}, key=str
        )
        holder_id = (
            entity_ids[claim.holder_index] if claim.holder_index is not None else None
        )
        canonical = json.dumps(
            {
                "chunk_id": str(claim.chunk_id),
                "text": claim.text,
                "spans": [list(span) for span in sorted(claim.spans)],
                "polarity": claim.polarity,
                "modality": claim.modality,
                "about_ids": [str(entity_id) for entity_id in about_ids],
                "holder_id": str(holder_id) if holder_id is not None else None,
            },
            sort_keys=True,
        )
        return cls(
            id=uuid5(NAMESPACE_OID, f"claim:{canonical}"),
            chunk_id=claim.chunk_id,
            document_node_id=document_node_id,
            text=claim.text,
            polarity=claim.polarity,
            modality=claim.modality,
            span_starts=[start for start, _ in sorted(claim.spans)],
            span_ends=[end for _, end in sorted(claim.spans)],
            about_ids=about_ids,
            holder_id=holder_id,
        )

    @property
    def spans(self) -> list[tuple[int, int]]:
        """Return the cited sentence offsets in the chunk text, in order."""
        return list(zip(self.span_starts, self.span_ends, strict=True))

    def to_node_record(self) -> NodeRecord:
        """Return the node record that stores this claim."""
        properties: dict[str, object] = {
            "id": str(self.id),
            "chunk_id": str(self.chunk_id),
            "document_node_id": str(self.document_node_id),
            "text": self.text,
            "polarity": self.polarity,
            "modality": self.modality,
            "span_starts": self.span_starts,
            "span_ends": self.span_ends,
        }
        if self.embedding is not None:
            properties["embedding"] = self.embedding
        return NodeRecord(id=self.id, labels=[CLAIM_LABEL], properties=properties)

    def relation_records(self) -> list[RelationRecord]:
        """Return the ownership edge and one entity edge per linked entity.

        An entity that the claim is about and that also holds it gets one edge
        with both flags set, so two roles never compete for one edge id.
        """
        records = [
            RelationRecord(
                id=uuid5(NAMESPACE_OID, f"{HAS_CLAIM}:{self.chunk_id}:{self.id}"),
                type=HAS_CLAIM,
                start_id=self.chunk_id,
                end_id=self.id,
                properties={},
            )
        ]
        linked_ids = set(self.about_ids)
        if self.holder_id is not None:
            linked_ids.add(self.holder_id)
        linked = sorted(linked_ids, key=str)
        records.extend(
            RelationRecord(
                id=uuid5(NAMESPACE_OID, f"{CLAIM_ABOUT}:{self.id}:{entity_id}"),
                type=CLAIM_ABOUT,
                start_id=self.id,
                end_id=entity_id,
                properties={
                    "about": entity_id in self.about_ids,
                    "holder": entity_id == self.holder_id,
                },
            )
            for entity_id in linked
        )
        return records


class ClaimSource(BaseModel):
    """One fetchable source run of a claim.

    Attributes:
        evidence_id: A span id for one contiguous run of cited sentences. When the
            run's offsets cannot be checked against the document text, the id of
            the owning chunk instead.
        exact: True for a span id, False for the chunk fallback.
    """

    evidence_id: str
    exact: bool


class ClaimParticipant(BaseModel):
    """An entity that a claim links. A holder is not a participant by itself.

    Attributes:
        stored_id: The entity the claim is stored on.
        entity_id: The id that shows the matched group of that entity.
        name: The name the group is shown by.
        label: The effective schema type.
        roles: ``about`` when the claim is about it, ``holder`` when it says,
            believes, plans or attempts the claim.
    """

    stored_id: str
    entity_id: str
    name: str
    label: str
    roles: list[Literal["about", "holder"]]


class ClaimRecord(BaseModel):
    """One visible claim, with the passage that states it.

    Attributes:
        claim_id: The id of the claim.
        text: The claim as the extractor worded it.
        polarity: Whether the claim is affirmed or negated.
        modality: How the passage presents the claim.
        document_key: The key of the document that states the claim.
        version_id: The id of the document version that states it, or None when the
            graph stores none.
        title: The title of that document.
        chunk_evidence_id: The evidence id of the whole passage that owns the claim.
        sources: The fetchable source runs of the cited sentences.
        entity_ids: The ids of the visible entities the claim is about, sorted.
        holder_id: The id of the entity that holds the claim, or None when the claim
            has no holder that is visible.
        participants: The same entities and holder with their names, by stored id.
    """

    claim_id: str
    text: str
    polarity: ClaimPolarity
    modality: ClaimModality
    document_key: str
    version_id: str | None = None
    title: str
    chunk_evidence_id: str
    sources: list[ClaimSource]
    entity_ids: list[str]
    holder_id: str | None
    participants: list[ClaimParticipant] = Field(default_factory=list)
