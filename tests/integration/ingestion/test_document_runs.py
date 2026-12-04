"""Chunk-by-chunk saving of documents, run against the selected graph backend.

A new document is published one chunk at a time, so the chunks saved before
an interruption stay in the graph. The document is marked incomplete until its
run finishes, and ``Graph.open`` resumes the run. A second write to a key with
an unfinished run is refused. An update stages its extraction and replaces the
current version in one cutover, so the old version stays current until then.

Each test kills a simulated worker at a known point, then restarts the graph
on the same store. Every test uses a no-op extractor, so no entity node is
written and the assertions cover documents and chunks only.
"""

import asyncio
import hashlib
import unicodedata
from collections.abc import AsyncIterator, Sequence
from typing import Any
from uuid import uuid4

import pytest
import pytest_asyncio

import agrag.ingestion._ingest as ingest_module
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.document_run import DocumentRunState, DocumentRunStatus
from agrag.common.data_models.evidence import EvidenceSearchMode
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.embedding.base import Embedder
from agrag.evidence import search_evidence
from agrag.graphdb.base import GraphStore
from agrag.graphdb.errors import GraphStoreAliasConflictError
from agrag.ingestion._document_runs import WAITING_FOR_WRITER
from agrag.ingestion.errors import DocumentRunInProgressError
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import CutoverJobSettings, ExtractionSettings
from agrag.loaders.types import ErrorPolicy
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store


pytestmark = pytest.mark.asyncio(loop_scope="module")

_PARAGRAPHS = 30
_TEXT = "\n\n".join(
    f"Run paragraph {index} discusses subject {index}. " + "filler words " * 60
    for index in range(_PARAGRAPHS)
)
_UPDATED_TEXT = "\n\n".join(
    f"Revised paragraph {index} replaces subject {index}. " + "new words " * 60
    for index in range(_PARAGRAPHS)
)


class _FixedEmbedder(Embedder):
    """Deterministic embedder that needs no model."""

    model = "fixed"

    async def dimensions(self) -> int:
        """Return a small fixed dimension."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return a vector derived from each text's hash."""
        return [
            [byte / 127.5 - 1.0 for byte in hashlib.sha256(text.encode()).digest()[:4]]
            for text in texts
        ]


class _NoopExtractor(Extractor):
    """Extractor that finds no entities or relations."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return an empty extraction for any chunk."""
        return ExtractionResult(entities=[], relations=[], extractor_name="noop")


def _document(key: str, text: str) -> Document:
    """Build a prose Document carrying an explicit stable key."""
    normalized = unicodedata.normalize("NFKC", text)
    return Document(
        text=normalized,
        title="run",
        uri=key,
        document_key=key,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        content_hash=hashlib.sha256(normalized.encode("utf-8")).hexdigest(),
        loader_name="inline",
        encoding="utf-8",
        char_count=len(normalized),
        line_count=normalized.count("\n") + 1,
    )


async def _open_graph(store: GraphStore) -> Graph:
    """Open a graph on a connected store with short resume backoff."""
    return await Graph.open(
        schema=DEFAULT_SCHEMA,
        graph_store=store,
        embedder=_FixedEmbedder(),
        extractor=_NoopExtractor(),
        extraction_settings=ExtractionSettings(mode="gliner"),
        cutover_settings=CutoverJobSettings(
            lease_ttl_seconds=60, document_run_backoff_seconds=0.0
        ),
    )


async def _restart(store: GraphStore) -> Graph:
    """Close and reconnect the store, then open a fresh graph on it.

    Reopening runs the open-time recovery, which includes resuming runs.
    """
    await store.close()
    await store.connect()
    return await _open_graph(store)


@pytest_asyncio.fixture(loop_scope="module")
async def store() -> AsyncIterator[GraphStore]:
    """Connect a store for one test case and close it afterwards."""
    graph_store = build_test_store()
    await graph_store.connect()
    try:
        yield graph_store
    finally:
        await graph_store.close()


async def _cleanup(store: GraphStore, keys: list[str]) -> None:
    """Delete every node one test's document keys could have written."""
    for key in keys:
        await store.execute_write(
            "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
            {"key": key},
        )
        await store.execute_write(
            "MATCH (run:DocumentRun {document_key: $key}) DETACH DELETE run",
            {"key": key},
        )
        await store.execute_write(
            "MATCH (d:Document {document_key: $key}) "
            "OPTIONAL MATCH (d)-[:HAS_PART]->(c:Chunk) "
            "DETACH DELETE d, c",
            {"key": key},
        )


