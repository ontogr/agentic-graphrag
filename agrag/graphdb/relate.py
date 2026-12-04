"""Embedded graph storage using Relate."""

import asyncio
import filecmp
import logging
import os
import re
import shutil
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractAsyncContextManager, asynccontextmanager, nullcontext
from contextvars import ContextVar
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock
from typing import Any, BinaryIO, TypeVar
from uuid import UUID

import relate
from opentelemetry.trace import SpanKind, Tracer

from agrag.common.data_models.cutover_job import CUTOVER_JOB_LABEL
from agrag.common.data_models.graph_record import DeferredWrites, UpsertResult
from agrag.common.data_models.index_record import IndexInfo, SearchCall
from agrag.common.data_models.vector_record import Distance
from agrag.cypher.entities import NODE_IDENTITY_LABEL, PENDING_TAGGED_NODE_LABELS
from agrag.cypher.schema import (
    candidate_id_constraint_query,
    candidate_key_index_query,
    candidate_state_index_query,
    cutover_job_document_key_constraint_query,
    cutover_job_state_index_query,
    fulltext_index_name,
    fulltext_index_query,
    list_indexes_query,
    merge_alias_constraint_query,
    merge_key_constraint_query,
    node_id_constraint_query,
    pending_node_index_query,
    pending_relation_index_query,
    relation_id_constraint_query,
    unique_constraint_query,
    vector_index_name,
    vector_index_query,
)
from agrag.embedding.errors import EmbeddingDimensionMismatchError
from agrag.graphdb.base import GraphStoreTransaction
from agrag.graphdb.cypher_store import (
    CypherGraphStore,
    _run_fenced_write,
    query_parameter_attributes,
)
from agrag.graphdb.errors import (
    GraphStoreBusyError,
    GraphStoreConstraintViolationError,
    GraphStoreError,
    GraphStoreWriteConflictError,
)
from agrag.graphdb.location import ensure_graph_dir
from agrag.graphdb.neo4j import scoped_subqueries
from agrag.graphdb.settings import RelateSettings
from agrag.observability import DB_NAMESPACE, DB_QUERY_TEXT, DB_SYSTEM_NAME


if os.name == "nt":
    import msvcrt
else:
    import fcntl


_T = TypeVar("_T")
_LOGGER = logging.getLogger(__name__)
_OPEN_LOCK = Lock()
_DURABILITY_ENV = "RELATE_DURABILITY_MODE"
_SCHEMA_WRITE = re.compile(
    r"^\s*(CREATE|DROP)\s+(?:(?:RANGE|VECTOR|FULLTEXT|TEXT|POINT|LOOKUP)\s+)?"
    r"(?:CONSTRAINT|INDEX)\b",
    re.IGNORECASE,
)
_STABLE_VERSION = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")
_SCHEMA_EXISTS = {
    "semantic error: ConstraintAlreadyExists",
    "semantic error: EquivalentConstraintAlreadyExists",
    "semantic error: IndexAlreadyExists",
}


def _lock_file(path: Path, directory: Path) -> BinaryIO:
    """Keep other agrag writers out while a graph is open or being upgraded."""
    handle = path.open("a+b")
    try:
        if os.name == "nt":
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        if isinstance(exc, BlockingIOError) or os.name == "nt":
            raise GraphStoreBusyError(f"graph busy: {directory}") from exc
        raise
    return handle


