"""Identity clusters for non-destructive entity resolution."""

from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

from agrag.common.data_models.data_point import DataPoint
from agrag.common.data_models.graph_record import NodeRecord


RESOLVED_ENTITY_LABEL = "ResolvedEntity"
MATCHES_RELATION = "MATCHES"
RESOLVED_AS_RELATION = "RESOLVED_AS"
KEEP_APART_RELATION = "KEEP_APART"


class BlockSource(StrEnum):
    """Who created a keep apart block."""

    USER = "user"
    MODEL = "model"


class MatchBlock(BaseModel):
    """A stored refusal to join two entities.

    Attributes:
        id: The block's stable id.
        first_entity_id: The endpoint with the lower id.
        second_entity_id: The endpoint with the higher id.
        source: Whether a user or the model created the block.
        reason: Optional explanation stored with the block.
        created_at: When the block was created.
    """

    id: UUID
    first_entity_id: UUID
    second_entity_id: UUID
    source: BlockSource
    reason: str | None
    created_at: datetime


class MatchRecord(BaseModel):
    """A stored match decision between two entities.

    Attributes:
        id: The match edge's id.
        first_entity_id: The endpoint with the lower id.
        second_entity_id: The endpoint with the higher id.
        active: Whether the match is currently in force.
        comparator: Name of the comparator that confirmed the match.
        score: Comparator score, when one was reported.
        decided_at: When the match was decided.
    """

    id: UUID
    first_entity_id: UUID
    second_entity_id: UUID
    active: bool
    comparator: str
    score: float | None
    decided_at: datetime


class ResolvedEntity(DataPoint):
    """A cluster of entities that refer to the same thing."""

    label: str
    name: str
    properties: dict[str, object] = Field(default_factory=dict)
    member_ids: list[UUID] = Field(default_factory=list)
    embedding: list[float] | None = None
    vector_sync_status: Literal["pending", "synced", "failed"] = "pending"
    vector_sync_error: str | None = None

    @property
    def embedding_text(self) -> str:
        """Return the text used to embed this resolved entity."""
        description = self.properties.get("description")
        return f"{self.name}: {description}" if description else self.name

    def to_node_record(self) -> NodeRecord:
        """Return this resolved entity as a graph write record."""
        properties: dict[str, object] = {
            **self.properties,
            "name": self.name,
            "label": self.label,
            "member_ids": [str(member_id) for member_id in self.member_ids],
            "created_at": self.created_at.isoformat(),
            "vector_sync_status": self.vector_sync_status,
        }
        if self.embedding is not None:
            properties["embedding"] = self.embedding
        if self.vector_sync_error is not None:
            properties["vector_sync_error"] = self.vector_sync_error
        return NodeRecord(
            id=self.id, labels=[RESOLVED_ENTITY_LABEL], properties=properties
        )