async def _open_chunk_ids(store: GraphStore, key: str) -> set[str]:
    """Return the ids of the chunks that the document's committed edges point at."""
    rows = await store.execute_read(
        "MATCH (:Document {document_key: $key})-[r:HAS_PART]->(c:Chunk) "
        "WHERE r.invalid_at IS NULL AND r._pending_job_id IS NULL "
        "RETURN collect(c.id) AS ids",
        {"key": key},
    )
    return {str(chunk_id) for chunk_id in (rows[0]["ids"] if rows else [])}


async def _has_job(store: GraphStore, key: str) -> bool:
    """Return whether the key has a Cutover Job node, which a live writer creates."""
    rows = await store.execute_read(
        "MATCH (job:CutoverJob {document_key: $key}) RETURN count(job) AS n",
        {"key": key},
    )
    return int(rows[0]["n"]) > 0


async def _open_edge_count(store: GraphStore, key: str) -> int:
    """Return how many committed, open HAS_PART edges the document has."""
    rows = await store.execute_read(
        "MATCH (:Document {document_key: $key})-[r:HAS_PART]->(:Chunk) "
        "WHERE r.invalid_at IS NULL AND r._pending_job_id IS NULL "
        "RETURN count(r) AS n",
        {"key": key},
    )
    return int(rows[0]["n"])


async def _next_chunk_pairs(store: GraphStore, key: str) -> list[tuple[int, int, int]]:
    """Return each NEXT_CHUNK pair of the document as (from, to, edge count)."""
    rows = await store.execute_read(
        "MATCH (:Document {document_key: $key})-[:HAS_PART]->(start:Chunk)"
        "-[r:NEXT_CHUNK]->(end:Chunk) "
        "RETURN start.index AS start, end.index AS end, count(r) AS n "
        "ORDER BY start",
        {"key": key},
    )
    return [(int(row["start"]), int(row["end"]), int(row["n"])) for row in rows]


def _name_clash_on_chunk(monkeypatch: pytest.MonkeyPatch, *, index: int) -> None:
    """Make every attempt to write the chunk at ``index`` lose its name claim.

    The conflict names no owner job, so the retry runs at once without waiting.
    The unit is then left unwritten, as on a real name clash.
    """
    real_ingest = ingest_module.ingest_chunks

    async def _clash_on_target(chunks: list[Chunk], *args: Any, **kwargs: Any) -> Any:
        if any(chunk.index == index for chunk in chunks):
            raise GraphStoreAliasConflictError({"run name": "other"}, frozenset())
        return await real_ingest(chunks, *args, **kwargs)

    monkeypatch.setattr(ingest_module, "ingest_chunks", _clash_on_target)


def _die_on_ingest(monkeypatch: pytest.MonkeyPatch, *, at: int) -> None:
    """Kill the worker after the ``at``-th pending write, before its commit.

    The pending rows stay tagged and the job's rollback is skipped, as if the
    process had died. The next open recovers the job.
    """

    async def _no_rollback(*args: Any, **kwargs: Any) -> None:
        return None

    monkeypatch.setattr("agrag.ingestion._cutover._rollback", _no_rollback)
    real_ingest = ingest_module.ingest_chunks
    calls = {"count": 0}

    async def _ingest_then_maybe_die(*args: Any, **kwargs: Any) -> Any:
        position = calls["count"]
        calls["count"] += 1
        result = await real_ingest(*args, **kwargs)
        if position == at:
            raise RuntimeError("worker died before commit")
        return result

    monkeypatch.setattr(ingest_module, "ingest_chunks", _ingest_then_maybe_die)


