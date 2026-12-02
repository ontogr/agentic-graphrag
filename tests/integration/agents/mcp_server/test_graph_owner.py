"""Integration tests for the shared graph owner and its stdio proxies.

Each client starts a real stdio proxy process. The proxies share one owner
process per graph, which serves over loopback HTTP with a bearer token. The
owner uses the bag-of-words embedder, so no model is downloaded and no
language model is called.
"""

import json
import os
import signal
import sys
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import anyio
import httpx
import pytest
from mcp import Client, StdioServerParameters

from tests.integration._backend import isolated_test_store, selected_backend
from tests.integration.agents.mcp_server._graph_client import run_job, text_of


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
    environment: dict[str, str], runtime: Path, **extra: str
) -> StdioServerParameters:
    """Return the command that starts one stdio proxy for the test graph."""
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
        cwd=os.getcwd(),
    )


@pytest.fixture
async def owned_graph(tmp_path: Path) -> AsyncIterator[tuple[dict[str, str], Path]]:
    """Yield the environment of one isolated graph and its runtime folder.

    Owners that a test leaves running are stopped at the end.
    """
    if selected_backend() != "relate":
        pytest.skip("requires the Relate backend")
    runtime = tmp_path / "runtime"
    runtime.mkdir()
    async with isolated_test_store() as (_store, environment):
        yield environment, runtime
    for path in runtime.glob("agrag-*/*/discovery.json"):
        pid = json.loads(path.read_text(encoding="utf-8"))["pid"]
        if _pid_is_alive(pid):
            os.kill(pid, signal.SIGKILL)


class TestSharedOwner:
    """A stdio proxy answers through the owner that holds the graph."""

    async def test_one_proxy_adds_lists_and_searches_through_the_owner(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """Add a document, list it and find it through one proxy session."""
        environment, runtime = owned_graph
        async with Client(
            _proxy_parameters(environment, runtime), raise_exceptions=True
        ) as client:
            listing = await client.list_tools()
            schema = await run_job(
                client, "apply_schema_additions", {"schema": "default"}
            )
            assert schema["state"] == "done"
            added = await run_job(
                client,
                "add_document",
                {"document_key": _DOCUMENT_KEY, "text": _DOCUMENT_TEXT},
            )
            assert added["state"] == "done"
            listed = await client.call_tool("list_documents", {})
            found = await client.call_tool(
                "search_evidence", {"query": "lighthouse", "mode": "lexical"}
            )

        assert "search_evidence" in {tool.name for tool in listing.tools}
        assert [row["document_key"] for row in listed.structured_content["result"]] == [
            _DOCUMENT_KEY
        ]
        assert found.structured_content["hits"]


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
            await run_job(client, "apply_schema_additions", {"schema": "default"})
            await run_job(
                client,
                "add_document",
                {"document_key": _DOCUMENT_KEY, "text": _DOCUMENT_TEXT},
            )
        async with Client(parameters, raise_exceptions=True) as client:
            found = await client.call_tool(
                "search_evidence", {"query": "lighthouse", "mode": "lexical"}
            )

        assert found.structured_content["hits"]
        assert _owner_log(runtime).count("graph owner started") == 1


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

        assert missing.status_code == 401
        assert wrong.status_code == 401
        assert right.status_code == 200
        assert right.json()["generation"] == discovery["generation"]

    async def test_stale_discovery_is_replaced_by_a_new_owner(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """A proxy starts a new owner when the recorded owner is gone."""
        environment, runtime = owned_graph
        parameters = _proxy_parameters(environment, runtime)
        async with Client(parameters, raise_exceptions=True) as client:
            await client.list_tools()
        stale = _read_discovery(runtime)
        os.kill(stale["pid"], signal.SIGKILL)

        async with Client(parameters, raise_exceptions=True) as client:
            listing = await client.list_tools()
        fresh = _read_discovery(runtime)

        assert listing.tools
        assert fresh["generation"] != stale["generation"]

    async def test_call_in_flight_when_owner_dies_reports_unknown_result(
        self, owned_graph: tuple[dict[str, str], Path]
    ) -> None:
        """A call that meets a dead owner says so, and the next call recovers."""
        environment, runtime = owned_graph
        async with Client(
            _proxy_parameters(environment, runtime), raise_exceptions=True
        ) as client:
            await run_job(client, "apply_schema_additions", {"schema": "default"})
            os.kill(_read_discovery(runtime)["pid"], signal.SIGKILL)
            failed = await client.call_tool("list_documents", {})
            recovered = await client.call_tool("list_documents", {})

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
        parameters = _proxy_parameters(
            environment, runtime, AGRAG_OWNER_IDLE_SECONDS="1"
        )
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
        parameters = _proxy_parameters(
            environment, runtime, AGRAG_OWNER_IDLE_SECONDS="1"
        )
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


class TestStdioRefusal:
    """A proxy refuses to start without a scope and writes nothing to stdout."""

    def test_empty_scope_exits_non_zero_before_starting_an_owner(
        self, tmp_path: Path
    ) -> None:
        """The proxy exits with the settings message for an empty scope."""
        import subprocess  # noqa: PLC0415

        completed = subprocess.run(
            [sys.executable, "-m", "agrag.mcp_server"],
            env={
                **os.environ,
                "PYTHONPATH": str(_REPO_ROOT),
                "MCP_SCOPE_DOCUMENT_KEYS": "",
                "XDG_RUNTIME_DIR": str(tmp_path),
            },
            cwd=str(tmp_path),
            capture_output=True,
            timeout=120,
            check=False,
        )

        assert completed.returncode != 0
        assert completed.stdout == b""
        assert b"at least one document key" in completed.stderr
        assert list(_discovery_files(tmp_path)) == []
