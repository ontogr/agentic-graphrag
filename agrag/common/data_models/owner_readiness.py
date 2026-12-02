"""Readiness of a shared graph owner."""

from dataclasses import dataclass
from enum import StrEnum


class OwnerReadinessState(StrEnum):
    """The steps and outcomes of opening a graph for embedding."""

    STARTING = "starting"
    OPENING_STORE = "opening_store"
    MODEL_PREPARING = "model_preparing"
    PLACEMENT_MISMATCH = "placement_mismatch"
    READY = "ready"
    FAILED = "failed"


@dataclass
class OwnerReadiness:
    """The current readiness and any terminal failure for one owner."""

    state: OwnerReadinessState = OwnerReadinessState.STARTING
    cause: str | None = None

    @property
    def embedding_error(self) -> str | None:
        """Return the reason embedding is unavailable, or None when ready."""
        match self.state:
            case OwnerReadinessState.READY:
                return None
            case OwnerReadinessState.PLACEMENT_MISMATCH:
                return self.cause or "the embedding placement does not match"
            case OwnerReadinessState.FAILED:
                return f"embedding model preparation failed: {self.cause}"
            case _:
                return "the embedding model is still preparing; retry when it is ready"
