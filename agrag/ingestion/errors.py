"""Errors raised by the ingestion paths."""

from agrag.common.data_models.document_run import DocumentRunStatus


class DocumentRunInProgressError(Exception):
    """A write was refused because the key has a run that is not complete.

    Attributes:
        status: The status of the unfinished run, including the call that
            moves it on.
    """

    def __init__(self, status: DocumentRunStatus) -> None:
        """Describe the unfinished run and the call that moves it on."""
        self.status = status
        super().__init__(
            f"document {status.document_key!r} has an unfinished run "
            f"({status.state}); {status.next_call}"
        )
