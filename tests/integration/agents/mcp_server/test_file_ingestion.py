"""Exercise file ingestion through the in-memory MCP client.

Files are read only from the working directory and MCP_INGEST_ROOTS. The
roots are checked when each file is opened, so a symbolic link or a parent
path cannot reach a file outside them.
"""

import contextlib
import os
import threading
import time
import zipfile
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from docx import Document as DocxDocument
from mcp import Client

from agrag.graphdb.base import GraphStore
from agrag.mcp_server import conversion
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
            await run_job(client, "agrag_apply_schema_additions", {"schema": "default"})
            job = await run_job(client, "agrag_add_file", {"path": str(harbor)})
            listed = await client.call_tool("agrag_list_documents", {})
            listed_work = await client.call_tool(
                "agrag_list_pending_work", {"kind": "extraction"}
            )

        keys = [row["document_key"] for row in listed.structured_content["documents"]]
        prompt = listed_work.structured_content["items"][0]["input"]["text"]
        assert job["state"] == "done"
        assert keys == [os.path.realpath(harbor)]
        assert "Title: harbor.txt\n" in prompt
        assert os.path.realpath(root) not in prompt

    async def test_markdown_file_keeps_its_headings_and_table(
        self, empty_store: GraphStore, tmp_path: Path
    ) -> None:
        """Headings and tables survive, and a hit fetches the passage it names."""
        notes = tmp_path / "Notes.MD"
        notes.write_text(
            "# Harbor\n\n## Ferries\n\nThe lighthouse logged ferries.\n\n"
            "| Ferry | Berth |\n|---|---|\n| Aurora | 4 |\n",
            encoding="utf-8",
        )
        settings = {"ingest_roots": str(tmp_path)}

        async with Client(graph_server(empty_store, **settings)) as client:
            job = await run_job(client, "agrag_add_file", {"path": str(notes)})
            found = await client.call_tool(
                "agrag_search_evidence", {"query": "lighthouse", "mode": "lexical"}
            )
            hit = found.structured_content["hits"][0]
            fetched = await client.call_tool(
                "agrag_fetch_evidence", {"evidence_ids": [hit["evidence_id"]]}
            )
            parents = await client.call_tool(
                "agrag_navigate_document_tree",
                {"evidence_id": hit["evidence_id"], "relation": "parent"},
            )
            tables = await empty_store.execute_read(
                "MATCH (t:Table) RETURN t.columns AS columns", {}
            )

        assert job["state"] == "done", job
        assert hit["heading_path"] == ["Harbor", "Ferries"]
        assert "The lighthouse logged ferries." in text_of(fetched)
        assert parents.structured_content["items"][0]["heading_path"] == [
            "Harbor",
            "Ferries",
        ]
        assert [row["columns"] for row in tables] == [["Ferry", "Berth"]]

    async def test_docx_file_is_added_with_its_headings(
        self, empty_store: GraphStore, tmp_path: Path
    ) -> None:
        """A binary DOCX file is accepted and keeps its headings."""
        report = tmp_path / "report.docx"
        source = DocxDocument()
        source.add_heading("Harbor", level=1)
        source.add_heading("Ferries", level=2)
        source.add_paragraph("The lighthouse logged ferries.")
        source.save(str(report))
        settings = {"ingest_roots": str(tmp_path)}

        async with Client(graph_server(empty_store, **settings)) as client:
            job = await run_job(client, "agrag_add_file", {"path": str(report)})
            found = await client.call_tool(
                "agrag_search_evidence", {"query": "lighthouse", "mode": "lexical"}
            )

        assert job["state"] == "done", job
        assert found.structured_content["hits"][0]["heading_path"] == [
            "Harbor",
            "Ferries",
        ]

    async def test_headings_only_file_can_be_searched(
        self, empty_store: GraphStore, tmp_path: Path
    ) -> None:
        """An outline with no body text still returns its headings as a passage."""
        outline = tmp_path / "outline.md"
        outline.write_text("# Harbor\n\n## Lighthouse\n", encoding="utf-8")
        settings = {"ingest_roots": str(tmp_path)}

        async with Client(graph_server(empty_store, **settings)) as client:
            job = await run_job(client, "agrag_add_file", {"path": str(outline)})
            found = await client.call_tool(
                "agrag_search_evidence", {"query": "lighthouse", "mode": "lexical"}
            )
            hits = found.structured_content["hits"]
            fetched = await client.call_tool(
                "agrag_fetch_evidence",
                {"evidence_ids": [hit["evidence_id"] for hit in hits]},
            )

        assert job["state"] == "done", job
        assert len(hits) == 1
        assert "Lighthouse" in text_of(fetched)

    async def test_a_slow_conversion_is_stopped_and_the_next_one_runs(
        self,
        empty_store: GraphStore,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A timed-out conversion fails its job and releases the write lease."""
        notes = tmp_path / "notes.md"
        notes.write_text("# Harbor\n\nThe lighthouse logged ferries.\n")
        # Large enough that converting it takes far longer than the patched limit.
        slow = tmp_path / "slow.md"
        slow.write_text("## Berth\n\nA ferry docked.\n\n" * 20_000)
        settings = {"ingest_roots": str(tmp_path)}

        async with Client(graph_server(empty_store, **settings)) as client:
            # Start the worker first, so the limit stops a running conversion.
            await run_job(client, "agrag_add_file", {"path": str(notes)})
            with monkeypatch.context() as patched:
                patched.setattr(conversion, "CONVERSION_TIMEOUT_SECONDS", 0.2)
                stopped = await run_job(client, "agrag_add_file", {"path": str(slow)})
            notes.write_text("# Harbor\n\nThe lighthouse closed.\n")
            next_job = await run_job(client, "agrag_add_file", {"path": str(notes)})

        assert stopped["state"] == "failed", stopped
        assert "longer than" in stopped["error"]
        assert next_job["state"] == "done", next_job

    async def test_refuses_an_office_file_that_unpacks_too_large(
        self, empty_store: GraphStore, tmp_path: Path
    ) -> None:
        """A small archive with huge contents is refused before conversion."""
        packed = tmp_path / "packed.docx"
        with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", bytes(60_000_000))
        settings = {"ingest_roots": str(tmp_path)}

        async with Client(graph_server(empty_store, **settings)) as client:
            result = await client.call_tool("agrag_add_file", {"path": str(packed)})

        assert result.is_error is True
        assert "unpacks" in text_of(result)

    async def test_unreadable_files_store_nothing_and_publish_no_schema(
        self, empty_store: GraphStore, tmp_path: Path
    ) -> None:
        """A corrupt DOCX fails its job and a binary text file is refused."""
        corrupt = tmp_path / "corrupt.docx"
        corrupt.write_bytes(b"\xff\x00 not a document")
        binary = tmp_path / "binary.txt"
        binary.write_bytes(b"\xff\x00")
        settings = {"ingest_roots": str(tmp_path)}

        async with Client(graph_server(empty_store, **settings)) as client:
            job = await run_job(client, "agrag_add_file", {"path": str(corrupt)})
            refused = await client.call_tool("agrag_add_file", {"path": str(binary)})
            schema = await client.call_tool("agrag_get_schema", {})
            listed = await client.call_tool("agrag_list_documents", {})

        assert job["state"] == "failed", job
        assert "not UTF-8" in text_of(refused)
        assert schema.is_error, schema.structured_content
        assert listed.structured_content["documents"] == []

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
            await run_job(client, "agrag_apply_schema_additions", {"schema": "default"})
            results = [
                await client.call_tool("agrag_add_file", {"path": path})
                for path in refused
            ]
            listed = await client.call_tool("agrag_list_documents", {})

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
            await run_job(client, "agrag_apply_schema_additions", {"schema": "default"})
            threading.Thread(target=open_writer_later, daemon=True).start()
            started = time.monotonic()
            result = await client.call_tool("agrag_add_file", {"path": str(pipe)})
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
            await run_job(writer, "agrag_apply_schema_additions", {"schema": "default"})
        narrow = graph_server(empty_store, scope_document_keys=key, **settings)
        async with Client(narrow) as client:
            job = await run_job(client, "agrag_add_file", {"path": "./harbor.txt"})
            listed = await client.call_tool("agrag_list_documents", {})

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
            await run_job(writer, "agrag_apply_schema_additions", {"schema": "default"})
        narrow = graph_server(
            empty_store,
            ingest_roots=str(root),
            scope_document_keys="reports/",
        )
        async with Client(narrow) as client:
            result = await client.call_tool("agrag_add_file", {"path": str(harbor)})

        assert result.is_error is True
        assert "outside the configured scope" in text_of(result)
