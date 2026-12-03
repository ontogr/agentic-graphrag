"""Exercise file ingestion through the in-memory MCP client.

Files are read only from the working directory and MCP_INGEST_ROOTS. The
roots are checked when each file is opened, so a symbolic link or a parent
path cannot reach a file outside them.
"""

import contextlib
import os
import threading
import time
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from mcp import Client

from agrag.graphdb.base import GraphStore
from tests.integration._backend import isolated_test_store
from tests.integration.agents.mcp_server._graph_client import (
    graph_server,
    run_job,
    text_of,
)


@pytest.fixture
async def empty_store() -> AsyncIterator[GraphStore]:
    """Yield an unconnected store whose graph has no schema yet."""
    async with isolated_test_store() as (store, _environment):
        yield store


class TestMcpFileIngestion:
    """Only files under the configured roots and inside the scope are read."""

    async def test_adds_a_file_under_a_configured_root(
        self, empty_store: GraphStore, tmp_path: Path
    ) -> None:
        """A file inside an ingestion root becomes a stored document."""
        root = tmp_path / "roots"
        root.mkdir()
        harbor = root / "harbor.txt"
        harbor.write_text("The lighthouse logged ferries.", encoding="utf-8")
        settings = {"ingest_roots": str(root)}

        async with Client(graph_server(empty_store, **settings)) as client:
            await run_job(client, "apply_schema_additions", {"schema": "default"})
            job = await run_job(client, "add_file", {"path": str(harbor)})
            listed = await client.call_tool("list_documents", {})

        keys = [row["document_key"] for row in listed.structured_content["documents"]]
        assert job["state"] == "done"
        assert keys == [os.path.realpath(harbor)]

    async def test_refuses_paths_that_leave_the_roots_and_stores_nothing(
        self, empty_store: GraphStore, tmp_path: Path
    ) -> None:
        """Parent paths, symbolic links, globs and out-of-scope keys are refused."""
        root = tmp_path / "roots"
        root.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_text("Outside the roots.", encoding="utf-8")
        (root / "escape.txt").symlink_to(outside)
        refused = [
            str(root / ".." / "outside.txt"),
            str(root / "escape.txt"),
            str(root / "*.txt"),
            str(outside),
        ]
        settings = {"ingest_roots": str(root)}

        async with Client(graph_server(empty_store, **settings)) as client:
            await run_job(client, "apply_schema_additions", {"schema": "default"})
            results = [
                await client.call_tool("add_file", {"path": path}) for path in refused
            ]
            listed = await client.call_tool("list_documents", {})

        for path, result in zip(refused, results, strict=True):
            assert result.is_error is True, path
        assert listed.structured_content["documents"] == []

    @pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs named pipes")
    async def test_fifo_in_a_root_is_refused_without_stalling_the_server(
        self, empty_store: GraphStore, tmp_path: Path
    ) -> None:
        """A named pipe with no writer is refused and does not block the event loop."""
        root = tmp_path / "roots"
        root.mkdir()
        pipe = root / "pipe.txt"
        os.mkfifo(pipe)

        def open_writer_later() -> None:
            time.sleep(1.0)
            with contextlib.suppress(OSError):
                os.close(os.open(pipe, os.O_WRONLY | os.O_NONBLOCK))

        settings = {"ingest_roots": str(root)}

        async with Client(graph_server(empty_store, **settings)) as client:
            await run_job(client, "apply_schema_additions", {"schema": "default"})
            threading.Thread(target=open_writer_later, daemon=True).start()
            started = time.monotonic()
            result = await client.call_tool("add_file", {"path": str(pipe)})
            elapsed = time.monotonic() - started

        assert result.is_error is True
        assert elapsed < 0.5

    async def test_dot_components_resolve_to_the_scoped_document_key(
        self, empty_store: GraphStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A harmless dot component keeps the resolved key and the scope check."""
        root = tmp_path / "roots"
        root.mkdir()
        harbor = root / "harbor.txt"
        harbor.write_text("The lighthouse logged ferries.", encoding="utf-8")
        monkeypatch.chdir(root)
        key = os.path.realpath(harbor)
        settings = {"ingest_roots": str(root)}

        async with Client(graph_server(empty_store, **settings)) as writer:
            await run_job(writer, "apply_schema_additions", {"schema": "default"})
        narrow = graph_server(empty_store, scope_document_keys=key, **settings)
        async with Client(narrow) as client:
            job = await run_job(client, "add_file", {"path": "./harbor.txt"})
            listed = await client.call_tool("list_documents", {})

        keys = [row["document_key"] for row in listed.structured_content["documents"]]
        assert job["state"] == "done"
        assert keys == [key]

    async def test_refuses_a_file_outside_the_document_scope(
        self, empty_store: GraphStore, tmp_path: Path
    ) -> None:
        """A file inside a root is refused when the scope does not include it."""
        root = tmp_path / "roots"
        root.mkdir()
        harbor = root / "harbor.txt"
        harbor.write_text("The lighthouse logged ferries.", encoding="utf-8")

        async with Client(graph_server(empty_store, ingest_roots=str(root))) as writer:
            await run_job(writer, "apply_schema_additions", {"schema": "default"})
        narrow = graph_server(
            empty_store,
            ingest_roots=str(root),
            scope_document_keys="reports/",
        )
        async with Client(narrow) as client:
            result = await client.call_tool("add_file", {"path": str(harbor)})

        assert result.is_error is True
        assert "outside the configured scope" in text_of(result)
