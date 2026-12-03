"""Observe per-case store isolation from parallel and successive cases.

Run with two xdist workers and the loadgroup scheduler. The alpha and beta
cases write the same singleton label and vector records with different payloads,
signal after their writes, wait for each other, and then read only their own
data. The gamma and delta cases write the same label without waiting, so a case
that follows another case on one worker also sees fresh data. A server subprocess
started from a case reads the same store as its parent, and each case cleans up
its own store without removing another case's data.
"""

import asyncio
import os
import subprocess
import sys
import time
from pathlib import Path
from uuid import UUID

import pytest

from agrag.common.data_models.vector_record import Distance, VectorKind, VectorRecord
from agrag.graphdb.base import GraphStore
from agrag.vectordb.base import VectorStore
from tests.integration._backend import build_test_store, selected_backend
from tests.integration._isolation import TestIsolation, current_isolation
from tests.integration._vector_backend import (
    build_vector_store,
    selected_vector_stores,
)


_REPO_ROOT = Path(__file__).resolve().parents[2]
_SINGLETON_ID = "isolation-probe-singleton"
_VECTOR_PREFIX = "isolation_probe"
_PARALLEL_CASES = (
    pytest.param("alpha", marks=pytest.mark.xdist_group("isolation-a")),
    pytest.param("beta", marks=pytest.mark.xdist_group("isolation-b")),
)
_SEQUENTIAL_CASES = (
    pytest.param("gamma", marks=pytest.mark.xdist_group("isolation-a")),
    pytest.param("delta", marks=pytest.mark.xdist_group("isolation-b")),
)
_BARRIER_TIMEOUT = 60.0

_SUBPROCESS_SCRIPT = """
import asyncio
from agrag.graphdb import build_graph_store
from tests.integration._backend import selected_backend

async def main():
    store = build_graph_store(selected_backend())
    try:
        await store.connect()
        rows = await store.execute_read(
            "MATCH (s:IsolationProbe) RETURN s.payload AS payload"
        )
        print(rows[0]["payload"] if rows else "none")
    finally:
        await store.close()

asyncio.run(main())
"""


@pytest.fixture
def coordination_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Return a coordination directory shared only by workers of this run."""
    if os.environ.get("PYTEST_XDIST_WORKER_COUNT") != "2":
        pytest.skip("requires two grouped xdist workers")
    directory = tmp_path_factory.getbasetemp().parent / "store-isolation"
    directory.mkdir(exist_ok=True)
    return directory


def _case_id(case: str) -> UUID:
    """Return a stable UUID for one case's vector record."""
    return UUID(int=int.from_bytes(f"isolation-{case}".encode(), "big"))


def _selected_vector_store() -> str:
    """Return the vector backend selected for this run."""
    names = selected_vector_stores()
    return "fake" if "fake" in names else names[0]


def _subprocess_environment() -> dict[str, str]:
    """Return an environment that routes a client to this case's store."""
    isolation = current_isolation()
    if isolation is None:
        raise RuntimeError("the isolation probe has no active isolation context")
    return {
        **{
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("NEO4J_", "FALKORDB_", "MCP_GRAPH_STORE"))
        },
        **isolation.subprocess_environment(),
        "PYTHONPATH": str(_REPO_ROOT),
        "LLM_BASE_URL": "",
        "LLM_API_KEY": "",
        "LLM_MODEL_NAME": "",
    }


async def _write_case_data(
    case: str, store: GraphStore, vector_store: VectorStore
) -> None:
    """Write this case's singleton node and vector record."""
    await store.execute_write(
        "MERGE (s:IsolationProbe {probe_id: $probe_id}) SET s.payload = $payload",
        {"probe_id": _SINGLETON_ID, "payload": case},
    )
    await vector_store.ensure_collection(
        VectorKind.ENTITY, dimensions=2, distance=Distance.COSINE
    )
    await vector_store.upsert(
        VectorKind.ENTITY,
        [
            VectorRecord(
                id=_case_id(case),
                vector=[1.0, 0.0],
                labels=[case],
                text=case,
            )
        ],
    )


async def _assert_case_data(
    case: str, store: GraphStore, vector_store: VectorStore
) -> None:
    """Read only this case's singleton node and vector record."""
    rows = await store.execute_read(
        "MATCH (s:IsolationProbe) RETURN s.payload AS payload"
    )
    assert [row["payload"] for row in rows] == [case]
    hits = await vector_store.search(VectorKind.ENTITY, [1.0, 0.0], limit=10)
    assert [hit.payload["labels"][0] for hit in hits] == [case]


async def _wait_for(marker: Path, case: str, phase: str) -> None:
    """Wait for another case to reach a phase, with a diagnostic on timeout."""
    deadline = time.monotonic() + _BARRIER_TIMEOUT
    while not marker.exists():
        if time.monotonic() >= deadline:
            pytest.fail(
                f"case {case} never reached {phase}; "
                f"probe requires -n 2 --dist loadgroup"
            )
        await asyncio.sleep(0.1)


