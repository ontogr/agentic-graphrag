"""Models shared by the client match, description and report work kinds."""

from datetime import UTC, datetime
from enum import StrEnum
from typing import TypedDict
from uuid import UUID

from pydantic import BaseModel, Field


class EnrichmentKind(StrEnum):
    """The client work kinds that enrich stored graph state."""

    MATCH_VERIFICATION = "match_verification"
    DESCRIPTION_MERGE = "description_merge"
    COMMUNITY_REPORT = "community_report"


class PendingItem(TypedDict):
    """One item a client may return a result for."""

    item_id: str
    content_version: str
    input: dict[str, object]


class ItemStatus(StrEnum):
    """What happened when a client result was applied."""

    APPLIED = "applied"
    UNCHANGED = "unchanged"
    STALE = "stale"
    NOT_FOUND = "not_found"
    FAILED = "failed"


class ItemOutcome(TypedDict):
    """The durable result of applying one client work result."""

    item_id: str
    status: ItemStatus
    error: str


class UnverifiedPair(BaseModel):
    """An entity pair resolution left undecided, stored for client review."""

    entity_a_id: UUID
    entity_b_id: UUID
    similarity: float
    comparator: str = "EmbeddingCosine"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
