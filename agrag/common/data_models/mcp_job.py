"""Models for long-running MCP operations."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from agrag.common.data_models.document_run import DocumentRunStatus
from agrag.common.data_models.owner_readiness import OwnerReadinessState


MCP_JOB_LABEL = "McpJob"


class McpJobState(StrEnum):
    """The lifecycle state of an MCP job."""

    WAITING = "waiting"
    PENDING = "pending"
    RUNNING = "running"
    CANCELLED = "cancelled"
    DONE = "done"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class McpJob(BaseModel):
    """Durable state of one long-running MCP operation."""

    model_config = ConfigDict(frozen=True)

    job_id: str
    kind: str
    document_keys: list[str]
    state: McpJobState
    progress: str = ""
    cancellation_requested: bool = False
    result: dict[str, Any] | None = None
    error: str | None = None
    lease_expires_at_ms: int = Field(default=0, ge=0)


class McpJobReply(McpJob):
    """A job as a tool reply, with the embedding state and the runs it names.

    Attributes:
        embedding: The embedding readiness of the owner that serves the job.
        runs: The run of each document the job names that has one, including
            runs that are complete, so their chunk counts are readable.
    """

    embedding: OwnerReadinessState
    runs: list[DocumentRunStatus] = Field(default_factory=list)
