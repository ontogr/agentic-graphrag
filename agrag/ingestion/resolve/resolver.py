"""Result models for one entity resolution pass."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel


class ResolutionGroup(BaseModel):
    """One set of ExtractedEntity indices resolution decided are the same entity.

    Attributes:
        entity_indices: Indices into the entity list the pass resolved.
            A group of one means resolution found no match for that entity.
    """

    entity_indices: list[int]


class ResolvedMatch(BaseModel):
    """One confirmed non-exact match between two input entity indices.

    Exact-name identity matches group mentions but do not create a match-graph
    edge. Every other confirmed match decision creates one record.
    Similarity retains candidate evidence separately from the score.
    A batch id identifies a model request, when one made the decision.
    """

    left_index: int
    right_index: int
    comparator: str
    score: float | None = None
    reasoning: str | None = None
    decided_at: datetime
    similarity: float | None = None
    batch_id: UUID | None = None


class ResolutionResult(BaseModel):
    """The groups and non-exact evidence of one pass.

    Attributes:
        groups: One group per transitively connected mention set.
        matches: Evidence for every confirmed non-exact pair.
    """

    groups: list[ResolutionGroup]
    matches: list[ResolvedMatch]