def _backup_before_upgrade(directory: Path, marker: Path, current: str) -> None:
    """Verify a copy of an older graph before opening it with a newer engine."""
    if not marker.exists():
        return
    previous = marker.read_text(encoding="utf-8").strip()
    if not all(_STABLE_VERSION.fullmatch(v) for v in (previous, current)):
        raise GraphStoreError("Relate upgrades require stable engine versions")
    if tuple(map(int, previous.split("."))) > tuple(map(int, current.split("."))):
        raise GraphStoreError(
            f"graph at {directory} uses Relate {previous}. "
            f"Installed version is {current}"
        )
    if previous == current:
        return

    backup = directory / f"relate-backup-{previous}"
    if not backup.exists():
        source = directory / "relate"
        native_lock = source / ".relate.lock"
        with (
            _lock_file(native_lock, directory) as locked_file,
            TemporaryDirectory(dir=directory) as staging,
        ):
            copy = Path(staging) / "backup"
            database_copy = copy / "relate"
            shutil.copytree(
                source,
                database_copy,
                ignore=lambda path, _names: (
                    [native_lock.name] if Path(path) == source else []
                ),
            )
            shutil.copy2(marker, copy / marker.name)
            # The lock file also records the storage role. Read it through the
            # locked handle so the copy works with mandatory locks on Windows.
            locked_file.seek(0)
            role = locked_file.read()
            copied_lock = database_copy / native_lock.name
            copied_lock.write_bytes(role)
            if copied_lock.read_bytes() != role:
                raise GraphStoreError(f"could not verify backup of {native_lock}")
            for path in source.rglob("*"):
                if (
                    path != native_lock
                    and path.is_file()
                    and not filecmp.cmp(
                        path, database_copy / path.relative_to(source), shallow=False
                    )
                ):
                    raise GraphStoreError(f"could not verify backup of {path}")
            copy.rename(backup)
    _LOGGER.warning("Relate %s graph backup at %s", previous, backup)


