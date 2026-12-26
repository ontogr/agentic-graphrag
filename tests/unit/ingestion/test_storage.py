"""Tests for the graph writes of one batch and how their failures are named.

A failed write is reported under the name of the write that raised it, and the
error policy decides whether it raises or is recorded. The empty-chunk path uses
the same writes, so it follows the same policy.
"""

import asyncio
from collections.abc import Sequence
from contextlib import AbstractContextManager, nullcontext
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.document import (
    DOCUMENT_LABEL,
    Document,
    DocumentFamily,
    SourceFormat,
)
from agrag.common.data_models.graph_record import (
    NodeRecord,
    RelationRecord,
    UpsertFailure,
    UpsertResult,
)
from agrag.common.data_models.provenance import TextProvenance
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.data_models.structure import (
    FIGURE_LABEL,
    SECTION_LABEL,
    TABLE_LABEL,
)
from agrag.ingestion._ingest_pipeline import ingest_chunks
from agrag.ingestion._stage_context import StageContext
from agrag.ingestion._storage import write_nodes, write_nodes_stage, write_relations
from agrag.ingestion._structure import StructureRecords
from agrag.ingestion.stats import IngestStats
from agrag.loaders.types import ErrorPolicy
from agrag.observability import get_tracer


def _node(label: str) -> NodeRecord:
    return NodeRecord(id=uuid4(), labels=[label], properties={})


def _relation() -> RelationRecord:
    return RelationRecord(
        id=uuid4(), type="HAS_PART", start_id=uuid4(), end_id=uuid4(), properties={}
    )


def _store_failing_on(*labels: str, completed: set[str] | None = None) -> AsyncMock:
    """Build a store whose node writes for the given labels raise."""
    store = AsyncMock()

    async def _upsert_nodes(
        node_label: str, records: Sequence[Any], **kwargs: Any
    ) -> UpsertResult:
        if completed is not None:
            if node_label not in labels:
                await asyncio.sleep(0)
            completed.add(node_label)
        if node_label in labels:
            raise RuntimeError(f"{node_label} write failed")
        return UpsertResult(written=len(records))

    store.upsert_nodes.side_effect = _upsert_nodes
    store.upsert_relations.return_value = UpsertResult()
    store.execute_read.return_value = []
    return store


async def _write(store: AsyncMock, error_policy: ErrorPolicy) -> Any:
    return await write_nodes(
        store,
        chunk_records=[_node("Chunk")],
        structure=StructureRecords(),
        document_records=[_node(DOCUMENT_LABEL)],
        error_policy=error_policy,
        pending_job_id=None,
        deferred=None,
        tracer=get_tracer(None),
    )


class TestWriteNodes:
    """Each node write reports its own failure under its own name."""

    @pytest.mark.parametrize(
        ("failed_label", "item_id", "chunks_written", "documents_written"),
        [
            pytest.param("Chunk", "chunks", 0, 1, id="chunk-write"),
            pytest.param(DOCUMENT_LABEL, "documents", 1, 0, id="document-write"),
        ],
    )
    async def test_a_failed_write_is_named_and_the_other_lands(
        self,
        failed_label: str,
        item_id: str,
        chunks_written: int,
        documents_written: int,
    ) -> None:
        """Only the failed write is recorded, and the other write still lands."""
        store = _store_failing_on(failed_label)

        writes = await _write(store, ErrorPolicy.SKIP)

        assert [failure.item_id for failure in writes.failures] == [item_id]
        assert writes.chunks.written == chunks_written
        assert writes.documents.written == documents_written

    async def test_every_write_finishes_before_the_first_failure_raises(
        self,
    ) -> None:
        """A failed chunk write does not cancel the document write."""
        completed: set[str] = set()
        store = _store_failing_on("Chunk", completed=completed)

        with pytest.raises(RuntimeError, match="Chunk write failed"):
            await _write(store, ErrorPolicy.RAISE)

        assert "Chunk" in completed
        assert DOCUMENT_LABEL in completed


class TestWriteStructureLabels:
    """Each structure label reports its own failure under its own name."""

    @staticmethod
    async def _write_structure(store: AsyncMock, error_policy: ErrorPolicy) -> Any:
        structure = StructureRecords(
            sections=[_node(SECTION_LABEL)],
            tables=[_node(TABLE_LABEL)],
            figures=[_node(FIGURE_LABEL)],
        )
        return await write_nodes(
            store,
            chunk_records=[],
            structure=structure,
            document_records=[],
            error_policy=error_policy,
            pending_job_id=None,
            deferred=None,
            tracer=get_tracer(None),
        )

    async def test_a_failed_label_is_named_by_its_label_and_others_still_count(
        self,
    ) -> None:
        """Under SKIP the failed label is named, and the other labels' counts stay."""
        store = _store_failing_on(TABLE_LABEL)

        writes = await self._write_structure(store, ErrorPolicy.SKIP)

        assert [failure.item_id for failure in writes.structure.failures] == [
            TABLE_LABEL
        ]
        assert writes.structure.written == 2

    async def test_raise_reraises_the_first_failed_label_after_all_writes(
        self,
    ) -> None:
        """RAISE waits for every label, then re-raises the first failure in order."""
        completed: set[str] = set()
        store = _store_failing_on(SECTION_LABEL, FIGURE_LABEL, completed=completed)

        with pytest.raises(RuntimeError, match="Section write failed"):
            await self._write_structure(store, ErrorPolicy.RAISE)

        assert SECTION_LABEL in completed
        assert TABLE_LABEL in completed
        assert FIGURE_LABEL in completed


