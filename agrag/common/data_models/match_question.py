"""Questions that ask which similar entities are the same thing as one entity."""

from uuid import NAMESPACE_OID, UUID, uuid5

from pydantic import BaseModel, ConfigDict, Field


class MatchCandidate(BaseModel):
    """One entity on a question's list.

    Attributes:
        entity_id: The candidate entity.
        similarity: Cosine similarity of the two names, which orders the list.
    """

    entity_id: UUID
    similarity: float


class MatchQuestion(BaseModel):
    """Which of the listed entities are the same thing as one entity.

    Attributes:
        entity_id: The entity that asks.
        candidates: The similar entities of its type, at most six from a search.
    """

    entity_id: UUID
    candidates: list[MatchCandidate] = Field(min_length=1)


class MatchAnswer(BaseModel):
    """A client answer: the list numbers of the candidates that are the same."""

    model_config = ConfigDict(extra="forbid")

    same: list[int]


class GroupAnswer(BaseModel):
    """A client answer: the numbers of a question, sorted by what they name."""

    model_config = ConfigDict(extra="forbid")

    groups: list[list[int]]
    uncertain: list[int] = Field(default_factory=list)


def match_pair_id(first: UUID, second: UUID) -> UUID:
    """Return the order-independent id of an asked pair."""
    low, high = sorted((first, second), key=str)
    return uuid5(NAMESPACE_OID, f"UNVERIFIED_MATCH:{low}:{high}")
