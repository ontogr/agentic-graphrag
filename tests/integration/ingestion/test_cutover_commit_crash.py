"""Verify recovery after a writer dies inside a graph commit."""

import asyncio
import os
import signal
import sys
from pathlib import Path
from typing import Any
from unittest.mock import patch
from uuid import UUID, uuid4

import pytest

import agrag.ingestion._cutover as cutover
from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.cypher.cutover_job_write import clear_pending_node_tags_query
from agrag.graphdb import build_graph_store
from agrag.graphdb.base import GraphStoreTransaction
from tests.integration._backend import isolated_test_store, selected_backend
from tests.integration._cutover_job import age_lease
from tests.integration.ingestion.test_cutover_crash_recovery import (
    _document,
    _job_status,
    _NoopExtractor,
    _open_graph,
    _tagged_rows,
)


_ORIGINAL = "The first version of the harbor log."
_REVISED = "The revised harbor log records two boats."


async def _interrupt_update(document_key: str) -> None:
    """Kill the writer at the backend's commit boundary."""
    backend = "falkordb" if selected_backend() == "falkordb" else "neo4j"
    store = build_graph_store(backend)
    await store.connect()
    graph = await _open_graph(store, _NoopExtractor())

    if backend == "falkordb":

        async def interrupt_tag_clear(
            txn: GraphStoreTransaction, *, job_id: UUID
        ) -> None:
            """Clear the chunk tag and die before the edge tag is cleared."""
            await txn.execute_write(
                clear_pending_node_tags_query(CHUNK_LABEL), {"job_id": str(job_id)}
            )
            os.kill(os.getpid(), signal.SIGKILL)

        interrupt = patch.object(cutover, "clear_job_tags", interrupt_tag_clear)
    else:
        apply_commit_steps = cutover.apply_commit_steps

        async def interrupt_commit(*args: Any, **kwargs: Any) -> int:
            """Die after the transaction writes and before it can commit."""
            await apply_commit_steps(*args, **kwargs)
            os.kill(os.getpid(), signal.SIGKILL)
            raise RuntimeError("SIGKILL returned")

        interrupt = patch.object(cutover, "apply_commit_steps", interrupt_commit)

    with interrupt:
        await graph.update(document_key, text=_REVISED)
    raise RuntimeError("The update returned without reaching the crash point")


class TestCutoverCommitCrash:
    """A reopened graph can finish an update interrupted at commit."""

    async def test_reopens_after_writer_dies_during_commit(
        self, tmp_path: Path
    ) -> None:
        """Recover one current version and remove all pending tags."""
        backend = selected_backend()
        if backend not in ("neo4j", "falkordb"):
            pytest.skip("Requires the Neo4j or FalkorDB commit path")

        document_key = f"crash://commit-{uuid4().hex}"
        async with isolated_test_store() as (store, environment):
            await store.connect()
            graph = await _open_graph(store, _NoopExtractor())
            await graph.add(documents=[_document(document_key, _ORIGINAL)])

            output_path = tmp_path / "worker.log"
            with output_path.open("wb") as output:
                worker = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "tests.integration.ingestion.test_cutover_commit_crash",
                    document_key,
                    cwd=Path(__file__).resolve().parents[3],
                    env={**os.environ, **environment},
                    stdout=output,
                    stderr=asyncio.subprocess.STDOUT,
                )
            try:
                # Wait on the process, not its pipes: a child it spawned can
                # keep an output pipe open after the SIGKILL.
                await asyncio.wait_for(worker.wait(), timeout=30)
            except TimeoutError:
                worker.kill()
                await worker.wait()
                pytest.fail(f"Worker never crashed:\n{output_path.read_text()}")
            assert worker.returncode == -signal.SIGKILL, output_path.read_text()

            jobs = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $document_key}) "
                "RETURN job.id AS id, job.state AS state, "
                "coalesce(job.commit_started, false) AS commit_started",
                {"document_key": document_key},
            )
            assert len(jobs) == 1
            assert jobs[0]["state"] == "pending"
            assert jobs[0]["commit_started"] is (backend == "falkordb")
            job_id = str(jobs[0]["id"])
            assert (await _tagged_rows(store, job_id))[1] > 0
            pending_chunks = await store.execute_read(
                "MATCH (c:Chunk {_pending_job_id: $job_id}) RETURN count(c) AS total",
                {"job_id": job_id},
            )
            assert pending_chunks == [{"total": 0 if backend == "falkordb" else 1}]

            await age_lease(store, document_key)
            async with isolated_test_store() as (reopened, _):
                await reopened.connect()
                async with asyncio.timeout(60):
                    await _open_graph(reopened, _NoopExtractor())
                assert await _job_status(reopened, document_key) == "done"
                assert await _tagged_rows(reopened, job_id) == (0, 0)
                current = await reopened.execute_read(
                    "MATCH (:Document {document_key: $document_key})"
                    "-[r:HAS_PART]->(c:Chunk) "
                    "WHERE r.invalid_at IS NULL RETURN c.text AS text",
                    {"document_key": document_key},
                )
                assert current == [{"text": _REVISED}]


if __name__ == "__main__":
    asyncio.run(_interrupt_update(sys.argv[1]))
