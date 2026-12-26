"""Cutover Job lease expiry stored as epoch milliseconds against real Neo4j.

The builders receive lease expiries as integer epoch milliseconds and compare
them with ``timestamp()``. Each case creates its own Cutover Job under a
unique document key and deletes that node afterwards. Set NEO4J_URI to an
isolated test database.
"""

import importlib.util
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from agrag.cypher.cutover_job_read import find_incomplete_jobs_query
from agrag.cypher.cutover_job_write import (
    acquire_lease_query,
    claim_pending_job_query,
    commit_job_query,
    job_state_query,
    renew_lease_query,
)
from agrag.graphdb.base import GraphStore
from tests.integration._backend import build_test_store


pytestmark = pytest.mark.neo4j_only


def _expiry_millis(offset_seconds: int) -> int:
    """Return the epoch milliseconds of now shifted by ``offset_seconds``."""
    moment = datetime.now(UTC) + timedelta(seconds=offset_seconds)
    return int(moment.timestamp() * 1000)


def _written(rows: list[dict], job_id: UUID) -> list[str]:
    """Return the ids a lease write reported, naming the expected job ``own``."""
    return ["own" if row["id"] == str(job_id) else row["id"] for row in rows]


async def _decide_leases(
    store: GraphStore, *, run: str, offset_seconds: int
) -> dict[str, object]:
    """Run each lease decision on its own job and report what each returned.

    Every job key starts with ``run`` so the caller can remove them all.
    """

    async def acquire(key: str, job_id: UUID, token: UUID, offset: int) -> list:
        return await store.execute_write(
            acquire_lease_query(),
            {
                "job_id": str(job_id),
                "document_key": key,
                "verb": "add",
                "lease_token": str(token),
                "lease_expires_at": _expiry_millis(offset),
                "affected_entity_ids": [],
                "created_at": datetime.now(UTC).isoformat(),
            },
        )

    async def seed(key: str) -> tuple[UUID, UUID, list]:
        job_id, token = uuid4(), uuid4()
        acquired = await acquire(key, job_id, token, offset_seconds)
        return job_id, token, acquired

    async def state(job_id: UUID) -> dict:
        rows = await store.execute_read(job_state_query(), {"job_id": str(job_id)})
        return rows[0]

    renew_job, renew_token, acquired = await seed(f"{run}-renew")
    first_acquire = acquired == [
        {
            "id": str(renew_job),
            "lease_token": str(renew_token),
            "state": "pending",
            "lease_expired": offset_seconds < 0,
        }
    ]
    renewed = await store.execute_write(
        renew_lease_query(),
        {
            "job_id": str(renew_job),
            "lease_token": str(renew_token),
            "lease_expires_at": _expiry_millis(600),
        },
    )

    commit_job, commit_token, _ = await seed(f"{run}-commit")
    committed = await store.execute_write(
        commit_job_query(),
        {
            "job_id": str(commit_job),
            "lease_token": str(commit_token),
            "component_seed_ids": [],
            "created_entity_ids": [],
        },
    )

    claim_job, claim_token, _ = await seed(f"{run}-claim")
    contender = await acquire(f"{run}-claim", uuid4(), uuid4(), 300)
    recovery_token = uuid4()
    claimed = await store.execute_write(
        claim_pending_job_query(),
        {
            "job_id": str(claim_job),
            "expected_lease_token": str(claim_token),
            "lease_pid": 123,
            "lease_host": "test-host",
            "lease_token": str(recovery_token),
            "lease_expires_at": _expiry_millis(300),
        },
    )

    find_job, _, _ = await seed(f"{run}-find")
    incomplete = await store.execute_read(find_incomplete_jobs_query(), {})
    find_rows = [row for row in incomplete if row["id"] == str(find_job)]

    holder = (await state(claim_job))["lease_token"]
    return {
        "first_acquire": first_acquire,
        "renew": _written(renewed, renew_job),
        "commit": _written(committed, commit_job),
        "commit_state": (await state(commit_job))["state"],
        "contender_sees_holder": contender[0]["lease_token"] == str(claim_token),
        "contender_lease_expired": contender[0]["lease_expired"],
        "claim": _written(claimed, claim_job),
        "holder_is_claimant": holder == str(recovery_token),
        "find_lease_expired": [row["lease_expired"] for row in find_rows],
    }


@pytest.mark.skipif(
    importlib.util.find_spec("neo4j") is None, reason="neo4j extra not installed"
)
class TestLeaseDecisions:
    """One lease expiry drives the decision of every lease builder."""

    @pytest.mark.parametrize(
        ("offset_seconds", "expected"),
        [
            (
                300,
                {
                    "first_acquire": True,
                    "renew": ["own"],
                    "commit": ["own"],
                    "commit_state": "committed",
                    "contender_sees_holder": True,
                    "contender_lease_expired": False,
                    "claim": [],
                    "holder_is_claimant": False,
                    "find_lease_expired": [False],
                },
            ),
            (
                -60,
                {
                    "first_acquire": True,
                    "renew": [],
                    "commit": [],
                    "commit_state": "pending",
                    "contender_sees_holder": True,
                    "contender_lease_expired": True,
                    "claim": ["own"],
                    "holder_is_claimant": True,
                    "find_lease_expired": [True],
                },
            ),
        ],
        ids=["live_lease", "expired_lease"],
    )
    async def test_builders_decide_by_lease_expiry(
        self, offset_seconds: int, expected: dict[str, object]
    ) -> None:
        """Renew, commit, claim, acquire and find agree on whether a lease expired."""
        store = build_test_store()
        await store.connect()
        run = f"lease-ms-{uuid4().hex}"
        try:
            decisions = await _decide_leases(
                store, run=run, offset_seconds=offset_seconds
            )
        finally:
            await store.execute_write(
                "MATCH (job:CutoverJob) WHERE job.document_key STARTS WITH $run "
                "DETACH DELETE job",
                {"run": run},
            )
            await store.close()

        assert decisions == expected
