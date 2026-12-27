"""Integration tests for the shared graph owner and its stdio proxies.

Each client starts a real stdio proxy process. The proxies share one owner
process per graph, which serves over loopback HTTP with a bearer token. The
owner uses the bag-of-words embedder, so no model is downloaded and no
language model is called.
"""

import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any, Literal

import anyio
import httpx
import pytest
from docx import Document as DocxDocument
from mcp import Client, StdioServerParameters
from mcp.client.session import ClientRequestContext
from mcp.types import ElicitRequestFormParams, ElicitRequestParams, ElicitResult

from agrag.chunking import Chunker
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.extraction import (
    ExtractedClaim,
    ExtractedEntity,
    ExtractedRelation,
    ExtractionResult,
)
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    RelationType,
)
from agrag.common.data_models.mcp_job import MCP_JOB_LABEL
from agrag.graphdb.base import GraphStore
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.mcp_server.owner.layout import file_lock, owner_layout
from agrag.mcp_server.owner.proxy import DEFAULT_OWNER_COMMAND
from agrag.schema.loader import load_schema
from tests.integration._backend import (
    await_indexes,
    build_test_store,
    isolated_test_store,
    selected_backend,
)
from tests.integration.agents.mcp_server._graph_client import (
    finish_job,
    run_job,
    text_of,
)
from tests.integration.ingestion._name_answers import (
    REBUILD_MESSAGE,
    seed_raw_mention,
)
from tests.integration.retrieval.evidence import _scripted as mill
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    make_document,
    span_evidence_id,
)


_REPO_ROOT = Path(__file__).resolve().parents[4]
_ENTRY = Path(__file__).with_name("_owner_entries.py")
_DOCUMENT_KEY = "notes/harbor.txt"
_DOCUMENT_TEXT = "The lighthouse logged ferry signals."
_DEADLINE_SECONDS = 60.0


