"""Models for the passages and the support status of entities.

A supporting passage is an evidence id with its location, and an entity kind says
whether a visible passage mentions the entity.
"""

from enum import StrEnum

from pydantic import BaseModel, Field

from agrag.common.data_models.evidence import (
    EvidenceLocation,
)


class EntityKind(StrEnum):
    """Whether an entity hit has a visible passage that mentions it.

    Attributes:
        SUPPORTED: At least one visible passage in scope mentions the entity.
        UNSUPPORTED: Passages in scope mention the entity, but none of them is
            current. The entity is not a verified fact in the current text.
    """

    SUPPORTED = "supported"
    UNSUPPORTED = "unsupported"


class SupportingPassage(BaseModel):
    """A visible passage that supports an entity or a relation.

    Attributes:
        evidence_id: The evidence id of the passage. Fetch it to read the text.
        document_key: The key of the document the passage belongs to.
        location: The offsets or pages of the passage.
        heading_path: The headings above the passage, from the outermost to the
            innermost. Empty when the passage has none.
        quote: The words of the passage that state the relation it supports. None
            when the passage supports an entity, or when no words were stored.
    """

    evidence_id: str
    document_key: str
    location: EvidenceLocation
    heading_path: list[str] = Field(default_factory=list)
    quote: str | None = None
