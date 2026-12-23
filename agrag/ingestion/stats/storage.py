"""Storage-write-stage stats."""

from __future__ import annotations

from pydantic import BaseModel, Field

from agrag.common.data_models.stage_failure import StageFailure


class StorageStats(BaseModel):
    """Storage-write-stage results.

    Attributes:
        nodes_written: Chunk, Entity and Claim nodes together, one aggregate
            count rather than a sub-count per kind, so there is one natural
            accounting point. ``claims_written`` gives the Claim share.
        relationships_written: Domain Relation, MENTIONED_IN, HAS_CLAIM and
            CLAIM_ABOUT edges together.
        claims_written: Claim nodes written.
        failures: Isolated graph-write failures are reported per record and
            capped per call. Conversion, embedding, vector-store, and other
            non-isolatable graph failures can use one stage-level failure.
            The counts include only records that landed.
        failures_total: Failures recorded before capping.
        failures_truncated: Whether ``failures`` was cut to the cap.
    """

    nodes_written: int = 0
    relationships_written: int = 0
    claims_written: int = 0
    failures: list[StageFailure] = Field(default_factory=list)
    failures_total: int = 0
    failures_truncated: bool = False
