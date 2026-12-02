"""Models for long-running MCP operations."""

from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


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

    id: str
    kind: str
    document_keys: list[str]
    state: McpJobState
    progress: str = ""
    cancellation_requested: bool = False
    result: dict[str, Any] | None = None
    error: str | None = None
    lease_expires_at: int = Field(default=0, ge=0)
