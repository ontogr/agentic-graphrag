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


class GraphNeedsRebuildError(Exception):
    """The graph was built by an older version and cannot be opened.

    The message says what to do: build a new graph from the documents and leave
    this graph unchanged. The graph is never converted in place.
    """

    def __init__(self) -> None:
        """Say that the graph must be rebuilt and that nothing was changed."""
        super().__init__(
            "this graph was built by an older version and cannot be opened; build a "
            "new graph from its documents and keep this one unchanged"
        )
