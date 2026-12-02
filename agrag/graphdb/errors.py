"""Errors that the graph-store layer raises."""

from uuid import UUID


class GraphStoreError(Exception):
    """The base class for every graph-store error."""


class GraphStoreBusyError(GraphStoreError):
    """Another writer has the embedded graph open."""


class GraphStoreMissingExtraError(GraphStoreError):
    """A graph store exists, but its package extra is not installed.

    Attributes:
        extra: The name of the package extra to install.
    """

    def __init__(self, extra: str) -> None:
        """Bind the missing extra's name to the error."""
        super().__init__(
            f"needs the {extra!r} extra: pip install 'agentic-graphrag[{extra}]'"
        )
        self.extra = extra


class GraphStoreWriteConflictError(GraphStoreError):
    """A write reached a row that an in-flight job owns and no job can defer it.

    Raised inside a transaction when a write without a deferral list finds a
    row tagged by another job, so the caller's transaction rolls back instead
    of changing a row it does not own.
    """


class GraphStoreFenceError(GraphStoreError):
    """A pending write ran for a Cutover Job that no longer holds a live lease.

    The job's lease expired and recovery claimed it, rolled it back, or gave
    the document to a new job. Any row the write tagged is removed by that
    rollback, and the job cannot commit.
    """


class GraphStoreConstraintViolationError(GraphStoreError):
    """A write violated a uniqueness constraint the backend enforces.

    Raised instead of letting the backend's own driver exception propagate,
    so callers can recognize this specific case -- for example, two
    concurrent writers both missing an exact-match lookup and racing to
    create the same ``merge_key`` -- and recover by re-resolving to
    whichever write landed first, rather than treating it as a fatal error.
    """


class GraphStoreAliasConflictError(GraphStoreConstraintViolationError):
    """A merge-key alias a merge tried to claim already names another entity.

    Unlike the base class, this is not surfaced by the backend's own
    uniqueness constraint -- claiming an already-owned alias is a silent
    no-op at the database level (see ``upsert_merge_alias_query``) -- so
    ``apply_merge`` detects it itself from the claim's own return rows and
    raises this instead. For example, one writer creates a canonical entity
    named "Bob" while a concurrent writer separately resolves "Bob" as an
    accepted alias of a different canonical entity named "Robert": neither
    writer's own node merge_key collides, so recovery must come from here,
    not from a constraint violation.

    Attributes:
        conflicts: Every accepted merge_key this claim found already owned,
            mapped to the entity id that owns it.
        owner_job_ids: The Cutover Jobs whose pending aliases caused the
            conflict. Empty when every conflicting alias is committed.
    """

    def __init__(
        self, conflicts: dict[str, str], owner_job_ids: frozenset[UUID]
    ) -> None:
        """Bind the conflicting merge_keys and the jobs that still own them."""
        super().__init__(
            f"merge_key alias already claimed by another entity: {conflicts}"
        )
        self.conflicts = conflicts
        self.owner_job_ids = owner_job_ids


__all__ = [
    "GraphStoreAliasConflictError",
    "GraphStoreBusyError",
    "GraphStoreConstraintViolationError",
    "GraphStoreError",
    "GraphStoreFenceError",
    "GraphStoreMissingExtraError",
    "GraphStoreWriteConflictError",
]
