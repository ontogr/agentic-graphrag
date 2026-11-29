"""Observe per-case store isolation from parallel and successive cases.

Run this module with two workers and ``AGRAG_TEST_ISOLATION_RUN`` set to a token
that both workers share, as the dedicated CI entry does. The alpha and beta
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
import tempfile
import time
from pathlib import Path
from uuid import UUID

import pytest

from agrag.common.data_models.vector_record import Distance, VectorKind, VectorRecord
from agrag.graphdb.base import GraphStore
from agrag.vectordb.base import VectorStore
from tests.integration._backend import build_test_store, selected_backend
from tests.integration._isolation import current_isolation
from tests.integration._vector_backend import (
    build_vector_store,
    selected_vector_stores,
)


_REPO_ROOT = Path(__file__).resolve().parents[2]
_SINGLETON_ID = "isolation-probe-singleton"
_VECTOR_PREFIX = "isolation_probe"
_PARALLEL_CASES = ("alpha", "beta")
_SEQUENTIAL_CASES = ("gamma", "delta")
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


def _coordination_dir() -> Path | None:
    """Return a run-unique barrier directory when the run token is set."""
    token = os.environ.get("AGRAG_TEST_ISOLATION_RUN", "")
    if not token:
        return None
    return Path(tempfile.gettempdir()) / f"agrag-isolation-{token}-{selected_backend()}"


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
        **os.environ,
        **isolation.subprocess_environment(),
        "PYTHONPATH": str(_REPO_ROOT),
        "LLM_BASE_URL": "",
        "LLM_API_KEY": "",
        "LLM_MODEL_ID": "",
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
                f"probe requires -n 2 --dist load with a shared run token"
            )
        await asyncio.sleep(0.1)


class TestParallelStoreIsolation:
    """Two simultaneous cases see only their own singleton and collections."""

    @pytest.mark.parametrize("case", _PARALLEL_CASES)
    async def test_cases_keep_their_own_store_and_subprocess_route(
        self, case: str
    ) -> None:
        """Read only this case's data after both cases have written theirs."""
        directory = _coordination_dir()
        if directory is None:
            pytest.skip("requires -n 2 and AGRAG_TEST_ISOLATION_RUN")
        directory.mkdir(parents=True, exist_ok=True)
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
            written.write_text(case)

            await _wait_for(directory / f"{other}.written", other, "its writes")
            await _assert_case_data(case, store, vector_store)

            completed = subprocess.run(
                [sys.executable, "-c", _SUBPROCESS_SCRIPT],
                env=_subprocess_environment(),
                cwd=str(_REPO_ROOT),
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
    async def test_case_sees_only_its_own_data(self, case: str) -> None:
        """Read a clean store after writing this case's data."""
        if _coordination_dir() is None:
            pytest.skip("requires -n 2 and AGRAG_TEST_ISOLATION_RUN")
        store = build_test_store()
        await store.connect()
        vector_store = build_vector_store(
            _selected_vector_store(), collection_prefix=_VECTOR_PREFIX
        )
        await vector_store.initialize()
        try:
            await _write_case_data(case, store, vector_store)
            await _assert_case_data(case, store, vector_store)
        finally:
            await vector_store.close()
            await store.close()