def _always_die(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every pending write fail, so no unit can ever commit."""

    async def _die_on_every_write(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("worker died before commit")

    monkeypatch.setattr(ingest_module, "ingest_chunks", _die_on_every_write)


class TestInterruptedAdd:
    """An add that stops partway keeps its saved chunks, and a restart finishes it."""

    async def test_saved_chunks_stay_visible_and_the_restart_completes_the_run(
        self, store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Saved chunks are incomplete until the resume publishes the rest.

        The control add gives the chunk count of the text, so the test does not
        depend on the chunker's size limits.
        """
        key = f"run://add-{uuid4().hex}"
        control = f"run://control-{uuid4().hex}"
        try:
            graph = await _open_graph(store)
            control_result = await graph.add(
                documents=[_document(control, _TEXT)], return_chunks=True
            )
            total = len(control_result.chunks)
            assert total >= 3

            _die_on_ingest(monkeypatch, at=1)
            with pytest.raises(RuntimeError, match="worker died before commit"):
                await graph.add(documents=[_document(key, _TEXT)])
            monkeypatch.undo()

            status = await graph.document_run_status(key)
            assert status is not None
            assert status.state is DocumentRunState.RUNNING
            assert status.chunks_done == 1
            assert status.chunks_left == total - 1
            listed = {item.document_key: item for item in await graph.list_documents()}
            assert listed[key].incomplete is True
            assert await _open_edge_count(store, key) == 1

            graph = await _restart(store)
            assert await graph.document_run_status(key) == DocumentRunStatus(
                document_key=key,
                state=DocumentRunState.COMPLETE,
                chunks_done=total,
                chunks_total=total,
                chunks_left=0,
                chunks_failed=0,
                next_call=None,
            )
            assert await _open_edge_count(store, key) == total
            listed = {item.document_key: item for item in await graph.list_documents()}
            assert listed[key].incomplete is False
        finally:
            await _cleanup(store, [key, control])


class TestUnitLeftUnsavedByNameClash:
    """A chunk left unwritten by a name clash keeps its links once a retry saves it."""

    async def test_retry_writes_next_chunk_edges_on_both_sides(
        self, store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The chunks around the unsaved one link to it once the retry saves it.

        The chunk at index 1 loses its name claim on every attempt. The chunks
        before and after it still commit in the same pass, so the edges to the
        unsaved chunk must wait for its retry.
        """
        key = f"run://clash-{uuid4().hex}"
        control = f"run://clash-control-{uuid4().hex}"
        try:
            graph = await _open_graph(store)
            control_result = await graph.add(
                documents=[_document(control, _TEXT)], return_chunks=True
            )
            total = len(control_result.chunks)
            assert total >= 3

            _name_clash_on_chunk(monkeypatch, index=1)
            await graph.add(
                documents=[_document(key, _TEXT)], error_policy=ErrorPolicy.SKIP
            )
            monkeypatch.undo()

            status = await graph.document_run_status(key)
            assert status is not None
            assert status.state is DocumentRunState.RUNNING
            assert status.chunks_left == 1

            graph = await _restart(store)
            assert await graph.document_run_status(key) == DocumentRunStatus(
                document_key=key,
                state=DocumentRunState.COMPLETE,
                chunks_done=total,
                chunks_total=total,
                chunks_left=0,
                chunks_failed=0,
                next_call=None,
            )
            assert await _next_chunk_pairs(store, key) == [
                (index, index + 1, 1) for index in range(total - 1)
            ]
        finally:
            await _cleanup(store, [key, control])


class TestWaitingOnAnotherWriter:
    """A resume that finds a live writer records the wait, not a silent return."""

    async def test_resume_reports_waiting_then_completes_after_the_writer(
        self, store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The run records the wait, then the next resume finishes it."""
        key = f"run://waiting-{uuid4().hex}"
        release = asyncio.Event()
        real_ingest = ingest_module.ingest_chunks

        async def _hold_then_ingest(*args: Any, **kwargs: Any) -> Any:
            await release.wait()
            return await real_ingest(*args, **kwargs)

        monkeypatch.setattr(ingest_module, "ingest_chunks", _hold_then_ingest)
        graph = await _open_graph(store)
        writer = asyncio.create_task(graph.add(documents=[_document(key, _TEXT)]))
        try:
            async with asyncio.timeout(10):
                while not await _has_job(store, key):
                    await asyncio.sleep(0.05)

            resumed = await graph.resume_document_runs(document_key=key)
            assert len(resumed) == 1
            assert resumed[0].state is DocumentRunState.RUNNING
            assert resumed[0].waiting == WAITING_FOR_WRITER
            assert await graph.document_run_status(key) == resumed[0]

            release.set()
            await writer
            completed = await graph.document_run_status(key)
            assert completed is not None
            assert completed.state is DocumentRunState.COMPLETE
            assert completed.waiting is None
        finally:
            release.set()
            await writer
            await _cleanup(store, [key])


class TestIncompleteMark:
    """A partly saved document is searchable, and every reader marks it incomplete."""

    async def test_search_and_listing_mark_the_document_until_the_run_completes(
        self, store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Chunks 1 and 2 are found and marked, then the restart clears the mark."""
        key = f"run://mark-{uuid4().hex}"
        control = f"run://control-{uuid4().hex}"
        try:
            graph = await _open_graph(store)
            control_result = await graph.add(
                documents=[_document(control, _TEXT)], return_chunks=True
            )
            total = len(control_result.chunks)
            assert total >= 3

            _die_on_ingest(monkeypatch, at=2)
            with pytest.raises(RuntimeError, match="worker died before commit"):
                await graph.add(documents=[_document(key, _TEXT)])
            monkeypatch.undo()

            partial = await search_evidence(
                store,
                _FixedEmbedder(),
                "subject",
                mode=EvidenceSearchMode.LEXICAL,
                limit=total * 2,
                scope=frozenset({key}),
            )
            assert len(partial.hits) == 2
            for hit in partial.hits:
                assert hit.run is not None
                assert hit.run.state is DocumentRunState.RUNNING
                assert hit.run.chunks_done == 2
                assert hit.run.chunks_left == total - 2
                assert hit.run.chunks_failed == 0
                assert hit.run.next_call is not None
            listed = {item.document_key: item for item in await graph.list_documents()}
            assert listed[key].incomplete is True
            assert listed[key].run == partial.hits[0].run

            graph = await _restart(store)
            completed = await search_evidence(
                store,
                _FixedEmbedder(),
                "subject",
                mode=EvidenceSearchMode.LEXICAL,
                limit=total * 2,
                scope=frozenset({key}),
            )
            assert len(completed.hits) == total
            for hit in completed.hits:
                assert hit.run is not None
                assert hit.run.state is DocumentRunState.COMPLETE
                assert hit.run.chunks_done == total
            listed = {item.document_key: item for item in await graph.list_documents()}
            assert listed[key].incomplete is False
            assert listed[key].run == completed.hits[0].run
        finally:
            await _cleanup(store, [key, control])


class TestRefusedWrites:
    """A second write to a key with an unfinished run is refused, with a way out."""

    async def test_second_add_and_update_are_refused_with_status(
        self, store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Both write verbs raise the refusal and leave the run untouched."""
        key = f"run://refused-{uuid4().hex}"
        try:
            graph = await _open_graph(store)
            _die_on_ingest(monkeypatch, at=0)
            with pytest.raises(RuntimeError, match="worker died before commit"):
                await graph.add(documents=[_document(key, _TEXT)])
            monkeypatch.undo()

            with pytest.raises(DocumentRunInProgressError) as refused_add:
                await graph.add(documents=[_document(key, _UPDATED_TEXT)])
            assert refused_add.value.status.state is DocumentRunState.RUNNING

            with pytest.raises(DocumentRunInProgressError):
                await graph.update(key, text=_UPDATED_TEXT)

            status = await graph.document_run_status(key)
            assert status is not None
            assert status.state is DocumentRunState.RUNNING
            assert status.chunks_done == 0

            resumed = await graph.resume_document_runs(document_key=key)
            assert [run.state for run in resumed] == [DocumentRunState.COMPLETE]
            await graph.add(documents=[_document(key, _UPDATED_TEXT)])
            finished = await graph.document_run_status(key)
            assert finished is not None
            assert not finished.is_unfinished
        finally:
            await _cleanup(store, [key])


class TestCancelRun:
    """Cancel pauses a run, keeps its saved chunks and stops automatic resume."""

    async def test_cancelled_run_is_not_resumed_on_open(
        self, store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A paused run keeps its chunks until resume is requested by key."""
        key = f"run://cancel-{uuid4().hex}"
        control = f"run://control-{uuid4().hex}"
        try:
            graph = await _open_graph(store)
            control_result = await graph.add(
                documents=[_document(control, _TEXT)], return_chunks=True
            )
            total = len(control_result.chunks)

            _die_on_ingest(monkeypatch, at=1)
            with pytest.raises(RuntimeError, match="worker died before commit"):
                await graph.add(documents=[_document(key, _TEXT)])
            monkeypatch.undo()

            paused = await graph.cancel_document_run(key)
            if paused is None:
                pytest.fail("Canceling the interrupted run must return its status")
            assert paused.state is DocumentRunState.PAUSED
            assert paused.chunks_done == 1
            assert "resume_document_runs" in (paused.next_call or "")
            saved = await _open_chunk_ids(store, key)
            assert len(saved) == 1

            graph = await _restart(store)
            assert await graph.document_run_status(key) == paused
            assert await _open_chunk_ids(store, key) == saved

            resumed = await graph.resume_document_runs(document_key=key)
            assert [item.state for item in resumed] == [DocumentRunState.COMPLETE]
            assert await _open_edge_count(store, key) == total
        finally:
            await _cleanup(store, [key, control])


class TestDeleteDiscardsRun:
    """Deleting a key with an unfinished run discards the run."""

    async def test_delete_removes_the_run_and_a_restart_does_not_resume_it(
        self, store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """No chunk of the deleted document is visible after a restart."""
        key = f"run://delete-{uuid4().hex}"
        try:
            graph = await _open_graph(store)
            _die_on_ingest(monkeypatch, at=1)
            with pytest.raises(RuntimeError, match="worker died before commit"):
                await graph.add(documents=[_document(key, _TEXT)])
            monkeypatch.undo()

            await graph.delete_document(key)
            assert await graph.document_run_status(key) is None

            graph = await _restart(store)
            assert await graph.document_run_status(key) is None
            assert await _open_edge_count(store, key) == 0
        finally:
            await _cleanup(store, [key])


class TestFailedRun:
    """A unit that keeps failing is marked failed with its cause."""

    async def test_three_failed_attempts_mark_the_run_failed_with_cause(
        self, store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The first add and two automatic resumes all fail, then the run stops."""
        key = f"run://failed-{uuid4().hex}"
        try:
            graph = await _open_graph(store)
            _always_die(monkeypatch)
            with pytest.raises(RuntimeError, match="worker died before commit"):
                await graph.add(documents=[_document(key, _TEXT)])

            graph = await _restart(store)
            status = await graph.document_run_status(key)
            assert status is not None
            assert status.state is DocumentRunState.FAILED
            assert status.chunks_failed == 1
            assert status.chunks_done == 0
            assert status.cause == "worker died before commit"
            assert "resume_document_runs" in (status.next_call or "")

            monkeypatch.undo()
            resumed = await graph.resume_document_runs(document_key=key)
            assert [item.state for item in resumed] == [DocumentRunState.COMPLETE]
        finally:
            await _cleanup(store, [key])


class TestUpdateStaging:
    """An update keeps the old version current until its replacement cutover."""

    async def test_interrupted_staging_keeps_the_old_version_current(
        self, store: GraphStore, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A restart extracts again and switches to the new version once."""
        key = f"run://update-{uuid4().hex}"
        control = f"run://control-{uuid4().hex}"
        try:
            graph = await _open_graph(store)
            first = await graph.add(
                documents=[_document(key, _TEXT)], return_chunks=True
            )
            current = await _open_chunk_ids(store, key)
            assert current == {str(chunk.id) for chunk in first.chunks}

            updated_control = await graph.add(
                documents=[_document(control, _UPDATED_TEXT)], return_chunks=True
            )
            new_total = len(updated_control.chunks)

            real_extract = ingest_module.extract_chunks
            calls = {"count": 0}

            async def _extract_then_die(*args: Any, **kwargs: Any) -> Any:
                calls["count"] += 1
                if calls["count"] == 1:
                    raise RuntimeError("worker died during staging")
                return await real_extract(*args, **kwargs)

            monkeypatch.setattr(ingest_module, "extract_chunks", _extract_then_die)
            with pytest.raises(RuntimeError, match="worker died during staging"):
                await graph.update(key, text=_UPDATED_TEXT)
            monkeypatch.undo()

            assert await _open_chunk_ids(store, key) == current
            status = await graph.document_run_status(key)
            assert status is not None
            assert status.state is DocumentRunState.RUNNING

            graph = await _restart(store)
            restarted = await _open_chunk_ids(store, key)
            assert len(restarted) == new_total
            assert restarted.isdisjoint(current)
            assert await _open_edge_count(store, key) == new_total
            assert await graph.document_run_status(key) is not None
        finally:
            await _cleanup(store, [key, control])
