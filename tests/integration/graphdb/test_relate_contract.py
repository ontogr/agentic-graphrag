"""Relate persists committed writes and rolls back failed transactions."""

import asyncio
import os
import sys
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any, TypeVar

import pytest
import relate

from agrag.graphdb import RelateGraphStore, RelateSettings
from agrag.graphdb.base import GraphStoreTransaction
from agrag.graphdb.errors import GraphStoreBusyError, GraphStoreError
from tests.integration._backend import build_test_store, selected_backend


_T = TypeVar("_T")


async def test_transaction_rollback_and_reopen() -> None:
    """An aborted write is absent after closing and reopening the store."""
    if selected_backend() != "relate":
        pytest.skip("requires the Relate backend")
    store = build_test_store()
    await store.connect()
    try:
        await store.execute_write("CREATE (:Probe {id: 'saved'})")

        async def abort(tx: GraphStoreTransaction) -> None:
            await tx.execute_write("CREATE (:Probe {id: 'aborted'})")
            raise RuntimeError("abort")

        with pytest.raises(RuntimeError, match="abort"):
            await store.run_in_transaction(abort)
    finally:
        await store.close()
    store = build_test_store()
    await store.connect()
    try:
        rows = await store.execute_read("MATCH (p:Probe) RETURN p.id AS id")
        assert rows == [{"id": "saved"}]
    finally:
        await store.close()


async def test_cancelled_transaction_rolls_back_and_drops_waiting_write() -> None:
    """Cancelling a transaction or a queued write leaves neither write visible."""
    if selected_backend() != "relate":
        pytest.skip("requires the Relate backend")
    async with build_test_store() as store:
        written = asyncio.Event()
        ready = asyncio.Event()

        async def transaction(tx: GraphStoreTransaction) -> None:
            await tx.execute_write("CREATE (:Probe {id: 'uncommitted'})")
            assert await store.execute_read("MATCH (p:Probe) RETURN p.id AS id") == [
                {"id": "uncommitted"}
            ]
            written.set()
            await asyncio.Future()

        async def waiting_write() -> None:
            ready.set()
            await store.execute_write("CREATE (:Probe {id: 'queued'})")

        active = asyncio.create_task(store.run_in_transaction(transaction))
        await asyncio.wait_for(written.wait(), timeout=5)
        waiting = asyncio.create_task(waiting_write())
        await ready.wait()
        waiting.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiting
        active.cancel()
        with pytest.raises(asyncio.CancelledError):
            await active

        assert await store.execute_read("MATCH (p:Probe) RETURN p.id AS id") == []


async def test_acknowledged_write_survives_writer_kill(tmp_path: Path) -> None:
    """A second writer is refused until the first exits, then reads its commit."""
    if selected_backend() != "relate":
        pytest.skip("requires the Relate backend")
    script = """
import asyncio
import os
import sys
from agrag.graphdb import build_graph_store

async def main():
    async with build_graph_store("relate") as store:
        await store.execute_write("CREATE (:Probe {id: 'saved'})")
        print("saved", flush=True)
        await asyncio.Future()

asyncio.run(main())
"""
    writer = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        script,
        cwd=tmp_path,
        env={**os.environ, "AGRAG_GRAPH_DIR": str(tmp_path / ".agrag")},
        stdout=asyncio.subprocess.PIPE,
    )
    store = RelateGraphStore(settings=RelateSettings(graph_dir=tmp_path / ".agrag"))
    try:
        assert writer.stdout is not None
        assert (
            await asyncio.wait_for(writer.stdout.readline(), timeout=10) == b"saved\n"
        )
        with pytest.raises(GraphStoreBusyError, match="graph busy"):
            await store.connect()
    finally:
        if writer.returncode is None:
            writer.kill()
        await writer.wait()

    async with store:
        assert await store.execute_read("MATCH (p:Probe) RETURN p.id AS id") == [
            {"id": "saved"}
        ]


async def test_store_version_checks_and_backup(tmp_path: Path) -> None:
    """The store can read an upgrade backup and refuses a newer format marker."""
    if selected_backend() != "relate":
        pytest.skip("requires the Relate backend")
    directory = tmp_path / "graph"
    store = RelateGraphStore(settings=RelateSettings(graph_dir=directory))
    marker = directory / "relate-version"
    async with store:
        await store.execute_write("CREATE (:Probe {id: 'before upgrade'})")

    installed = marker.read_text(encoding="utf-8")
    marker.write_text("1.4.0\n", encoding="utf-8")
    async with store:
        assert marker.read_text(encoding="utf-8") == installed

    backup = directory / "relate-backup-1.4.0"
    assert (backup / marker.name).read_text(encoding="utf-8") == "1.4.0\n"
    with relate.connect(str(backup / "relate")) as saved:
        rows = saved.execute("MATCH (p:Probe) RETURN p.id AS id").fetchall()
        assert [row.data() for row in rows] == [{"id": "before upgrade"}]

    marker.write_text("999.0.0\n", encoding="utf-8")
    with pytest.raises(GraphStoreError, match="uses Relate 999.0.0"):
        await store.connect()


@pytest.mark.parametrize(
    ("operation", "expected"),
    [("execute", []), ("commit", [{"id": "test"}])],
)
async def test_cancelling_a_running_write_waits_for_relates_result(
    monkeypatch: pytest.MonkeyPatch, operation: str, expected: list[dict[str, str]]
) -> None:
    """A cancelled statement rolls back, and a dispatched commit may persist."""
    if selected_backend() != "relate":
        pytest.skip("requires the Relate backend")
    loop = asyncio.get_running_loop()
    running = asyncio.Event()
    release = Event()

    def pause(call: Callable[..., _T]) -> Callable[..., _T]:
        def blocked(*args: Any, **kwargs: Any) -> _T:
            loop.call_soon_threadsafe(running.set)
            if not release.wait(timeout=5):
                raise TimeoutError("test did not release the write")
            return call(*args, **kwargs)

        return blocked

    async with build_test_store() as store:
        with monkeypatch.context() as patch:
            patch.setattr(
                relate.Connection,
                operation,
                pause(getattr(relate.Connection, operation)),
            )
            writing = asyncio.create_task(
                store.execute_write("CREATE (:Probe {id: 'test'})")
            )
            try:
                await asyncio.wait_for(running.wait(), timeout=5)
                writing.cancel()
                await asyncio.sleep(0)
                assert not writing.done()
            finally:
                release.set()
                writing.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await writing

        assert await store.execute_read("MATCH (p:Probe) RETURN p.id AS id") == expected