class TestParallelStoreIsolation:
    """Two simultaneous cases see only their own singleton and collections."""

    @pytest.mark.parametrize("case", _PARALLEL_CASES)
    async def test_cases_keep_their_own_store_and_subprocess_route(
        self, case: str, coordination_dir: Path
    ) -> None:
        """Read only this case's data after both cases have written theirs."""
        directory = coordination_dir
        other = "beta" if case == "alpha" else "alpha"
        written = directory / f"{case}.written"
        written.unlink(missing_ok=True)

        store = build_test_store()
        await store.connect()
        vector_store = build_vector_store(
            _selected_vector_store(), collection_prefix=_VECTOR_PREFIX
        )
        await vector_store.initialize()
        try:
            await _write_case_data(case, store, vector_store)
            if selected_backend() == "neo4j":
                await store.execute_write(
                    "CREATE CONSTRAINT isolation_probe_constraint IF NOT EXISTS "
                    "FOR (n:IsolationConstraint) REQUIRE n.id IS UNIQUE"
                )
                await store.execute_write(
                    "CREATE INDEX isolation_probe_index IF NOT EXISTS "
                    "FOR (n:IsolationIndex) ON (n.value)"
                )
            environment = _subprocess_environment()
            endpoint_key = {
                "falkordb": "FALKORDB_URL",
                "neo4j": "NEO4J_URI",
                "relate": "RELATE_GRAPH_DIR",
            }[environment["MCP_GRAPH_STORE"]]
            endpoint = environment[endpoint_key]
            pending = written.with_suffix(".pending")
            pending.write_text(endpoint)
            pending.replace(written)

            peer = directory / f"{other}.written"
            await _wait_for(peer, other, "its writes")
            assert peer.read_text() != endpoint
            await _assert_case_data(case, store, vector_store)

            if selected_backend() == "relate":
                await store.close()
            completed = subprocess.run(
                [sys.executable, "-c", _SUBPROCESS_SCRIPT],
                env=environment,
                cwd=coordination_dir,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
            assert completed.returncode == 0, completed.stderr
            assert completed.stdout.strip() == case
        finally:
            await vector_store.close()
            await store.close()
            # Signal files stay in the run-unique directory. Deleting one here
            # could remove the marker the other case is still waiting for.


class TestSequentialStoreIsolation:
    """A case following the barrier cases on its worker sees a fresh store."""

    @pytest.mark.parametrize("case", _SEQUENTIAL_CASES)
    async def test_case_sees_only_its_own_data(
        self, case: str, coordination_dir: Path
    ) -> None:
        """Read a clean store after writing this case's data."""
        store = build_test_store()
        await store.connect()
        vector_store = build_vector_store(
            _selected_vector_store(), collection_prefix=_VECTOR_PREFIX
        )
        await vector_store.initialize()
        try:
            if selected_backend() == "neo4j":
                constraints = await store.execute_read(
                    "SHOW CONSTRAINTS YIELD name WHERE name = "
                    "'isolation_probe_constraint' RETURN name"
                )
                indexes = await store.execute_read(
                    "SHOW INDEXES YIELD name WHERE name = "
                    "'isolation_probe_index' RETURN name"
                )
                assert constraints == []
                assert indexes == []
                lookup_indexes = await store.execute_read(
                    "SHOW INDEXES YIELD type WHERE type = 'LOOKUP' RETURN type"
                )
                assert len(lookup_indexes) == 2
                if os.environ.get("AGRAG_TEST_REUSE_NEO4J") == "1":
                    peer = "alpha" if case == "gamma" else "beta"
                    assert (
                        _subprocess_environment()["NEO4J_URI"]
                        == (coordination_dir / f"{peer}.written").read_text()
                    )
            prior = await store.execute_read(
                "MATCH (s:IsolationProbe) RETURN s.payload"
            )
            assert prior == []
            await _write_case_data(case, store, vector_store)
            await _assert_case_data(case, store, vector_store)
        finally:
            await vector_store.close()
            await store.close()


class TestBackendSelection:
    """Invalid backend names must not route tests to a live database."""

    def test_unknown_backend_is_rejected(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Reject misspelled backend names before provisioning a store."""
        monkeypatch.setenv("AGRAG_TEST_BACKENDS", "ne04j")
        with pytest.raises(ValueError, match="ne04j"):
            selected_backend()

    def test_unknown_isolation_backend_is_rejected(self) -> None:
        """Reject invalid subprocess routes before starting a container."""
        isolation = TestIsolation(run_id="invalid", backend="ne04j")
        with pytest.raises(ValueError, match="ne04j"):
            isolation.subprocess_environment()
