"""Exercise cutover leases held by live and killed writers."""

import asyncio
import os
import signal
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest

import agrag.ingestion._ingest as ingest
from agrag.common.data_models.document_run import DocumentRunState
from agrag.common.data_models.graph_record import DeferredWrites
from agrag.common.data_models.vector_record import VectorWork
from agrag.graphdb import build_graph_store
from agrag.graphdb.base import GraphStore
from agrag.ingestion._cutover import CutoverJobLeaseError, run_cutover_job
from agrag.ingestion.settings import CutoverJobSettings
from tests.integration._backend import isolated_test_store, selected_backend
from tests.integration.ingestion.test_cutover_crash_recovery import (
    _document,
    _NoopExtractor,
    _open_graph,
)


# Give recovery time on busy runners while keeping its deadline well before
# the killed writer's lease expires.
_TAKEOVER_TIMEOUT_SECONDS = 90
_TAKEOVER_LEASE_TTL_SECONDS = 180

# A contender that waits for a live lease to expire would hang on its holder's
# renewal, so this bound stays below the 60-second TTL.
_LEASE_REFUSAL_TIMEOUT_SECONDS = 30


async def _write_under_lease(
    store: GraphStore,
    document_key: str,
    pending_write: Callable[[UUID], Awaitable[None]],
    *,
    settings: CutoverJobSettings | None = None,
) -> None:
    """Run a cutover whose pending writes are supplied by the test."""

    async def cleanup(
        _affected: list[UUID],
        _seeds: list[UUID],
        _created: list[UUID],
        _work: VectorWork,
    ) -> None:
        return None

    await run_cutover_job(
        verb="add",
        created_entity_ids=[],
        document_key=document_key,
        affected_entity_ids=[],
        graph_store=store,
        settings=settings if settings is not None else CutoverJobSettings(),
        pending_write=pending_write,
        cleanup=cleanup,
        deferred=DeferredWrites(),
    )


async def _hold_in_subprocess(document_key: str, mode: str) -> None:
    """Signal lease acquisition and wait to be killed by the parent."""
    backend = selected_backend()
    if backend not in ("neo4j", "falkordb", "relate"):
        raise ValueError(backend)
    store = build_graph_store(backend)
    await store.connect()
    graph = await _open_graph(
        store, _NoopExtractor(), lease_ttl_seconds=_TAKEOVER_LEASE_TTL_SECONDS
    )

    async def hold(*_args: Any, **_kwargs: Any) -> None:
        """Signal only after the job acquired its lease."""
        print("lease held", flush=True)
        await asyncio.Event().wait()

    if mode == "open":
        with pytest.MonkeyPatch.context() as monkeypatch:
            monkeypatch.setattr(ingest, "ingest_chunks", hold)
            await graph.add(documents=[_document(document_key, "A new harbor log.")])
    else:
        await _write_under_lease(
            store,
            document_key,
            hold,
            settings=CutoverJobSettings(lease_ttl_seconds=_TAKEOVER_LEASE_TTL_SECONDS),
        )


class TestCutoverDeadLease:
    """A dead local writer stops blocking work before its lease expires."""

    @pytest.mark.parametrize("reopen", [False, True], ids=["add", "open"])
    async def test_add_proceeds_after_killing_writer(self, *, reopen: bool) -> None:
        """Publish the document immediately after killing its lease holder."""
        document_key = f"lease://{uuid4().hex}"
        async with isolated_test_store() as (store, environment):
            graph = await _open_graph(store, _NoopExtractor())
            await store.close()

            worker = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "tests.integration.ingestion.test_cutover_dead_lease",
                document_key,
                "open" if reopen else "add",
                cwd=Path(__file__).resolve().parents[3],
                env={**os.environ, **environment},
                stdout=asyncio.subprocess.PIPE,
            )
            try:
                if worker.stdout is None:
                    raise RuntimeError("Writer stdout pipe was not created")
                async with asyncio.timeout(30):
                    assert (await worker.stdout.readline()).strip() == b"lease held"
                    if sys.platform == "win32":
                        worker.kill()
                        assert await worker.wait() != 0
                    else:
                        os.kill(worker.pid, signal.SIGKILL)
                        assert await worker.wait() == -signal.SIGKILL
            finally:
                if worker.returncode is None:
                    worker.kill()
                    await worker.wait()

            await store.connect()
            async with asyncio.timeout(_TAKEOVER_TIMEOUT_SECONDS):
                if reopen:
                    graph = await _open_graph(store, _NoopExtractor())
                    [resumed] = await graph.list_documents()
                    assert resumed.document_key == document_key
                    assert resumed.run is not None
                    assert resumed.run.state is DocumentRunState.COMPLETE
                await graph.add(
                    documents=[_document(document_key, "A new harbor log.")]
                )
                [published] = await graph.list_documents()
                assert published.document_key == document_key
                assert published.run is not None
                assert published.run.state is DocumentRunState.COMPLETE

    async def test_live_writer_keeps_its_lease(self) -> None:
        """A second cutover cannot enter pending writes while the first is live."""
        document_key = f"lease://{uuid4().hex}"
        acquired = asyncio.Event()
        finish = asyncio.Event()

        async def hold(_job_id: UUID) -> None:
            """Hold the first lease until the contender has tried."""
            acquired.set()
            await finish.wait()

        async def unexpected_write(_job_id: UUID) -> None:
            """Fail if a contender reaches the pending write."""
            pytest.fail("A live writer's cutover lease was taken")

        async with isolated_test_store() as (store, _):
            await _open_graph(store, _NoopExtractor())
            async with asyncio.TaskGroup() as group:
                group.create_task(_write_under_lease(store, document_key, hold))
                try:
                    async with asyncio.timeout(_LEASE_REFUSAL_TIMEOUT_SECONDS):
                        await acquired.wait()
                        with pytest.raises(CutoverJobLeaseError):
                            await _write_under_lease(
                                store, document_key, unexpected_write
                            )
                finally:
                    finish.set()


if __name__ == "__main__":
    asyncio.run(_hold_in_subprocess(sys.argv[1], sys.argv[2]))