class RelateGraphStore(CypherGraphStore):
    """A file-backed store with one Relate connection and serial transactions.

    Register relationship types before using them in a transaction. The store
    provisions their constraints before the callback starts. A running native
    statement cannot be interrupted, so cancellation waits for it to finish.
    """

    rolls_back_failed_transactions = True
    fulltext_uses_plain_terms = True

    def __init__(
        self, *, settings: RelateSettings, tracer: Tracer | None = None
    ) -> None:
        """Set the graph directory and tracer."""
        super().__init__(tracer=tracer)
        self._settings = settings
        self._directory: Path | None = None
        self._connection: relate.Connection | None = None
        self._directory_lock: BinaryIO | None = None
        self._executor: ThreadPoolExecutor | None = None
        self._gate = asyncio.Lock()
        self._lease: tuple[asyncio.Task[Any] | None, object] | None = None
        self._lease_token: ContextVar[object | None] = ContextVar(
            "relate_lease", default=None
        )
        self._in_transaction = False
        self._ready_schema: set[str] = set()

    @property
    def graph_dir(self) -> Path:
        """The project graph folder this store uses, resolved from its settings."""
        if self._directory is not None:
            return self._directory
        return ensure_graph_dir(self._settings.graph_dir)

    async def connect(self) -> None:
        """Open the local database with full durability.

        Raises:
            GraphStoreBusyError: Another writer has the graph open.
        """
        async with self._hold():
            if self._connection is not None:
                return
            self._directory = ensure_graph_dir(self._settings.graph_dir)
            self._executor = ThreadPoolExecutor(
                max_workers=1, thread_name_prefix="relate"
            )
            try:
                await self._call(self._open, self._directory)
            except BaseException:
                await self._close_under_lock()
                raise

    async def close(self) -> None:
        """Close the connection and release the graph directory."""
        async with self._hold():
            if self._in_transaction:
                raise GraphStoreError("cannot close Relate inside a transaction")
            await self._close_under_lock()

    def session(self) -> AbstractAsyncContextManager["RelateGraphStore"]:
        """Return the store as an async session without exposing the connection."""
        return nullcontext(self)

    async def execute_read(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        """Return plain result rows, with an optional timeout in seconds."""
        async with self._hold():
            with self._tracer.start_as_current_span(
                "agrag.graphdb.execute_read",
                kind=SpanKind.CLIENT,
                attributes=self._query_attributes(query, parameters),
            ):
                return await self._call(self._query, query, parameters or {}, timeout)

    async def execute_write(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Run a write, checking the Cutover Job lease in the same transaction."""
        async with self._hold():
            with self._tracer.start_as_current_span(
                "agrag.graphdb.execute_write",
                kind=SpanKind.CLIENT,
                attributes=self._query_attributes(query, parameters),
            ):
                params = parameters or {}
                schema_write = _SCHEMA_WRITE.match(query)
                if schema_write is not None:
                    if self._in_transaction or params.get("pending_job_id") is not None:
                        raise GraphStoreError(
                            "Relate schema changes require autocommit"
                        )
                    if schema_write[1].upper() == "DROP":
                        self._ready_schema.clear()
                    return await self._call(self._query, query, params)

                async def run_write() -> list[dict[str, Any]]:
                    return await _run_fenced_write(self._run, query, params)

                if self._in_transaction:
                    return await run_write()
                return await self._transaction(run_write)

    async def run_in_transaction(
        self, work: Callable[[GraphStoreTransaction], Awaitable[_T]]
    ) -> _T:
        """Run a callback once, then commit or roll back its writes."""
        async with self._hold():
            if self._in_transaction:
                raise GraphStoreError("Relate does not support nested transactions")
            with self._tracer.start_as_current_span("agrag.graphdb.transaction"):
                await self._ensure_base_schema()
                for rel_type in sorted(self._known_relation_types):
                    await self._ensure_relation_constraint(rel_type)
                return await self._transaction(lambda: work(self))

    async def setup_constraints(self) -> None:
        """Create identity constraints and indexes for known graph types."""
        await self._ensure_base_schema()
        for label in sorted(await self._all_labels()):
            await self._ensure_schema(
                node_id_constraint_query(label), merge_key_constraint_query(label)
            )
        for rel_type in sorted(await self._all_relation_types()):
            await self._ensure_relation_constraint(rel_type)

    async def setup_indexes(self) -> None:
        """Use the indexes already created by schema setup."""

    async def ensure_unique_constraint(
        self, *, label: str, properties: Sequence[str]
    ) -> None:
        """Make a combination of node properties unique."""
        await self._ensure_schema(unique_constraint_query(label, properties))

    async def ensure_vector_index(
        self, *, label: str, vector_property: str, dimensions: int, distance: Distance
    ) -> None:
        """Create a vector index and verify its dimensions and similarity."""
        await self._ensure_schema(
            vector_index_query(label, vector_property, dimensions, distance),
        )
        self._known_labels.add(label)
        name = vector_index_name(label, vector_property)
        for row in await self.execute_read(list_indexes_query()):
            if row["name"] != name:
                continue
            config = row["options"]["indexConfig"]
            expected = config["vector.dimensions"]
            if expected != dimensions:
                raise EmbeddingDimensionMismatchError(
                    expected=expected, actual=dimensions
                )
            similarity = config["vector.similarity_function"].lower()
            if similarity != ("euclidean" if distance == Distance.EUCLID else "cosine"):
                raise ValueError(f"vector index {name} already uses {similarity}")

    async def ensure_fulltext_index(
        self, *, label: str, properties: Sequence[str]
    ) -> None:
        """Create an index over the given text properties."""
        await self._ensure_schema(fulltext_index_query(label, properties))
        self._known_labels.add(label)

    async def list_indexes(self, *, timeout: float | None = None) -> list[IndexInfo]:
        """Return the indexes in the database and their readiness."""
        return [
            IndexInfo(
                name=row["name"],
                state=row["state"],
                population_percent=row["populationPercent"],
                type=row["type"],
                labels=list(row["labelsOrTypes"] or []),
                properties=list(row["properties"] or []),
                dimensions=(row["options"] or {})
                .get("indexConfig", {})
                .get("vector.dimensions"),
            )
            for row in await self.execute_read(list_indexes_query(), timeout=timeout)
        ]

    async def fulltext_search_call(
        self, *, label: str, properties: Sequence[str]
    ) -> SearchCall:
        """Build a call to the native full-text index."""
        return SearchCall(
            "CALL db.index.fulltext.queryNodes($index, $fulltext_terms, "
            "{limit: $k}) YIELD node, score",
            {"index": fulltext_index_name(label, properties)},
        )

    async def vector_search_call(
        self, *, label: str, vector_property: str
    ) -> SearchCall:
        """Build a call to the native vector index."""
        return SearchCall(
            "CALL db.index.vector.queryNodes($index, $k, $vector) YIELD node, score",
            {"index": vector_index_name(label, vector_property)},
        )

    @asynccontextmanager
    async def _hold(self) -> AsyncGenerator[None]:
        """Keep statements from other tasks out of an open transaction."""
        task = asyncio.current_task()
        if self._lease is not None:
            holder, token = self._lease
            if task is holder:
                yield
                return
            if self._lease_token.get() is token:
                raise GraphStoreError(
                    "Relate transaction calls must use the callback task"
                )
        async with self._gate:
            lease_token = object()
            self._lease = (task, lease_token)
            context_token = self._lease_token.set(lease_token)
            try:
                yield
            finally:
                self._lease_token.reset(context_token)
                self._lease = None

    async def _call(
        self,
        call: Callable[..., _T],
        *args: Any,
        must_run: bool = False,
        commit: bool = False,
    ) -> _T:
        """Cancel queued work and wait for a started call before releasing the gate."""
        if self._executor is None:
            raise GraphStoreError("connect the Relate graph before using it")
        submitted = self._executor.submit(call, *args)
        future = asyncio.wrap_future(submitted)
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError as cancelled:
            if not must_run and submitted.cancel():
                raise
            if commit:
                cancelled.add_note(
                    "Relate commit outcome is unknown. Check persisted state."
                )
            # A second cancellation must still leave time for the native call to finish.
            while not future.done():
                try:
                    await asyncio.shield(future)
                except asyncio.CancelledError:
                    continue
                except BaseException:
                    break
            if not future.cancelled():
                future.exception()
            raise
        except relate.IntegrityError as exc:
            if getattr(exc, "kind", None) == "ConstraintViolation" or str(
                exc
            ).startswith("semantic error: ConstraintValidationFailed:"):
                raise GraphStoreConstraintViolationError(str(exc)) from exc
            raise

    def _open(self, directory: Path) -> None:
        """Open the database on the worker after checking its format version."""
        self._directory_lock = _lock_file(directory / "relate.lock", directory)
        marker = directory / "relate-version"
        current = version("relate-db")
        _backup_before_upgrade(directory, marker, current)
        with _OPEN_LOCK:
            previous = os.environ.get(_DURABILITY_ENV)
            if previous not in (None, "full"):
                raise GraphStoreError(f"{_DURABILITY_ENV} must be full")
            os.environ[_DURABILITY_ENV] = "full"
            try:
                self._connection = relate.connect(str(directory / "relate"))
            except relate.OperationalError as exc:
                if "storage locked" in str(exc).lower():
                    raise GraphStoreBusyError(f"graph busy: {directory}") from exc
                raise
            finally:
                if previous is None:
                    del os.environ[_DURABILITY_ENV]
                else:
                    os.environ[_DURABILITY_ENV] = previous
        temporary = marker.with_suffix(".tmp")
        temporary.write_text(f"{current}\n", encoding="utf-8")
        temporary.replace(marker)

    async def _close_under_lock(self) -> None:
        """Close on the worker even if the caller has been cancelled."""
        if self._executor is None:
            return
        try:
            await self._call(self._close, must_run=True)
        finally:
            self._executor.shutdown()
            self._executor = None
            self._ready_schema.clear()

    def _close(self) -> None:
        """Close the connection before releasing exclusive directory access."""
        try:
            if self._connection is not None:
                self._connection.close()
        finally:
            self._connection = None
            if self._directory_lock is not None:
                self._directory_lock.close()
                self._directory_lock = None

    def _set_autocommit(self, value: bool) -> None:
        """Change autocommit on the connection thread."""
        if self._connection is None:
            raise GraphStoreError("connect the Relate graph before using it")
        self._connection.autocommit = value

    def _settle_transaction(self, *, commit: bool) -> None:
        """Restore autocommit only after the transaction has ended."""
        if self._connection is None:
            return
        if commit:
            self._connection.commit()
        else:
            self._connection.rollback()
        self._connection.autocommit = True

    async def _transaction(self, work: Callable[[], Awaitable[_T]]) -> _T:
        """Roll back any unfinished work before another task can use the connection."""
        self._in_transaction = True
        try:
            await self._call(self._set_autocommit, False)
            result = await work()
            await self._call(lambda: self._settle_transaction(commit=True), commit=True)
            return result
        except BaseException:
            await self._call(
                lambda: self._settle_transaction(commit=False), must_run=True
            )
            raise
        finally:
            self._in_transaction = False

    def _query(
        self, query: str, parameters: Mapping[str, Any], timeout: float | None = None
    ) -> list[dict[str, Any]]:
        """Materialize rows and restore the statement timeout on the worker."""
        connection = self._connection
        if connection is None:
            raise GraphStoreError("connect the Relate graph before using it")
        previous = connection.statement_timeout
        if timeout is not None:
            connection.statement_timeout = timeout
        try:
            cursor = connection.execute(scoped_subqueries(query), dict(parameters))
            try:
                return (
                    [row.data() for row in cursor.fetchall()]
                    if cursor.description
                    else []
                )
            finally:
                cursor.close()
        finally:
            if timeout is not None:
                connection.statement_timeout = previous

    async def _run(
        self, query: str, parameters: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        """Run one statement within the current lease."""
        return await self._call(self._query, query, parameters)

    def _query_attributes(
        self, query: str, parameters: Mapping[str, Any] | None
    ) -> dict[str, Any]:
        """Build trace attributes without including vector or search values."""
        return {
            DB_SYSTEM_NAME: "relate",
            DB_NAMESPACE: str(self._directory),
            DB_QUERY_TEXT: query,
            "agrag.transactional": self._in_transaction,
            **query_parameter_attributes(parameters),
        }

    async def _ensure_schema(self, *queries: str) -> None:
        """Cache each schema statement after its autocommit write succeeds."""
        async with self._hold():
            for query in queries:
                if query in self._ready_schema:
                    continue
                if self._in_transaction:
                    raise GraphStoreError(
                        "register relationship types and provision schema before "
                        "starting a Relate transaction"
                    )
                try:
                    await self.execute_write(query)
                except relate.OperationalError as exc:
                    if str(exc) not in _SCHEMA_EXISTS:
                        raise
                self._ready_schema.add(query)

    async def _ensure_base_schema(self) -> None:
        """Provision the schema used by cutover and candidate writes."""
        await self._ensure_identity_constraint()
        await self._ensure_candidate_schema()
        await self._ensure_schema(
            merge_alias_constraint_query(),
            cutover_job_document_key_constraint_query(),
            cutover_job_state_index_query(),
            node_id_constraint_query(CUTOVER_JOB_LABEL),
            *(pending_node_index_query(label) for label in PENDING_TAGGED_NODE_LABELS),
        )

    async def _ensure_identity_constraint(self) -> None:
        """Make node ids unique across every node label."""
        await self._ensure_schema(node_id_constraint_query(NODE_IDENTITY_LABEL))

    async def _ensure_relation_constraint(self, rel_type: str) -> None:
        """Make relationship ids unique within one type."""
        await self._ensure_schema(
            relation_id_constraint_query(rel_type),
            pending_relation_index_query(rel_type),
        )

    async def _ensure_candidate_schema(self) -> None:
        """Provision the indexes and constraints used by candidate writes."""
        await self._ensure_schema(
            candidate_id_constraint_query(),
            candidate_key_index_query(),
            candidate_state_index_query(),
        )

    async def _batch_write(
        self,
        query: str,
        records: Sequence[dict[str, Any]],
        batch_size: int,
        *,
        require_returned_ids: bool = False,
        deferred: DeferredWrites | None = None,
        pending_job_id: UUID | None = None,
    ) -> UpsertResult:
        """Isolate bad records only when each batch can roll back independently."""
        if (
            not self._in_transaction
            or self._lease is None
            or (self._lease[0] is not asyncio.current_task())
        ):
            return await super()._batch_write(
                query,
                records,
                batch_size,
                require_returned_ids=require_returned_ids,
                deferred=deferred,
                pending_job_id=pending_job_id,
            )
        outcome = UpsertResult()
        fence = {"pending_job_id": str(pending_job_id)} if pending_job_id else {}
        for start in range(0, len(records), batch_size):
            batch = records[start : start + batch_size]
            rows = await self.execute_write(query, {"records": batch, **fence})
            if deferred is None and any(row.get("written") is False for row in rows):
                raise GraphStoreWriteConflictError(
                    "write reached a row held by an in-flight job"
                )
            outcome.written += self._settle_rows(
                query,
                batch,
                rows,
                outcome=outcome,
                deferred=deferred,
                require_returned_ids=require_returned_ids,
            )
        return outcome

    @staticmethod
    def _is_record_specific_error(exc: Exception) -> bool:
        """Identify errors that can be isolated to a bad record."""
        return isinstance(exc, GraphStoreConstraintViolationError) or (
            isinstance(exc, relate.DataError)
            and str(exc) == "type error: InvalidPropertyType"
        )

    @staticmethod
    def _is_missing_index_error(exc: Exception) -> bool:
        """Identify a missing vector index."""
        return isinstance(exc, relate.Error) and str(exc).startswith(
            "IndexDoesNotExist:"
        )