def _pid_is_alive(pid: int) -> bool:
    """Report whether a process id still names a running process."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _discovery_files(runtime: Path) -> Iterator[Path]:
    """Yield the discovery files that the owners under a runtime folder wrote."""
    yield from runtime.glob("agrag-*/*/discovery.json")


def _read_discovery(runtime: Path) -> dict[str, Any]:
    """Return the discovery record of the single owner for this test graph."""
    files = list(_discovery_files(runtime))
    assert len(files) == 1, files
    return json.loads(files[0].read_text(encoding="utf-8"))


def _owner_log(runtime: Path) -> str:
    """Return the text the owner wrote to its log file."""
    return "".join(
        path.read_text(encoding="utf-8") for path in runtime.glob("agrag-*/*/owner.log")
    )


def _proxy_parameters(
    environment: dict[str, str],
    runtime: Path,
    *,
    cwd: Path | None = None,
    **extra: str,
) -> StdioServerParameters:
    """Return the command that starts one stdio proxy for the test graph.

    Args:
        environment: Settings that select the isolated test graph.
        runtime: The runtime folder that holds the owner's discovery record.
        cwd: The working directory of the proxy. Defaults to the test's.
        **extra: Environment variables that replace the defaults.
    """
    return StdioServerParameters(
        command=sys.executable,
        args=[str(_ENTRY), "proxy"],
        env={
            **os.environ,
            **environment,
            "PYTHONPATH": str(_REPO_ROOT),
            "MCP_SCOPE_DOCUMENT_KEYS": "*",
            "XDG_RUNTIME_DIR": str(runtime),
            **extra,
        },
        cwd=str(cwd) if cwd is not None else os.getcwd(),
    )


@pytest.fixture
async def owned_graph(tmp_path: Path) -> AsyncIterator[tuple[dict[str, str], Path]]:
    """Yield the environment of one isolated graph and its runtime folder.

    Owners that a test leaves running are stopped at the end.
    """
    if selected_backend() != "relate":
        pytest.skip("requires the Relate backend")
    if sys.platform == "win32":
        pytest.skip("the owner tests signal processes with POSIX semantics")
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    async with isolated_test_store() as (_store, environment):
        yield environment, runtime
    for path in runtime.glob("agrag-*/*/discovery.json"):
        pid = json.loads(path.read_text(encoding="utf-8"))["pid"]
        if _pid_is_alive(pid):
            os.kill(pid, signal.SIGKILL)


async def _counts_without_recovery(store: GraphStore) -> tuple[int, int]:
    """Return the nodes and relationships, leaving out the recovery job record.

    An owner records its startup document recovery as a job node. Every other
    node counts, so a job that a write started would change the total.
    """
    rows = await store.execute_read(
        f"MATCH (n) WHERE NOT (n:{MCP_JOB_LABEL} AND n.kind = $kind) "
        "RETURN count(n) AS count",
        {"kind": "resume_document_runs"},
    )
    edges = await store.execute_read("MATCH ()-[r]->() RETURN count(r) AS count", {})
    return int(str(rows[0]["count"])), int(str(edges[0]["count"]))


class TestOwnerReadiness:
    """A cold embedding cache blocks embedding but leaves graph reads available."""

    @pytest.fixture
    async def seeded_graph(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> tuple[dict[str, str], Path, str]:
        """Keep data and a finished job from an owner that has already exited."""
        environment, runtime = owned_graph
        async with Client(_proxy_parameters(environment, runtime)) as client:
            schema = await run_job(
                client, "agrag_apply_schema_additions", {"schema": "default"}
            )
            assert schema["state"] == "done"
            job = await run_job(
                client,
                "agrag_add_document",
                {"document_key": _DOCUMENT_KEY, "text": _DOCUMENT_TEXT},
            )
            assert job["state"] == "done"
            os.kill(_read_discovery(runtime)["pid"], signal.SIGKILL)
        return environment, runtime, job["job_id"]

    async def test_lists_tools_and_reads_while_the_model_download_is_blocked(
        self, seeded_graph: tuple[dict[str, str], Path, str], tmp_path: Path
    ) -> None:
        """The first listing arrives within five seconds of starting the proxy."""
        environment, runtime, job_id = seeded_graph
        model_dir = tmp_path / "model"
        model_dir.mkdir()
        parameters = _proxy_parameters(
            environment, runtime, AGRAG_TEST_MODEL_DIR=str(model_dir)
        )

        started = time.monotonic()
        async with Client(parameters) as client:
            listing = await client.list_tools()
            elapsed = time.monotonic() - started
            assert "agrag_open" in {tool.name for tool in listing.tools}
            assert elapsed < 5
            with anyio.fail_after(3):
                while not (model_dir / "downloading").exists():
                    await anyio.sleep(0.02)

            query = {"query": "lighthouse"}
            blocked = await client.call_tool("agrag_search_themes", query)
            assert blocked.is_error
            assert "still preparing" in text_of(blocked)
            documents = await client.call_tool("agrag_list_documents", {})
            assert documents.structured_content["documents"][0]["document_key"] == (
                _DOCUMENT_KEY
            )
            job = await client.call_tool("agrag_get_job", {"job_id": job_id})
            assert job.structured_content["state"] == "done"
            pending = await client.call_tool(
                "agrag_list_pending_work", {"kind": "extraction"}
            )
            assert pending.is_error is False, text_of(pending)

            (model_dir / "release").touch()
            with anyio.fail_after(3):
                while (
                    result := await client.call_tool("agrag_search_themes", query)
                ).is_error:
                    assert "still preparing" in text_of(result)
                    await anyio.sleep(0.02)

    async def test_idle_owner_exits_while_the_download_is_blocked(
        self, owned_graph: tuple[dict[str, str], Path], tmp_path: Path
    ) -> None:
        """An in-progress download does not keep an owner with no sessions alive."""
        environment, runtime = owned_graph
        model_dir = tmp_path / "model"
        model_dir.mkdir()
        parameters = _proxy_parameters(
            environment,
            runtime,
            AGRAG_TEST_MODEL_DIR=str(model_dir),
            MCP_OWNER_IDLE_SECONDS="0.5",
        )
        async with Client(parameters) as client:
            await client.list_tools()
            pid = _read_discovery(runtime)["pid"]
            with anyio.fail_after(3):
                while not (model_dir / "downloading").exists():
                    await anyio.sleep(0.02)

        with anyio.fail_after(5):
            while _pid_is_alive(pid):
                await anyio.sleep(0.05)
        assert not (model_dir / "release").exists()
        assert list(_discovery_files(runtime)) == []

    @pytest.mark.parametrize(
        ("mode", "cause"),
        [
            ("fail", "fixture transfer failed"),
            ("timeout", "fixture transfer timed out"),
        ],
    )
    async def test_model_failure_reports_the_last_cause_and_the_owner_exits(
        self,
        seeded_graph: tuple[dict[str, str], Path, str],
        tmp_path: Path,
        mode: str,
        cause: str,
    ) -> None:
        """The failed owner reports three attempts and still exits when idle."""
        environment, runtime, _ = seeded_graph
        model_dir = tmp_path / "model"
        model_dir.mkdir()
        parameters = _proxy_parameters(
            environment,
            runtime,
            AGRAG_TEST_MODEL_DIR=str(model_dir),
            AGRAG_TEST_MODEL_MODE=mode,
            MCP_OWNER_IDLE_SECONDS="0.5",
        )
        async with Client(parameters) as client:
            pid = _read_discovery(runtime)["pid"]
            with anyio.fail_after(5):
                while True:
                    result = await client.call_tool(
                        "agrag_search_themes",
                        {"query": "lighthouse"},
                    )
                    if "still preparing" not in text_of(result):
                        break
                    await anyio.sleep(0.02)

            assert result.is_error
            assert "failed after 3 attempts" in text_of(result)
            assert cause in text_of(result)

        with anyio.fail_after(5):
            while _pid_is_alive(pid):
                await anyio.sleep(0.05)
        assert list(_discovery_files(runtime)) == []

    async def test_refuses_semantic_search_when_model_differs_from_stored_vectors(
        self, seeded_graph: tuple[dict[str, str], Path, str]
    ) -> None:
        """A model that differs from the stored placement blocks semantic search."""
        environment, runtime, _ = seeded_graph
        parameters = _proxy_parameters(
            environment, runtime, AGRAG_TEST_EMBEDDING_MODEL="another-mcp-model"
        )
        async with Client(parameters) as client:
            with anyio.fail_after(5):
                while True:
                    result = await client.call_tool(
                        "agrag_search_themes",
                        {"query": "lighthouse"},
                    )
                    if "still preparing" not in text_of(result):
                        break
                    await anyio.sleep(0.02)

        assert result.is_error
        assert "embedding_model" in text_of(result)

    async def test_old_graph_answers_searches_and_refuses_every_write(
        self, seeded_graph: tuple[dict[str, str], Path, str]
    ) -> None:
        """An old graph answers searches and refuses each write with a rebuild."""
        environment, runtime, _ = seeded_graph
        async with isolated_test_store() as (store, _environment):
            await store.connect()
            await seed_raw_mention(store, "Person")
            before = await _counts_without_recovery(store)

        parameters = _proxy_parameters(
            environment, runtime, MCP_OWNER_IDLE_SECONDS="0.5"
        )
        async with Client(parameters) as client:
            pid = _read_discovery(runtime)["pid"]
            with anyio.fail_after(_DEADLINE_SECONDS):
                while True:
                    search = await client.call_tool(
                        "agrag_search_themes", {"query": "lighthouse"}
                    )
                    if "still preparing" not in text_of(search):
                        break
                    await anyio.sleep(0.02)
            refusals = [
                await client.call_tool(
                    "agrag_add_document",
                    {"document_key": "notes/harbor.txt", "text": "Harbor log."},
                ),
                await client.call_tool(
                    "agrag_update_document",
                    {"document_key": _DOCUMENT_KEY, "text": "Revised log."},
                ),
                await client.call_tool(
                    "agrag_delete_document", {"document_key": _DOCUMENT_KEY}
                ),
                await client.call_tool(
                    "agrag_submit_work_results",
                    {
                        "kind": "extraction",
                        "results": [
                            {
                                "item_id": "missing",
                                "content_version": "0",
                                "output": {"entities": [], "relations": []},
                            }
                        ],
                    },
                ),
            ]

        assert search.is_error is False, text_of(search)
        for refusal in refusals:
            assert refusal.is_error is True
            assert REBUILD_MESSAGE in text_of(refusal)
        with anyio.fail_after(5):
            while _pid_is_alive(pid):
                await anyio.sleep(0.05)
        async with isolated_test_store() as (store, _environment):
            await store.connect()
            assert await _counts_without_recovery(store) == before


class TestWaitingJobs:
    """Cold owners save jobs that need embeddings and run them when ready."""

    async def test_waiting_schema_and_file_run_in_order(
        self, owned_graph: tuple[dict[str, str], Path], tmp_path: Path
    ) -> None:
        """The owner ingests the checked file snapshot after installing the schema."""
        environment, runtime = owned_graph
        source = tmp_path / "source.docx"
        docx = DocxDocument()
        docx.add_paragraph(_DOCUMENT_TEXT)
        docx.save(str(source))
        parameters = _proxy_parameters(
            environment, runtime, cwd=tmp_path, AGRAG_TEST_MODEL_DIR=str(tmp_path)
        )
        async with Client(parameters) as client:
            schema = await client.call_tool(
                "agrag_apply_schema_additions", {"schema": "default"}
            )
            assert schema.structured_content["state"] == "waiting"
            add = await client.call_tool("agrag_add_file", {"path": source.name})
            job_id = add.structured_content["job_id"]
            assert add.structured_content["state"] == "waiting"
            for tool, args in [
                ("agrag_update_document", {"text": "replacement"}),
                ("agrag_delete_document", {}),
                ("agrag_delete_document", {"purge": True}),
            ]:
                refused = await client.call_tool(
                    tool, {"document_key": str(source.resolve()), **args}
                )
                assert refused.is_error
                assert job_id in text_of(refused)
            source.unlink()

            (tmp_path / "release").touch()
            # The first Docling import in a new owner process takes several seconds.
            with anyio.fail_after(30):
                installed = await finish_job(
                    client, schema.structured_content["job_id"]
                )
                assert installed["state"] == "done"
                assert (await finish_job(client, job_id))["state"] == "done"
            listed = await client.call_tool("agrag_list_documents", {})

        keys = [row["document_key"] for row in listed.structured_content["documents"]]
        assert str(source) in keys

    async def test_waiting_first_add_publishes_the_default_schema_on_release(
        self, owned_graph: tuple[dict[str, str], Path], tmp_path: Path
    ) -> None:
        """A cold owner queues a first add and publishes the default schema later."""
        environment, runtime = owned_graph
        parameters = _proxy_parameters(
            environment, runtime, AGRAG_TEST_MODEL_DIR=str(tmp_path)
        )
        default_name = load_schema("default").name
        async with Client(parameters) as client:
            add = await client.call_tool(
                "agrag_add_document",
                {"document_key": _DOCUMENT_KEY, "text": _DOCUMENT_TEXT},
            )
            assert add.structured_content["state"] == "waiting"
            (tmp_path / "release").touch()
            with anyio.fail_after(20):
                done = await finish_job(client, add.structured_content["job_id"])
            stored = await client.call_tool("agrag_get_schema", {})

        assert done["state"] == "done"
        assert done["result"]["schema"] == default_name
        assert stored.structured_content["schema"]["name"] == default_name

    async def test_waiting_add_survives_owner_death(
        self, owned_graph: tuple[dict[str, str], Path], tmp_path: Path
    ) -> None:
        """A replacement owner completes the original job ID."""
        environment, runtime = owned_graph
        parameters = _proxy_parameters(
            environment, runtime, AGRAG_TEST_MODEL_DIR=str(tmp_path)
        )
        async with Client(parameters) as client:
            schema = await client.call_tool(
                "agrag_apply_schema_additions", {"schema": "default"}
            )
            assert schema.structured_content["state"] == "waiting"
            add = await client.call_tool(
                "agrag_add_document",
                {"document_key": _DOCUMENT_KEY, "text": _DOCUMENT_TEXT},
            )
            assert add.structured_content["state"] == "waiting"
            job_id = add.structured_content["job_id"]
            owner = _read_discovery(runtime)
            os.kill(owner["pid"], signal.SIGKILL)

        async with Client(parameters) as client:
            assert _read_discovery(runtime)["generation"] != owner["generation"]
            waiting = await client.call_tool("agrag_get_job", {"job_id": job_id})
            assert waiting.structured_content["state"] == "waiting"
            assert waiting.structured_content["embedding"] != "ready"
            assert waiting.structured_content["runs"] == []
            (tmp_path / "release").touch()
            with anyio.fail_after(6):
                done = await finish_job(client, job_id)

        assert done["state"] == "done"
        assert done["job_id"] == job_id
        assert done["embedding"] == "ready"
        [run] = done["runs"]
        assert run["state"] == "complete"
        assert run["chunks_done"] == run["chunks_total"]

    async def test_cancel_and_failure_are_terminal_for_waiting_jobs(
        self, owned_graph: tuple[dict[str, str], Path], tmp_path: Path
    ) -> None:
        """A cancelled job stays cancelled and a transfer failure fails other jobs."""
        environment, runtime = owned_graph
        parameters = _proxy_parameters(
            environment,
            runtime,
            AGRAG_TEST_MODEL_DIR=str(tmp_path),
            AGRAG_TEST_MODEL_MODE="fail_on_release",
        )
        async with Client(parameters) as client:
            schema = await client.call_tool(
                "agrag_apply_schema_additions", {"schema": "default"}
            )
            assert schema.structured_content["state"] == "waiting"
            oversized = await client.call_tool(
                "agrag_add_document",
                {"document_key": _DOCUMENT_KEY, "text": "é" * 500_001},
            )
            assert oversized.is_error
            assert "retry when the model is ready" in text_of(oversized)
            add = await client.call_tool(
                "agrag_add_document",
                {"document_key": _DOCUMENT_KEY, "text": _DOCUMENT_TEXT},
            )
            job_id = add.structured_content["job_id"]
            cancelled = await client.call_tool("agrag_cancel_job", {"job_id": job_id})
            assert cancelled.structured_content["cancellation_requested"] is True

            (tmp_path / "release").touch()
            with anyio.fail_after(5):
                failed = await finish_job(client, schema.structured_content["job_id"])
            job = await client.call_tool("agrag_get_job", {"job_id": job_id})

        assert failed["state"] == "failed"
        assert "failed after 3 attempts" in failed["error"]
        assert "fixture transfer failed" in failed["error"]
        assert job.structured_content["state"] == "cancelled"

    async def test_owner_resumes_an_interrupted_run_without_an_mcp_call(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """Starting the owner alone finishes an add interrupted after one chunk."""
        environment, runtime = owned_graph
        params = _proxy_parameters(environment, runtime, MCP_OWNER_IDLE_SECONDS="1")

        async def read_run_status():
            store = build_test_store()
            try:
                await store.connect()
                graph = Graph(
                    schema=load_schema("default"),
                    graph_store=store,
                    embedder=BagOfWordsEmbedder(),
                    extraction_settings=ExtractionSettings(client_work=True),
                )
                return await graph.document_run_status("notes/recovery.txt")
            finally:
                await store.close()

        with anyio.fail_after(15):
            interrupted = await anyio.run_process(
                [sys.executable, str(_ENTRY), "interrupt-run"],
                env=params.env,
                check=False,
            )
        assert interrupted.returncode == 23, interrupted.stderr
        unfinished = await read_run_status()
        assert unfinished is not None
        assert unfinished.state == "running"
        assert unfinished.chunks_done == 1
        assert unfinished.chunks_left > 0

        with anyio.fail_after(15):
            await anyio.run_process(
                [sys.executable, str(_ENTRY), "owner"],
                env=params.env,
            )
        complete = await read_run_status()
        assert complete is not None
        assert complete.state == "complete"
        assert complete.chunks_left == 0


class TestSessionIsolation:
    """Proxies on one owner keep their own scope, working directory and jobs."""

    async def test_sessions_with_different_scopes_see_only_their_own_documents(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """A proxy cannot list, read or cancel a job of a document it cannot see."""
        environment, runtime = owned_graph
        harbor = _proxy_parameters(
            environment, runtime, MCP_SCOPE_DOCUMENT_KEYS="notes/harbor.txt"
        )
        keep = _proxy_parameters(
            environment, runtime, MCP_SCOPE_DOCUMENT_KEYS="notes/keep.txt"
        )
        async with Client(
            _proxy_parameters(environment, runtime), raise_exceptions=True
        ) as setup:
            await run_job(setup, "agrag_apply_schema_additions", {"schema": "default"})

        async with (
            Client(harbor, raise_exceptions=True) as harbor_client,
            Client(keep, raise_exceptions=True) as keep_client,
        ):
            harbor_job = await run_job(
                harbor_client,
                "agrag_add_document",
                {"document_key": "notes/harbor.txt", "text": _DOCUMENT_TEXT},
            )
            keep_job = await run_job(
                keep_client,
                "agrag_add_document",
                {"document_key": "notes/keep.txt", "text": "A second ferry log."},
            )
            harbor_listing = await harbor_client.call_tool("agrag_list_documents", {})
            keep_listing = await keep_client.call_tool("agrag_list_documents", {})
            own_job = await harbor_client.call_tool(
                "agrag_get_job", {"job_id": harbor_job["job_id"]}
            )
            foreign_job = await harbor_client.call_tool(
                "agrag_get_job", {"job_id": keep_job["job_id"]}
            )
            foreign_cancel = await harbor_client.call_tool(
                "agrag_cancel_job", {"job_id": keep_job["job_id"]}
            )

        assert [
            row["document_key"]
            for row in harbor_listing.structured_content["documents"]
        ] == ["notes/harbor.txt"]
        assert [
            row["document_key"] for row in keep_listing.structured_content["documents"]
        ] == ["notes/keep.txt"]
        assert own_job.is_error is False
        assert foreign_job.is_error is True
        assert foreign_cancel.structured_content["cancellation_requested"] is False
        assert _owner_log(runtime).count("graph owner started") == 1

    async def test_relative_paths_resolve_against_each_sessions_directory(
        self, owned_graph: tuple[dict[str, str], Path], tmp_path: Path
    ) -> None:
        """Two proxies in different directories each add the file they name."""
        environment, runtime = owned_graph
        first_dir = tmp_path / "first"
        second_dir = tmp_path / "second"
        for directory, name in ((first_dir, "alpha.txt"), (second_dir, "beta.txt")):
            directory.mkdir()
            (directory / name).write_text(_DOCUMENT_TEXT, encoding="utf-8")
        first = _proxy_parameters(
            environment,
            runtime,
            cwd=first_dir,
            MCP_SCOPE_DOCUMENT_KEYS=f"{first_dir.resolve()}{os.sep}",
        )
        second = _proxy_parameters(
            environment,
            runtime,
            cwd=second_dir,
            MCP_SCOPE_DOCUMENT_KEYS=f"{second_dir.resolve()}{os.sep}",
        )
        async with (
            Client(
                _proxy_parameters(environment, runtime), raise_exceptions=True
            ) as setup,
            Client(first, raise_exceptions=True) as first_client,
            Client(second, raise_exceptions=True) as second_client,
        ):
            await run_job(setup, "agrag_apply_schema_additions", {"schema": "default"})
            first_added = await run_job(
                first_client, "agrag_add_file", {"path": "alpha.txt"}
            )
            second_added = await run_job(
                second_client, "agrag_add_file", {"path": "beta.txt"}
            )
            listed = await setup.call_tool("agrag_list_documents", {})

        keys = sorted(
            row["document_key"] for row in listed.structured_content["documents"]
        )
        assert first_added["state"] == "done"
        assert second_added["state"] == "done"
        assert keys == sorted(
            [
                str(first_dir.resolve() / "alpha.txt"),
                str(second_dir.resolve() / "beta.txt"),
            ]
        )
        assert _owner_log(runtime).count("graph owner started") == 1


class TestOwnerStartup:
    """Simultaneous first proxies start exactly one owner for the graph."""

    async def test_two_first_proxies_share_one_owner(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """Two proxies that start together reach one owner with one graph."""
        environment, runtime = owned_graph
        parameters = _proxy_parameters(environment, runtime)
        listings: dict[str, int] = {}

        async def list_tools(name: str) -> None:
            async with Client(parameters, raise_exceptions=True) as client:
                listings[name] = len((await client.list_tools()).tools)

        async with anyio.create_task_group() as group:
            group.start_soon(list_tools, "first")
            group.start_soon(list_tools, "second")

        assert listings["first"] == listings["second"] > 0
        assert _owner_log(runtime).count("graph owner started") == 1

        async with Client(parameters, raise_exceptions=True) as client:
            await run_job(client, "agrag_apply_schema_additions", {"schema": "default"})
            await run_job(
                client,
                "agrag_add_document",
                {"document_key": _DOCUMENT_KEY, "text": _DOCUMENT_TEXT},
            )
        async with Client(parameters, raise_exceptions=True) as client:
            listed = await client.call_tool("agrag_list_documents", {})

        keys = [row["document_key"] for row in listed.structured_content["documents"]]
        assert _DOCUMENT_KEY in keys
        assert _owner_log(runtime).count("graph owner started") == 1

    def test_default_owner_command_ignores_modules_in_the_project_folder(
        self, tmp_path: Path
    ) -> None:
        """A project folder with its own agrag package does not hide the real one."""
        (tmp_path / "agrag").mkdir()
        (tmp_path / "agrag" / "__init__.py").write_text("", encoding="utf-8")
        interpreter_flags = DEFAULT_OWNER_COMMAND[:-1]

        result = subprocess.run(
            [*interpreter_flags, "agrag.mcp_server.owner.layout"],
            cwd=tmp_path,
            env={**os.environ, "PYTHONPATH": str(_REPO_ROOT)},
            capture_output=True,
            text=True,
            check=False,
        )

        assert result.returncode == 0, result.stderr


class TestOwnerAuthentication:
    """The owner refuses requests without its bearer token and loopback host."""

    async def test_wrong_or_missing_bearer_is_refused(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """Requests without the current bearer get 401, and the right one passes."""
        environment, runtime = owned_graph
        async with Client(_proxy_parameters(environment, runtime)) as client:
            await client.list_tools()
            discovery = _read_discovery(runtime)
        health = f"{discovery['endpoint'].rsplit('/', 1)[0]}/healthz"

        with httpx.Client(trust_env=False) as plain:
            missing = plain.get(health)
            wrong = plain.get(health, headers={"Authorization": "Bearer nope"})
            right = plain.get(
                health,
                headers={"Authorization": f"Bearer {discovery['bearer']}"},
            )
            undecodable = plain.post(
                discovery["endpoint"],
                headers={
                    "Authorization": f"Bearer {discovery['bearer']}",
                    "x-agrag-session": b"\xff\xfe",
                },
            )

        assert missing.status_code == 401
        assert wrong.status_code == 401
        assert right.status_code == 200
        assert right.json()["generation"] == discovery["generation"]
        assert undecodable.status_code == 400

    async def test_wrong_bearer_on_a_live_owner_names_the_discovery_file(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """A proxy the live owner refuses fails, and the owner keeps running."""
        environment, runtime = owned_graph
        async with Client(
            _proxy_parameters(environment, runtime), raise_exceptions=True
        ) as client:
            await client.list_tools()
        live = _read_discovery(runtime)
        discovery_file = next(_discovery_files(runtime))
        discovery_file.write_text(
            json.dumps({**live, "bearer": "stale-bearer"}), encoding="utf-8"
        )

        parameters = _proxy_parameters(environment, runtime)
        with anyio.fail_after(_DEADLINE_SECONDS):
            completed = await anyio.run_process(
                [sys.executable, str(_ENTRY), "proxy"],
                env=parameters.env,
                cwd=parameters.cwd,
                check=False,
                stdin=subprocess.DEVNULL,
            )
        with httpx.Client(trust_env=False) as plain:
            health = plain.get(
                live["endpoint"].removesuffix("/mcp") + "/healthz",
                headers={"Authorization": f"Bearer {live['bearer']}"},
            )

        assert completed.returncode != 0
        assert str(discovery_file).encode() in completed.stderr
        assert _pid_is_alive(live["pid"])
        assert health.status_code == 200
        assert _owner_log(runtime).count("graph owner started") == 1

    async def test_call_in_flight_when_owner_dies_reports_unknown_result(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """A call that meets a dead owner says so, and the next call recovers."""
        environment, runtime = owned_graph
        async with Client(
            _proxy_parameters(environment, runtime), raise_exceptions=True
        ) as client:
            await run_job(client, "agrag_apply_schema_additions", {"schema": "default"})
            os.kill(_read_discovery(runtime)["pid"], signal.SIGKILL)
            failed = await client.call_tool("agrag_list_documents", {})
            recovered = await client.call_tool("agrag_list_documents", {})

        assert failed.is_error
        assert "result unknown" in text_of(failed)
        assert recovered.is_error is False


class TestOwnerLifetime:
    """The owner exits after its idle period, and stays while a session is open."""

    async def test_owner_exits_after_the_idle_period_with_no_session(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """An owner stops and removes its discovery file once nothing is connected."""
        environment, runtime = owned_graph
        parameters = _proxy_parameters(environment, runtime, MCP_OWNER_IDLE_SECONDS="1")
        async with Client(parameters, raise_exceptions=True) as client:
            await client.list_tools()
            pid = _read_discovery(runtime)["pid"]

        deadline = time.monotonic() + _DEADLINE_SECONDS
        while _pid_is_alive(pid) and time.monotonic() < deadline:
            time.sleep(0.2)

        assert not _pid_is_alive(pid)
        assert list(_discovery_files(runtime)) == []

    async def test_owner_stays_while_a_session_is_open(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """An owner outlives its idle period while a proxy session is open."""
        environment, runtime = owned_graph
        parameters = _proxy_parameters(environment, runtime, MCP_OWNER_IDLE_SECONDS="1")
        async with Client(parameters, raise_exceptions=True) as client:
            await client.list_tools()
            pid = _read_discovery(runtime)["pid"]
            started = time.monotonic()
            while time.monotonic() - started < 3.0:
                await client.list_tools()
                await anyio.sleep(0.2)
            still_listed = await client.list_tools()

        assert _pid_is_alive(pid)
        assert still_listed.tools


class TestOwnerHandover:
    """A proxy can attach across idle exit or replace an older owner."""

    @pytest.mark.parametrize("boundary", ["idle", "closing"])
    async def test_first_call_succeeds_at_the_idle_boundary(
        self,
        owned_graph: tuple[dict[str, str], Path],
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        boundary: str,
    ) -> None:
        """Attach before the idle recheck or after discovery has been removed."""
        environment, runtime = owned_graph
        first = _proxy_parameters(
            environment,
            runtime,
            MCP_OWNER_IDLE_SECONDS="0.5",
            AGRAG_TEST_IDLE_DIR=str(tmp_path),
            AGRAG_TEST_IDLE_AT=boundary,
        )
        async with Client(first) as client:
            assert (await client.list_tools()).tools
            previous = _read_discovery(runtime)
        with anyio.fail_after(4):
            while not (tmp_path / "idle-boundary").exists():
                await anyio.sleep(0.02)

        monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime))
        layout = owner_layout(Path(environment["RELATE_GRAPH_DIR"]))
        second = _proxy_parameters(environment, runtime)

        async def attach() -> None:
            async with Client(second) as client:
                result = await client.call_tool("agrag_list_documents", {})
                assert result.is_error is False, text_of(result)
                if boundary == "idle":
                    (tmp_path / "finish-idle").touch()
                    await anyio.sleep(0.15)
                    assert (
                        await client.call_tool("agrag_list_documents", {})
                    ).is_error is False
                    assert (
                        _read_discovery(runtime)["generation"] == previous["generation"]
                    )
                else:
                    assert (
                        _read_discovery(runtime)["generation"] != previous["generation"]
                    )

        async with anyio.create_task_group() as group:
            group.start_soon(attach)
            if boundary == "closing":
                with anyio.fail_after(4):
                    while True:
                        with file_lock(
                            layout.startup_lock, blocking=False
                        ) as available:
                            if not available:
                                break
                        await anyio.sleep(0.02)
                (tmp_path / "finish-idle").touch()

    async def test_upgrade_finishes_running_job_and_restarts_waiting_job(
        self, owned_graph: tuple[dict[str, str], Path], tmp_path: Path
    ) -> None:
        """An upgrade finishes the running job and hands off the waiting one."""
        environment, runtime = owned_graph
        old_proxy = _proxy_parameters(
            environment,
            runtime,
            AGRAG_TEST_PROXY_PROTOCOL="3",
            AGRAG_TEST_MODEL_DIR=str(tmp_path),
            AGRAG_TEST_PAUSE_WRITE=str(tmp_path),
        )
        new_proxy = _proxy_parameters(
            environment,
            runtime,
            AGRAG_TEST_MODEL_DIR=str(tmp_path),
        )
        async with Client(old_proxy) as client:
            previous = _read_discovery(runtime)
            schema = await client.call_tool(
                "agrag_apply_schema_additions", {"schema": "default"}
            )
            assert schema.structured_content["state"] == "waiting"
            queued = await client.call_tool(
                "agrag_add_document",
                {"document_key": _DOCUMENT_KEY, "text": _DOCUMENT_TEXT},
            )
            assert queued.structured_content["state"] == "waiting"
            (tmp_path / "release").touch()
            with anyio.fail_after(4):
                while not (tmp_path / "writing").exists():
                    await anyio.sleep(0.02)
            schema_id = schema.structured_content["job_id"]
            add_id = queued.structured_content["job_id"]
            running = await client.call_tool("agrag_get_job", {"job_id": schema_id})
            assert running.structured_content["state"] == "running"

            async def replace() -> None:
                async with Client(new_proxy) as upgraded_client:
                    current = _read_discovery(runtime)
                    assert current["generation"] != previous["generation"]
                    assert current["protocol_version"] > previous["protocol_version"]
                    tools = await upgraded_client.list_tools()
                    assert "agrag_open" in {tool.name for tool in tools.tools}
                    finished_schema = await finish_job(upgraded_client, schema_id)
                    assert finished_schema["state"] == "done"
                    finished_add = await finish_job(upgraded_client, add_id)
                    assert finished_add["state"] == "done"

            with anyio.fail_after(15):
                async with anyio.create_task_group() as group:
                    group.start_soon(replace)
                    while True:
                        mutation = await client.call_tool(
                            "agrag_cancel_job", {"job_id": "unknown"}
                        )
                        if mutation.is_error:
                            break
                        await anyio.sleep(0.02)
                    assert "the graph owner is restarting; retry" in text_of(mutation)
                    (tmp_path / "finish-write").touch()
        with anyio.fail_after(3):
            while _pid_is_alive(previous["pid"]):
                await anyio.sleep(0.02)

    async def test_older_proxy_refuses_to_replace_newer_owner(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """An older install reports how to reconnect and leaves the owner running."""
        environment, runtime = owned_graph
        newer = _proxy_parameters(environment, runtime, AGRAG_TEST_PROXY_PROTOCOL="2")
        older = _proxy_parameters(environment, runtime, AGRAG_TEST_PROXY_PROTOCOL="1")
        async with Client(newer) as client:
            previous = _read_discovery(runtime)
            with anyio.fail_after(8):
                completed = await anyio.run_process(
                    [older.command, *older.args],
                    env=older.env,
                    check=False,
                    stdin=subprocess.DEVNULL,
                )
            assert completed.returncode != 0
            assert b"upgrade" in completed.stderr
            assert (await client.list_tools()).tools
            assert _read_discovery(runtime)["generation"] == previous["generation"]


class TestOwnerElicitation:
    """The owner asks the outer client to confirm destructive calls."""

    async def test_two_proxies_relay_their_own_approvals(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """Overlapping request IDs cannot apply one proxy's answer to the other."""
        environment, runtime = owned_graph
        params = _proxy_parameters(environment, runtime)
        decline_key = "notes/decline.txt"
        async with Client(params) as setup:
            await self._seed_documents(setup, _DOCUMENT_KEY, decline_key)

        received: dict[str, str] = {}
        both_prompted = anyio.Event()

        async def accept(
            _context: ClientRequestContext, prompt: ElicitRequestParams
        ) -> ElicitResult:
            assert isinstance(prompt, ElicitRequestFormParams)
            received["accept"] = prompt.message
            if len(received) == 2:
                both_prompted.set()
            await both_prompted.wait()
            return ElicitResult(action="accept", content={"confirm": True})

        async def decline(
            _context: ClientRequestContext, prompt: ElicitRequestParams
        ) -> ElicitResult:
            assert isinstance(prompt, ElicitRequestFormParams)
            received["decline"] = prompt.message
            if len(received) == 2:
                both_prompted.set()
            await both_prompted.wait()
            return ElicitResult(action="decline")

        async def apply(key: str, choice: Literal["accept", "decline"]) -> None:
            async with Client(
                params,
                mode="legacy",
                elicitation_callback=accept if choice == "accept" else decline,
            ) as client:
                result = await client.call_tool(
                    "agrag_delete_document", {"document_key": key}
                )
                assert result.is_error is False, text_of(result)
                if choice == "accept":
                    assert (
                        await finish_job(client, result.structured_content["job_id"])
                    )["state"] == "done"
                else:
                    assert result.structured_content["declined"] is True

        with anyio.fail_after(15):
            async with anyio.create_task_group() as group:
                group.start_soon(apply, _DOCUMENT_KEY, "accept")
                group.start_soon(apply, decline_key, "decline")

        assert _DOCUMENT_KEY in received["accept"]
        assert decline_key in received["decline"]
        async with Client(params) as client:
            assert await self._visible_documents(
                client, _DOCUMENT_KEY, decline_key
            ) == {decline_key}
            preview = await client.call_tool(
                "agrag_delete_document", {"document_key": decline_key}
            )
            token = preview.structured_content["confirmation_token"]
            assert await self._visible_documents(client, decline_key) == {decline_key}
            deleted = await client.call_tool(
                "agrag_delete_document",
                {"document_key": decline_key, "confirmation_token": token},
            )
            assert (await finish_job(client, deleted.structured_content["job_id"]))[
                "state"
            ] == "done"
            assert await self._visible_documents(client, decline_key) == set()

    async def test_cancelling_an_outer_call_cancels_its_form(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """Cancellation ends the form and leaves the same proxy usable."""
        environment, runtime = owned_graph
        prompted = anyio.Event()
        cancelled = anyio.Event()

        async def hold(
            _context: ClientRequestContext, prompt: ElicitRequestParams
        ) -> ElicitResult:
            assert isinstance(prompt, ElicitRequestFormParams)
            prompted.set()
            try:
                await anyio.sleep_forever()
            finally:
                cancelled.set()
            return ElicitResult(action="cancel")

        async with Client(
            _proxy_parameters(environment, runtime),
            mode="legacy",
            elicitation_callback=hold,
        ) as client:
            await self._seed_documents(client, _DOCUMENT_KEY)
            request = anyio.CancelScope()

            async def remove() -> None:
                with request:
                    await client.call_tool(
                        "agrag_delete_document", {"document_key": _DOCUMENT_KEY}
                    )

            with anyio.fail_after(5):
                async with anyio.create_task_group() as group:
                    group.start_soon(remove)
                    await prompted.wait()
                    assert (await client.list_tools()).tools
                    request.cancel()
                    await cancelled.wait()
                assert await self._visible_documents(client, _DOCUMENT_KEY) == {
                    _DOCUMENT_KEY
                }

    async def test_modern_client_answers_the_forwarded_form(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """A client using input responses can approve the same destructive tool."""
        environment, runtime = owned_graph
        prompts: list[str] = []

        async def accept(
            _context: ClientRequestContext, prompt: ElicitRequestParams
        ) -> ElicitResult:
            assert isinstance(prompt, ElicitRequestFormParams)
            prompts.append(prompt.message)
            return ElicitResult(action="accept", content={"confirm": True})

        async with Client(
            _proxy_parameters(environment, runtime), elicitation_callback=accept
        ) as client:
            await self._seed_documents(client, _DOCUMENT_KEY)
            applied = await client.call_tool(
                "agrag_delete_document", {"document_key": _DOCUMENT_KEY}
            )
            assert applied.is_error is False, text_of(applied)
            assert (await finish_job(client, applied.structured_content["job_id"]))[
                "state"
            ] == "done"
            assert await self._visible_documents(client, _DOCUMENT_KEY) == set()
        assert len(prompts) == 1
        assert _DOCUMENT_KEY in prompts[0]

    async def _seed_documents(self, client: Client, *keys: str) -> None:
        """Add documents with deterministic contents through the owner."""
        schema = await run_job(
            client, "agrag_apply_schema_additions", {"schema": "default"}
        )
        assert schema["state"] == "done"
        for key in keys:
            added = await run_job(
                client,
                "agrag_add_document",
                {"document_key": key, "text": _DOCUMENT_TEXT},
            )
            assert added["state"] == "done"

    async def _visible_documents(self, client: Client, *keys: str) -> set[str]:
        """Return the given keys whose passage the server still opens."""
        visible: set[str] = set()
        for key in keys:
            evidence_id = span_evidence_id(key, _DOCUMENT_TEXT, 0, len(_DOCUMENT_TEXT))
            opened = await client.call_tool("agrag_open", {"ids": [evidence_id]})
            assert opened.is_error is False, text_of(opened)
            if _DOCUMENT_TEXT in text_of(opened):
                visible.add(key)
                continue
            assert "Not opened" in text_of(opened)
        return visible


_ROUNDS = "rounds://lamps"
_ROUND = re.compile(r"Lamp (\d+) stands in Hut (\d+)\.")
_ROUNDS_TEXT = "\n\n".join(
    f"Lamp {number:02} stands in Hut {number:02}." for number in range(1, 26)
)
_ROUNDS_SCHEMA = GraphSchema(
    name="rounds",
    version="1",
    entities=[EntityType(label="Thing", description="A lamp or a hut.")],
    relations=[
        RelationType(
            label="STANDS_IN",
            description="The first thing stands in the second.",
            patterns=[("Thing", "Thing")],
        )
    ],
)


class _RoundsExtractor(Extractor):
    """Finds one lamp, one hut, the relation between them and a claim per line."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return the lamps, huts, relations and claims written in the chunk."""
        entities: list[ExtractedEntity] = []
        relations: list[ExtractedRelation] = []
        claims: list[ExtractedClaim] = []
        for match in _ROUND.finditer(chunk.text):
            lamp, hut = f"Lamp {match[1]}", f"Hut {match[2]}"
            base = len(entities)
            for name in (lamp, hut):
                start = chunk.text.index(name, match.start())
                entities.append(
                    ExtractedEntity(
                        chunk_id=chunk.id,
                        label="Thing",
                        text=name,
                        char_start=start,
                        char_end=start + len(name),
                    )
                )
            relations.append(
                ExtractedRelation(
                    chunk_id=chunk.id,
                    label="STANDS_IN",
                    source_index=base,
                    target_index=base + 1,
                    quote=match[0],
                )
            )
            claims.append(
                ExtractedClaim(
                    chunk_id=chunk.id,
                    text=f"{lamp} has a hut.",
                    about_indexes=[base],
                    holder_index=None,
                    polarity="affirmed",
                    modality="asserted",
                    spans=[(match.start(), match.end())],
                )
            )
        return ExtractionResult(
            entities=entities,
            relations=relations,
            claims=claims,
            extractor_name="rounds",
        )


async def _ask(client: Client, tool: str, **arguments: Any) -> str:
    """Return the text of a call that succeeds."""
    reply = await client.call_tool(tool, arguments)
    assert reply.is_error is False, text_of(reply)
    return text_of(reply)


async def _wait_for_the_model(client: Client) -> None:
    """Wait until a search runs whole. The owner prepares its model in parallel."""
    with anyio.fail_after(_DEADLINE_SECONDS):
        while True:
            reply = await client.call_tool("agrag_search", {"query": "lamp"})
            if "Every search ran" in text_of(reply):
                return
            await anyio.sleep(0.05)


async def _every_page(client: Client, tool: str, first: str) -> list[str]:
    """Return a reply with every reply that continues it."""
    pages = [first]
    while found := re.findall(r'"cursor": "([^"]+)"', pages[-1]):
        pages.append(await _ask(client, tool, cursor=found[0]))
    return pages


def _rows(*pages: str) -> list[str]:
    """Return the ids that begin a row or an opened item, in order."""
    return re.findall(r"^[ERCSPD]\d+[a-z]+(?=  )", "\n".join(pages), re.MULTILINE)


class TestRetrievalProfile:
    """One owner serves both profiles, and each session has its own ids."""

    async def test_sessions_keep_their_profile_scope_and_ids(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """Ids work in the session that got them, and in no other or later one."""
        environment, runtime = owned_graph
        writer = await mill.open_mill(build_test_store())
        await writer.close()

        def session(**extra: str) -> StdioServerParameters:
            return _proxy_parameters(environment, runtime, **extra)

        staff = session(MCP_PROFILE="retrieval", MCP_SCOPE_DOCUMENT_KEYS=mill.NOTES)
        minutes = session(MCP_PROFILE="retrieval", MCP_SCOPE_DOCUMENT_KEYS=mill.LEDGER)
        query = {"query": "Ada Brook"}
        async with (
            Client(session()) as full,
            Client(staff) as first,
            Client(minutes) as second,
        ):
            menu = {tool.name for tool in (await full.list_tools()).tools}
            small = {tool.name for tool in (await first.list_tools()).tools}
            refused = await first.call_tool("agrag_list_documents", {})
            found = text_of(await first.call_tool("agrag_search", query))
            other = text_of(await second.call_tool("agrag_search", query))
            ids = re.findall(r"^[ERCP]\d+[a-z]+", found, re.MULTILINE)
            own = text_of(await first.call_tool("agrag_open", {"ids": ids}))
            await run_job(
                full,
                "agrag_add_document",
                {
                    "document_key": mill.NOTES,
                    "text": f"{mill.CRACKED} Ren Hale is away.",
                },
            )
            replaced = text_of(await first.call_tool("agrag_open", {"ids": ids}))
            foreign = text_of(await second.call_tool("agrag_open", {"ids": ids}))
            os.kill(_read_discovery(runtime)["pid"], signal.SIGKILL)
        async with Client(staff) as later:
            await later.call_tool("agrag_search", query)
            restarted = text_of(await later.call_tool("agrag_open", {"ids": ids}))

        assert len(small) == 5
        assert small <= menu
        assert "agrag_add_document" in menu
        assert refused.is_error
        assert "Ada Brook" in found
        assert "Ada Brook" not in other
        assert "Not opened" not in own
        assert "This changed since your last call" in replaced
        assert replaced.count("not of the current view") == len(ids)
        for reply in (foreign, restarted):
            assert reply.count("not of the current view") == len(ids)

    @pytest.fixture
    async def rounds(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> StdioServerParameters:
        """Write 25 lamps, each with a relation and a claim, and start a proxy."""
        store = build_test_store()
        writer = await Graph.open(
            schema=_ROUNDS_SCHEMA,
            graph_store=store,
            embedder=BagOfWordsEmbedder(),
            extractor=_RoundsExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(size=400),
        )
        await await_indexes(store)
        await writer.add(documents=[make_document(_ROUNDS, _ROUNDS_TEXT)])
        await writer.close()
        return _proxy_parameters(
            *owned_graph, MCP_PROFILE="retrieval", MCP_MAX_REPLY_BYTES="6000"
        )

    async def test_a_search_gives_the_graph_and_goes_on_in_pages_of_its_size(
        self, rounds: StdioServerParameters
    ) -> None:
        """A short list that goes on gives the rows of the long one, in its order."""
        query = {"query": "Lamp stands in Hut"}
        async with Client(rounds) as client:
            await _wait_for_the_model(client)
            default = await _ask(client, "agrag_search", **query)
            explicit = await _ask(client, "agrag_search", **query, target="graph")
            refused = [
                await client.call_tool("agrag_search", {**query, "target": target})
                for target in ("all", "text")
            ]
            groups = default.split("\n\n")[1:]
            short = [await _every_page(client, "agrag_search", g) for g in groups]
            long = [
                await _every_page(
                    client,
                    "agrag_search",
                    await _ask(client, "agrag_search", **query, target=target),
                )
                for target in ("entities", "relationships", "claims")
            ]

        assert default == explicit
        names = [group.split(".")[0] for group in groups]
        assert names == ["Entities", "Relationships", "Claims"]
        for reply in refused:
            assert reply.is_error
            assert "Lamp 01" not in text_of(reply)
        for pages, single in zip(short, long, strict=True):
            assert [len(_rows(page)) for page in pages[:2]] == [10, 10]
            assert len(_rows(single[0])) > 10
            assert _rows(*pages) == _rows(*single)
            assert len(set(_rows(*pages))) == len(_rows(*pages)) >= 25
