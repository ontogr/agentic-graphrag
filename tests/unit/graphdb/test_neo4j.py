"""Unit tests for the Neo4j graph-store backend, with a fake driver.

The driver is injected as a fake, so no real Neo4j is required.
"""

import asyncio
from typing import Any
from unittest import mock
from uuid import uuid4

import pytest
from neo4j.exceptions import ConstraintError, CypherSyntaxError, ServiceUnavailable
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)
from opentelemetry.trace import SpanKind, StatusCode

from agrag.common.data_models.graph_record import (
    DeferredWrites,
    NodeRecord,
    RelationRecord,
)
from agrag.cypher.entities import NODE_IDENTITY_LABEL
from agrag.cypher.schema import (
    node_id_constraint_query,
    relation_id_constraint_query,
)
from agrag.graphdb.errors import (
    GraphStoreConstraintViolationError,
    GraphStoreMissingExtraError,
    GraphStoreWriteConflictError,
)
from agrag.graphdb.neo4j import Neo4jGraphStore
from agrag.graphdb.settings import Neo4jSettings


class FakeNeo4jTransaction:
    """A stand-in for the transaction object supplied by the Neo4j driver."""

    def __init__(self) -> None:
        """Create the transaction with an async run mock."""
        result = mock.MagicMock()
        self.rows: list[dict[str, Any]] = []
        result.data = mock.AsyncMock(side_effect=lambda: self.rows)
        self.statements: list[tuple[str, dict[str, Any]]] = []

        async def run(query: str, parameters: dict[str, Any]) -> Any:
            self.statements.append((query, parameters))
            return result

        self.run = mock.AsyncMock(side_effect=run)


class FakeNeo4jSession:
    """A stand-in for a Neo4j async session backed by AsyncMocks."""

    def __init__(self) -> None:
        """Create the session with async mocks for reads, writes, and transactions."""
        self.execute_read = mock.AsyncMock()
        self.transaction = FakeNeo4jTransaction()
        self.execute_write = mock.AsyncMock(side_effect=self.run_managed)

    async def run_managed(self, callback: Any, *args: Any) -> Any:
        """Run a managed callback against the fake driver transaction."""
        return await callback(self.transaction, *args)

    async def __aenter__(self) -> "FakeNeo4jSession":
        """Enter the session context."""
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        """Exit the session context."""


class FakeNeo4jDriver:
    """A stand-in for a Neo4j async driver."""

    def __init__(self) -> None:
        """Create the driver with async mocks for its lifecycle methods."""
        self.session = mock.MagicMock(return_value=FakeNeo4jSession())
        self.verify_connectivity = mock.AsyncMock()
        self.close = mock.AsyncMock()

    @property
    def last_session(self) -> FakeNeo4jSession:
        """Return the most recently created fake session."""
        return self.session.return_value


def _store(tracer: Any = None) -> tuple[Neo4jGraphStore, FakeNeo4jDriver]:
    """Build a Neo4jGraphStore wired to a FakeNeo4jDriver that writes every row."""
    driver = FakeNeo4jDriver()
    transaction = driver.last_session.transaction

    async def return_record_ids(query: str, parameters: dict[str, Any]) -> Any:
        transaction.statements.append((query, parameters))
        if "RETURN record.id AS id" in query:
            transaction.rows = [
                {"id": record["id"], "written": True}
                for record in parameters["records"]
            ]
        result = mock.MagicMock()
        result.data = mock.AsyncMock(return_value=transaction.rows)
        return result

    transaction.run.side_effect = return_record_ids
    settings = Neo4jSettings()
    return Neo4jGraphStore(settings=settings, driver=driver, tracer=tracer), driver


def _relation(rel_type: str = "MENTIONS") -> RelationRecord:
    """Build a relation between two new ids."""
    return RelationRecord(
        id=uuid4(), type=rel_type, start_id=uuid4(), end_id=uuid4(), properties={}
    )


def _node(label: str = "Chunk") -> NodeRecord:
    """Build an empty node with one label."""
    return NodeRecord(id=uuid4(), labels=[label], properties={})


