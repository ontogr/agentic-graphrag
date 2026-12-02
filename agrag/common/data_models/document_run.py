"""Names, states and status of the run that saves one document chunk by chunk."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict


DOCUMENT_RUN_LABEL = "DocumentRun"
DOCUMENT_RUN_UNIT_LABEL = "DocumentRunUnit"
MAX_UNIT_ATTEMPTS = 3


class DocumentRunState(StrEnum):
    """Lifecycle state of the run that saves one document.

    Attributes:
        RUNNING: The run still saves chunks, and the open-time resume continues it.
        PAUSED: The run was cancelled. Saved chunks stay, and only an explicit
            resume continues it.
        FAILED: A chunk failed on every attempt. The cause is on the status.
        COMPLETE: Every chunk is saved.
    """

    RUNNING = "running"
    PAUSED = "paused"
    FAILED = "failed"
    COMPLETE = "complete"


class DocumentRunStatus(BaseModel):
    """Progress of the run that saves one document, and the next call that moves it on.

    Attributes:
        document_key: The key of the document the run saves.
        state: The lifecycle state of the run.
        chunks_total: How many chunks the run saves in total.
        chunks_done: How many chunks are saved.
        chunks_left: How many chunks are not saved yet and have not failed.
        chunks_failed: How many chunks failed on every attempt.
        cause: The error message of the failure that stopped the run, or None.
        waiting: Why the run's last attempt could not proceed, or None.
        next_call: The call that moves the run on, or None when it is complete.
    """

    model_config = ConfigDict(frozen=True)

    document_key: str
    state: DocumentRunState
    chunks_total: int
    chunks_done: int
    chunks_left: int
    chunks_failed: int
    cause: str | None = None
    waiting: str | None = None
    next_call: str | None = None

    @property
    def is_unfinished(self) -> bool:
        """Return whether the run has chunks left to save or needs a decision."""
        return self.state is not DocumentRunState.COMPLETE


def build_run_status(
    *,
    document_key: str,
    state: DocumentRunState,
    cause: str | None,
    waiting: str | None,
    units: int,
    done: int,
    failed: int,
) -> DocumentRunStatus:
    """Build the public status of a run from its state and unit counts.

    Args:
        document_key: The key of the document the run saves.
        state: The lifecycle state of the run.
        cause: The message that stopped the run, or None.
        waiting: Why the last attempt could not proceed, or None.
        units: How many chunks the run saves in total.
        done: How many of those chunks are saved.
        failed: How many chunks failed on every attempt.

    Returns:
        The status, with the call that moves the run on.
    """
    if state is DocumentRunState.COMPLETE:
        next_call = None
    elif state is DocumentRunState.RUNNING:
        next_call = (
            f"resume_document_runs(document_key={document_key!r}) or "
            f"cancel_document_run({document_key!r})"
        )
    else:
        next_call = (
            f"resume_document_runs(document_key={document_key!r}) or "
            f"delete_document({document_key!r})"
        )
    return DocumentRunStatus(
        document_key=document_key,
        state=state,
        chunks_total=units,
        chunks_done=done,
        chunks_left=units - done - failed,
        chunks_failed=failed,
        cause=cause,
        waiting=waiting,
        next_call=next_call,
    )
