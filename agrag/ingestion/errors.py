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
    """The graph holds raw entities without extraction ids and must be built again."""

    def __init__(self) -> None:
        """Say why the graph cannot be opened for writing and what to do."""
        super().__init__(
            "this graph stores raw entities without an extraction id, from an older "
            "version; build it again from its documents"
        )