def _provider() -> tuple[TracerProvider, InMemorySpanExporter]:
    """Return a provider wired to an in-memory exporter."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter


def _node_constraint_name(label: str) -> str:
    """Derive the constraint name node_id_constraint_query issues for a label."""
    return node_id_constraint_query(label).split()[2]


def _relation_constraint_name(rel_type: str) -> str:
    """Derive the constraint name relation_id_constraint_query issues for a type."""
    return relation_id_constraint_query(rel_type).split()[2]


class TestConnectClose:
    """connect and close manage the driver lifecycle."""

    async def test_connect_and_queries_reuse_one_driver(self) -> None:
        """Repeated connects and a later query share one Neo4j driver."""
        driver = FakeNeo4jDriver()
        driver.last_session.execute_read.return_value = []
        store = Neo4jGraphStore(settings=Neo4jSettings())
        with mock.patch(
            "neo4j.AsyncGraphDatabase.driver", return_value=driver
        ) as build:
            await asyncio.gather(store.connect(), store.connect())
            await store.execute_read("RETURN 1")

        assert build.call_count == 1


class TestUpsertNodes:
    """upsert_nodes validates the label, serializes, and writes in batches."""

    async def test_validation_failure_is_reported_per_record(self) -> None:
        """An unsafe content label only rejects its own node."""
        store, _driver = _store()
        good = _node()
        bad = _node("not safe")

        result = await store.upsert_nodes("Chunk", [bad, good])

        assert result.written == 1
        assert [failure.id for failure in result.failures] == [str(bad.id)]


class TestWriteBatches:
    """Both upserts reject bad batch sizes and order writes after constraints."""

    @pytest.mark.parametrize("batch_size", [0, -1])
    @pytest.mark.parametrize("kind", ["nodes", "relations"])
    async def test_rejects_non_positive_batch_size(
        self, kind: str, batch_size: int
    ) -> None:
        """A zero or negative batch_size raises instead of silently skipping."""
        store, _driver = _store()
        with pytest.raises(ValueError, match="batch_size"):
            if kind == "nodes":
                await store.upsert_nodes("Chunk", [_node()], batch_size=batch_size)
            else:
                await store.upsert_relations([_relation()], batch_size=batch_size)

    @pytest.mark.parametrize("kind", ["nodes", "relations"])
    async def test_concurrent_first_upserts_write_only_after_the_constraint(
        self, kind: str
    ) -> None:
        """No concurrent first write reaches Neo4j before the id constraint exists.

        A MERGE that runs before the constraint lets two writers of one id
        create two records.
        """
        store, driver = _store()
        session = driver.last_session
        constraint = (
            _node_constraint_name(NODE_IDENTITY_LABEL)
            if kind == "nodes"
            else _relation_constraint_name("MENTIONS")
        )
        events: list[str] = []

        async def slow_constraint(callback: Any, query: str, *args: Any) -> Any:
            if constraint in query:
                for _ in range(10):
                    await asyncio.sleep(0)
                events.append("constraint")
            elif "RETURN record.id AS id" in query:
                events.append("write")
            return await session.run_managed(callback, query, *args)

        session.execute_write.side_effect = slow_constraint

        if kind == "nodes":
            await asyncio.gather(
                store.upsert_nodes("Chunk", [_node()]),
                store.upsert_nodes("Chunk", [_node()]),
            )
        else:
            await asyncio.gather(
                store.upsert_relations([_relation()]),
                store.upsert_relations([_relation()]),
            )

        assert events[0] == "constraint"
        assert events.count("write") == 2


class TestPendingJobTag:
    """A job id passed to an upsert tags the records the store writes."""

    async def test_transaction_upserts_tag_records_with_the_job_id(self) -> None:
        """Node and relation writes inside a transaction carry the job id."""
        store, driver = _store()
        job_id = uuid4()

        async def work(txn: Any) -> None:
            deferred = DeferredWrites()
            await txn.upsert_nodes(
                "Chunk", [_node()], pending_job_id=job_id, deferred=deferred
            )
            await txn.upsert_relations(
                [_relation()], pending_job_id=job_id, deferred=deferred
            )

        await store.run_in_transaction(work)
        sent = [
            parameters["records"][0]
            for _query, parameters in driver.last_session.transaction.statements
            if "records" in parameters
        ]
        assert [r["pending_job_id"] for r in sent] == [str(job_id)] * 2


class TestDeferredWrites:
    """A write that reaches a row the job did not create is deferred or refused."""

    async def test_job_write_without_deferred_is_rejected(self) -> None:
        """A job write needs a deferral list before it touches any row."""
        store, driver = _store()

        with pytest.raises(ValueError, match="deferred"):
            await store.upsert_nodes("Chunk", [_node()], pending_job_id=uuid4())

        driver.last_session.execute_write.assert_not_called()

    async def test_transaction_write_to_another_jobs_row_raises_conflict(
        self,
    ) -> None:
        """Inside a transaction with no deferral list, the write is refused."""
        store, driver = _store()

        def other_job_rows(query: str, parameters: Any) -> Any:
            records = parameters.get("records", [])
            result = mock.MagicMock()
            result.data = mock.AsyncMock(
                return_value=[
                    {"id": record["id"], "written": False} for record in records
                ]
            )
            return result

        driver.last_session.transaction.run.side_effect = other_job_rows

        async def work(txn: Any) -> None:
            await txn.upsert_nodes("Chunk", [_node()])

        with pytest.raises(GraphStoreWriteConflictError):
            await store.run_in_transaction(work)


class TestBatchWritePerItemIsolation:
    """Batch fallback isolates only errors tied to record data."""

    @pytest.fixture
    async def batch(self) -> tuple[Neo4jGraphStore, FakeNeo4jSession, list[NodeRecord]]:
        """Create constraints before simulating a driver failure on the data write."""
        driver = FakeNeo4jDriver()
        driver.last_session.execute_read.return_value = []
        store = Neo4jGraphStore(settings=Neo4jSettings(), driver=driver)
        await store.setup_constraints()
        driver.last_session.execute_write.reset_mock()
        nodes = [
            NodeRecord(id=uuid4(), labels=["Chunk"], properties={}) for _ in range(2)
        ]
        return store, driver.last_session, nodes

    @pytest.mark.parametrize(
        "error", [RuntimeError("outage"), CypherSyntaxError("invalid query")]
    )
    async def test_batch_errors_abort_without_retry(
        self, batch, error: Exception
    ) -> None:
        """A query or service failure must not trigger per-record retries."""
        store, session, nodes = batch
        failures = [error]

        async def fail_once(callback: Any, *args: Any) -> Any:
            if failures:
                raise failures.pop()
            return await session.run_managed(callback, *args)

        session.execute_write.side_effect = fail_once

        with pytest.raises(type(error)):
            await store.upsert_nodes("Chunk", nodes)

    async def test_non_isolatable_error_during_retry_propagates(self, batch) -> None:
        """A connection error during fallback is not captured as an item failure."""
        store, session, nodes = batch
        session.execute_write.side_effect = [
            ConstraintError("duplicate"),
            ServiceUnavailable("offline"),
        ]

        with pytest.raises(ServiceUnavailable):
            await store.upsert_nodes("Chunk", nodes)

    async def test_all_individual_records_can_fail(self, batch) -> None:
        """Fallback reports every record even when all individual writes fail."""
        store, session, nodes = batch
        session.execute_write.side_effect = ConstraintError("duplicate")

        result = await store.upsert_nodes("Chunk", nodes)

        assert result.written == 0
        assert [failure.id for failure in result.failures] == [
            str(node.id) for node in nodes
        ]


class TestUpsertRelations:
    """upsert_relations groups records by type before writing."""

    async def test_validation_failure_is_reported_per_relation(self) -> None:
        """An unsafe relationship type only rejects its own relation."""
        store, _driver = _store()
        first = _relation("not safe")
        second = _relation()

        result = await store.upsert_relations([first, second])

        assert result.written == 1
        assert [failure.id for failure in result.failures] == [str(first.id)]


class TestVectorSearch:
    """vector_search maps native index result rows to VectorHit."""

    @pytest.mark.parametrize("limit", [0, -1])
    async def test_rejects_non_positive_limit(self, limit: int) -> None:
        """A non-positive limit raises instead of reaching Neo4j.

        With filters set, a non-positive limit would leave the overfetch loop
        with a k that can never grow.
        """
        store, _driver = _store()
        with pytest.raises(ValueError, match="positive"):
            await store.vector_search(
                label="Chunk",
                vector_property="embedding",
                query_vector=[0.1, 0.2, 0.3, 0.4],
                limit=limit,
                filters={"kind": "doc"},
            )

    @pytest.mark.parametrize(
        ("first_matching_k", "found"),
        [(16, True), (1000, True), (None, False)],
        ids=["past_a_filtered_out_top_match", "at_the_ceiling", "no_match_stops"],
    )
    async def test_overfetches_until_the_filter_matches_or_the_ceiling(
        self, first_matching_k: int | None, found: bool
    ) -> None:
        """A filtered search widens k to reach a far match, then gives up."""
        store, driver = _store()
        rid = uuid4()

        def fake_execute_read(_run, _query, parameters):
            if first_matching_k is None or parameters["k"] < first_matching_k:
                return []
            node = {"id": str(rid), "text": "note", "kind": "doc"}
            return [{"node": node, "score": 0.5}]

        driver.last_session.execute_read.side_effect = fake_execute_read

        hits = await store.vector_search(
            label="Chunk",
            vector_property="embedding",
            query_vector=[0.1, 0.2, 0.3, 0.4],
            limit=1,
            filters={"kind": "doc"},
        )

        assert [hit.id for hit in hits] == ([rid] if found else [])

    async def test_unrelated_driver_error_still_raises(self) -> None:
        """A driver error other than a missing index keeps propagating."""
        store, driver = _store()
        driver.last_session.execute_read.side_effect = RuntimeError("connection lost")
        with pytest.raises(RuntimeError, match="connection lost"):
            await store.vector_search(
                label="Chunk",
                vector_property="embedding",
                query_vector=[0.1, 0.2, 0.3, 0.4],
                limit=5,
            )


class TestMissingExtra:
    """Without the extra installed, use raises, not ImportError."""

    async def test_connect_raises_missing_extra(self) -> None:
        """Connect without neo4j raises GraphStoreMissingExtraError."""
        store = Neo4jGraphStore()
        with (
            mock.patch.dict("sys.modules", {"neo4j": None}),
            pytest.raises(GraphStoreMissingExtraError) as exc_info,
        ):
            await store.connect()
        assert exc_info.value.extra == "neo4j"


class TestRunInTransaction:
    """Managed transactions return work results and translate constraint errors."""

    async def test_constraint_error_becomes_store_error(self) -> None:
        """A uniqueness violation surfaces as the store exception."""
        store, driver = _store()
        transaction = driver.last_session.transaction
        run = transaction.run.side_effect

        async def reject_duplicate(query: str, parameters: dict[str, Any]) -> Any:
            if query == "CREATE (:Doc)":
                raise ConstraintError("duplicate")
            return await run(query, parameters)

        transaction.run.side_effect = reject_duplicate

        async def work(txn: Any) -> None:
            await txn.execute_write("CREATE (:Doc)")

        with pytest.raises(GraphStoreConstraintViolationError):
            await store.run_in_transaction(work)


class TestExecuteSpans:
    """Traced execute_read/write export CLIENT spans with query attributes."""

    async def test_execute_read_span_kind_and_attributes(self) -> None:
        """execute_read exports a CLIENT span with system/namespace/text."""
        provider, exporter = _provider()
        tracer = provider.get_tracer("test")
        driver = FakeNeo4jDriver()
        driver.last_session.execute_read.return_value = []
        store = Neo4jGraphStore(settings=Neo4jSettings(), driver=driver, tracer=tracer)
        await store.execute_read("MATCH (n) RETURN n", {"name": "alice"})
        (span,) = exporter.get_finished_spans()
        assert span.name == "agrag.graphdb.execute_read"
        assert span.kind is SpanKind.CLIENT
        assert (span.attributes or {})["db.system.name"] == "neo4j"
        assert (span.attributes or {})["db.namespace"] == "neo4j"
        assert (span.attributes or {})["db.query.text"] == "MATCH (n) RETURN n"
        assert (span.attributes or {})["db.query.parameter.name"] == "alice"
        assert span.status.status_code is StatusCode.UNSET

    async def test_execute_write_error_marks_span_error(self) -> None:
        """A failing execute_write marks its span ERROR with one event."""
        provider, exporter = _provider()
        tracer = provider.get_tracer("test")
        driver = FakeNeo4jDriver()
        driver.last_session.execute_write.side_effect = RuntimeError("down")
        store = Neo4jGraphStore(settings=Neo4jSettings(), driver=driver, tracer=tracer)
        with pytest.raises(RuntimeError, match="down"):
            await store.execute_write("MERGE (n) RETURN n")
        (span,) = exporter.get_finished_spans()
        assert span.name == "agrag.graphdb.execute_write"
        assert span.kind is SpanKind.CLIENT
        assert span.status.status_code is StatusCode.ERROR
        assert len(list(span.events)) == 1


class TestUpsertTracing:
    """Traced upsert_nodes exports INTERNAL span with written counts."""

    async def test_upsert_nodes_span_kind_and_written(self) -> None:
        """upsert_nodes exports INTERNAL with written/failures attributes."""
        provider, exporter = _provider()
        tracer = provider.get_tracer("test")
        store, _driver = _store(tracer)
        node = NodeRecord(id=uuid4(), labels=["Doc"], properties={"text": "a"})
        outcome = await store.upsert_nodes("Doc", [node])
        assert outcome.written == 1
        spans = exporter.get_finished_spans()
        (outer,) = [s for s in spans if s.name == "agrag.graphdb.upsert_nodes"]
        assert outer.kind is SpanKind.INTERNAL
        assert (outer.attributes or {})["agrag.written"] == 1
        assert (outer.attributes or {})["agrag.failures_count"] == 0
        assert outer.status.status_code is StatusCode.UNSET
        assert [s for s in spans if s.name == "agrag.graphdb.execute_write"]

    @pytest.mark.parametrize(
        ("record_count", "batch_size", "expected"),
        [(3, 256, 3), (5, 2, 2), (1, 256, None), (0, 256, 0)],
        ids=["short_batch", "full_batch", "single_record", "empty_write"],
    )
    async def test_batch_size_reports_submitted_batch_not_configured_limit(
        self, record_count: int, batch_size: int, expected: int | None
    ) -> None:
        """The span reports the batch sent, and nothing for a single record."""
        provider, exporter = _provider()
        store, _driver = _store(provider.get_tracer("test"))
        nodes = [
            NodeRecord(id=uuid4(), labels=["Doc"], properties={"text": str(index)})
            for index in range(record_count)
        ]
        await store.upsert_nodes("Doc", nodes, batch_size=batch_size)
        (outer,) = [
            s
            for s in exporter.get_finished_spans()
            if s.name == "agrag.graphdb.upsert_nodes"
        ]
        assert (outer.attributes or {}).get("db.operation.batch.size") == expected

    async def test_run_in_transaction_wraps_callback(self) -> None:
        """run_in_transaction opens an INTERNAL span around callback work."""
        provider, exporter = _provider()
        tracer = provider.get_tracer("test")
        store, _driver = _store(tracer)
        transacted_id = uuid4()

        async def work(tx: Any) -> None:
            await tx.execute_write(
                "MERGE (n:Doc {id: $id})", {"id": str(transacted_id)}
            )

        await store.run_in_transaction(work)
        spans = exporter.get_finished_spans()
        (txn,) = [s for s in spans if s.name == "agrag.graphdb.transaction"]
        assert txn.kind is SpanKind.INTERNAL
        assert txn.status.status_code is StatusCode.UNSET
        writes = [s for s in spans if s.name == "agrag.graphdb.execute_write"]
        transactional = [
            s for s in writes if (s.attributes or {}).get("agrag.transactional") is True
        ]
        assert len(transactional) == 1
        assert transactional[0].parent is not None
        assert transactional[0].parent.span_id == txn.context.span_id
        assert transactional[0].kind is SpanKind.CLIENT


class TestVectorSearchTracing:
    """vector_search missing-index path records without erroring."""

    async def test_missing_index_outer_unset_inner_error(self) -> None:
        """The outer span stays UNSET while the failed read shows ERROR."""
        provider, exporter = _provider()
        tracer = provider.get_tracer("test")
        store, driver = _store(tracer)
        driver.last_session.execute_read.side_effect = RuntimeError(
            "Failed to invoke procedure `db.index.vector.queryNodes`: "
            "Caused by: java.lang.IllegalArgumentException: "
            "There is no such vector schema index: idx_0_Bogus_1_embedding"
        )
        hits = await store.vector_search(
            label="Bogus",
            vector_property="embedding",
            query_vector=[0.1, 0.2, 0.3, 0.4],
            limit=5,
        )
        assert hits == []
        spans = {span.name: span for span in exporter.get_finished_spans()}
        outer = spans["agrag.graphdb.vector_search"]
        outer_attributes = outer.attributes or {}
        assert outer_attributes["agrag.index_missing"] is True
        assert outer.status.status_code is StatusCode.UNSET
        assert len(list(outer.events)) == 1
        inner = spans["agrag.graphdb.execute_read"]
        assert inner.status.status_code is StatusCode.ERROR
        assert len(list(inner.events)) == 1