class TestNextChunkWrites:
    """NEXT_CHUNK edges only reference chunk nodes that the batch wrote."""

    @pytest.mark.parametrize("whole_write_fails", [False, True])
    async def test_skips_edges_to_chunks_the_store_did_not_confirm(
        self, whole_write_fails: bool
    ) -> None:
        """Rejected or uncertain chunk writes do not leave dangling edges."""
        document_node_id = uuid4()

        def chunk(index: int) -> Chunk:
            return Chunk(
                id=uuid4(),
                document_node_id=document_node_id,
                index=index,
                text=f"chunk {index}",
                content_hash="a" * 64,
                provenance=TextProvenance(char_start=index, char_end=index + 1),
            )

        previous, failed, written, next_chunk = [chunk(index) for index in range(4)]
        store = AsyncMock()
        if whole_write_fails:
            store.upsert_nodes.side_effect = RuntimeError("chunk write failed")
        else:
            store.upsert_nodes.return_value = UpsertResult(
                written=1,
                failures=[
                    UpsertFailure(
                        id=str(failed.id),
                        error_type="WriteError",
                        error_message="failed",
                    )
                ],
            )
        context = StageContext(
            graph_store=store,
            embedder=AsyncMock(),
            error_policy=ErrorPolicy.SKIP,
            tracer=get_tracer(None),
            job_id=None,
            deferred=None,
        )

        result = await write_nodes_stage(
            [failed, written],
            [],
            {},
            context,
            previous_chunk=previous,
            next_chunk=next_chunk,
        )

        next_records = [
            record
            for record in result.structure_relation_records
            if record.type == "NEXT_CHUNK"
        ]
        expected = [] if whole_write_fails else [(written.id, next_chunk.id)]
        assert [(record.start_id, record.end_id) for record in next_records] == expected


class TestWriteRelations:
    """A relation write reports one failure under the name it is given."""

    @pytest.mark.parametrize(
        ("policy", "expectation", "failed"),
        [
            pytest.param(ErrorPolicy.SKIP, nullcontext(), ["MENTIONED_IN"], id="skip"),
            pytest.param(
                ErrorPolicy.RAISE,
                pytest.raises(RuntimeError, match="edge write failed"),
                [],
                id="raise",
            ),
        ],
    )
    async def test_a_failed_relation_write_follows_the_error_policy(
        self,
        policy: ErrorPolicy,
        expectation: AbstractContextManager[Any],
        failed: list[str],
    ) -> None:
        """SKIP records the caller's item id and RAISE propagates."""
        store = AsyncMock()
        store.upsert_relations.side_effect = RuntimeError("edge write failed")
        failures: list[StageFailure] = []

        with expectation:
            outcome = await write_relations(
                store,
                [_relation()],
                item_id="MENTIONED_IN",
                span_name="agrag.storage.upsert_mentioned_in",
                error_policy=policy,
                pending_job_id=None,
                deferred=None,
                tracer=get_tracer(None),
            )
            failures = outcome.failures

        assert [failure.item_id for failure in failures] == failed


class TestEmptyChunkWrites:
    """A batch with no chunks writes its documents under the error policy."""

    @staticmethod
    def _document() -> Document:
        text = "hello"
        return Document(
            text=text,
            title="t",
            uri="empty.txt",
            document_key="empty.txt",
            source_format=SourceFormat.TXT,
            family=DocumentFamily.PROSE,
            content_hash="hash-empty",
            loader_name="text",
            char_count=len(text),
            line_count=1,
        )

    async def _ingest_empty(self, store: AsyncMock, error_policy: ErrorPolicy) -> Any:
        batch = await ingest_chunks(
            [],
            [self._document()],
            [],
            [],
            [],
            graph_store=store,
            embedder=AsyncMock(),
            graph_schema=DEFAULT_SCHEMA,
            error_policy=error_policy,
            ingestion=IngestStats(documents=1),
            placements={},
        )
        return batch.add_result

    @pytest.mark.parametrize(
        ("policy", "expectation", "failed"),
        [
            pytest.param(ErrorPolicy.SKIP, nullcontext(), ["documents"], id="skip"),
            pytest.param(
                ErrorPolicy.RAISE,
                pytest.raises(RuntimeError, match="Document write failed"),
                [],
                id="raise",
            ),
        ],
    )
    async def test_a_failed_document_write_follows_the_error_policy(
        self,
        policy: ErrorPolicy,
        expectation: AbstractContextManager[Any],
        failed: list[str],
    ) -> None:
        """SKIP records a storage failure and RAISE propagates."""
        store = _store_failing_on(DOCUMENT_LABEL)
        failures: list[StageFailure] = []

        with expectation:
            result = await self._ingest_empty(store, policy)
            failures = result.storage.failures

        assert [failure.item_id for failure in failures] == failed

    @pytest.mark.parametrize("policy", [ErrorPolicy.RAISE, ErrorPolicy.SKIP])
    async def test_a_reported_document_failure_is_kept_as_a_failure(
        self, policy: ErrorPolicy
    ) -> None:
        """A failure the store reports for one document shows as a storage failure."""
        store = AsyncMock()
        store.upsert_nodes.return_value = UpsertResult(
            failures=[UpsertFailure(id="d", error_type="WriteError", error_message="x")]
        )

        result = await self._ingest_empty(store, policy)

        assert [failure.item_id for failure in result.storage.failures] == ["d"]
