"""Observe per-case store isolation from two parallel xdist workers.

Run this module with two workers (``pytest -n 2``) and
``AGRAG_TEST_ISOLATION_RUN`` set to a token shared by the workers. Both cases
write the same singleton label and the same external collection names with
different payloads, wait for each other, and then read only their own data. A
subprocess started from a case reads the same store as its parent. The case
cleans up its own store without removing the other case's data.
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
from tests.integration._backend import build_test_store
from tests.integration._isolation import current_isolation
from tests.integration._vector_backend import (
    build_vector_store,
    selected_vector_stores,
)


_REPO_ROOT = Path(__file__).resolve().parents[2]
_SINGLETON_ID = "isolation-probe-singleton"
_VECTOR_PREFIX = "isolation_probe"
_CASES = ("alpha", "beta")
_BARRIER_TIMEOUT = 60.0

_SUBPROCESS_SCRIPT = """
import asyncio
from tests.integration._backend import build_test_store

async def main():
    store = build_test_store()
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
    """Return the shared barrier directory when this run has a token."""
    token = os.environ.get("AGRAG_TEST_ISOLATION_RUN", "")
    if not token or not os.environ.get("PYTEST_XDIST_WORKER"):
        return None
    return Path(tempfile.gettempdir()) / f"agrag-isolation-{token}"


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
    assert isolation is not None
    return {
        **os.environ,
        **isolation.subprocess_environment(),
        "PYTHONPATH": str(_REPO_ROOT),
        "LLM_BASE_URL": "",
        "LLM_API_KEY": "",
        "LLM_MODEL_ID": "",
    }


class TestParallelStoreIsolation:
    """Two simultaneous cases see only their own singleton and collections."""

    @pytest.mark.parametrize("case", _CASES)
    async def test_cases_keep_their_own_store_and_subprocess_route(
        self, case: str
    ) -> None:
        """Read only this case's data after both cases have written theirs."""
        directory = _coordination_dir()
        if directory is None:
            pytest.skip("requires -n 2 and AGRAG_TEST_ISOLATION_RUN")
        directory.mkdir(parents=True, exist_ok=True)
        other = "beta" if case == "alpha" else "alpha"
        marker = directory / case
        marker.write_text(case)

        store = build_test_store()
        await store.connect()
        vector_store = build_vector_store(
            _selected_vector_store(), collection_prefix=_VECTOR_PREFIX
        )
        await vector_store.initialize()
        try:
            await store.execute_write(
                "MERGE (s:IsolationProbe {probe_id: $probe_id}) "
                "SET s.payload = $payload",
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

            deadline = time.monotonic() + _BARRIER_TIMEOUT
            while not (directory / other).exists():
                if time.monotonic() >= deadline:
                    pytest.fail(f"{other} never reached the barrier")
                await asyncio.sleep(0.1)

            rows = await store.execute_read(
                "MATCH (s:IsolationProbe) RETURN s.payload AS payload"
            )
            assert [row["payload"] for row in rows] == [case]

            hits = await vector_store.search(VectorKind.ENTITY, [1.0, 0.0], limit=10)
            assert [hit.payload["labels"][0] for hit in hits] == [case]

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

            await store.execute_write(
                "MATCH (s:IsolationProbe {probe_id: $probe_id}) DETACH DELETE s",
                {"probe_id": _SINGLETON_ID},
            )
        finally:
            await vector_store.close()
            await store.close()
            marker.unlink(missing_ok=True)
