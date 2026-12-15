"""Cutover Job lease contention against a real Neo4j instance.

Run against the Docker Compose Neo4j instance from
``docker/docker-compose.ci.yml`` (``make dev-services-up``). The ``skipif``
only guards the missing extra; with the extra installed the tests expect a
reachable Neo4j at the default ``NEO4J_URI``.
"""

import asyncio
import importlib.util
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest

from agrag.common.data_models.cutover_job import CUTOVER_JOB_LABEL
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.graph_record import DeferredWrites, NodeRecord
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.common.data_models.resolved_entity import (
    RESOLVED_AS,
    RESOLVED_ENTITY_LABEL,
    ResolvedEntity,
)
from agrag.common.data_models.vector_record import VectorWork
from agrag.cypher.cutover_job_read import find_incomplete_jobs_query
from agrag.cypher.cutover_job_write import (
    acquire_lease_query,
    begin_rollback_query,
    claim_pending_job_query,
    commit_job_query,
    finish_cleaning_query,
    renew_lease_query,
    start_cleaning_query,
)
from agrag.cypher.entities import (
    MERGE_ALIAS_LABEL,
    NODE_IDENTITY_LABEL,
    set_embedding_query,
    upsert_merge_alias_query,
    validate_identifier,
)
from agrag.cypher.resolution_write import replace_component_resolved_entities_query
from agrag.graphdb.errors import GraphStoreFenceError
from agrag.ingestion import resolved_entities
from agrag.ingestion._cutover import run_cutover_job
from agrag.ingestion._pending_rows import rollback_job_rows
from agrag.ingestion._resume import resume_incomplete_jobs
from agrag.ingestion.resolved_entities import MatchDecision
from agrag.ingestion.settings import CutoverJobSettings
from tests.integration._backend import build_test_store
from tests.integration._cutover_job import create_live_job


def _epoch_millis(moment: datetime) -> int:
    """Return ``moment`` as epoch milliseconds, the form the lease Cypher stores."""
    return int(moment.timestamp() * 1000)


neo4j_missing = importlib.util.find_spec("neo4j") is None


class _PromotePendingJobStore:
    """Makes a scanned pending job live just before recovery claims it."""

    def __init__(self, store: Any, job_id: str) -> None:
        """Wrap a store and target one pending job."""
        self.store = store
        self.job_id = job_id
        self.renewed = False

    async def execute_read(
        self, query: str, parameters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Delegate reads without changing the scanned result."""
        return await self.store.execute_read(query, parameters)

    async def execute_write(
        self, query: str, parameters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Renew the target immediately before recovery's pending claim."""
        if query == claim_pending_job_query() and not self.renewed:
            self.renewed = True
            await self.store.execute_write(
                "MATCH (job:CutoverJob {id: $job_id}) "
                "SET job.lease_expires_at_ms = $lease_expires_at",
                {
                    "job_id": self.job_id,
                    "lease_expires_at": _epoch_millis(
                        datetime.now(UTC) + timedelta(seconds=60)
                    ),
                },
            )
        return await self.store.execute_write(query, parameters)


class _FailFirstRenewalStore:
    """Raises a connection error on the first lease renewal, then delegates."""

    def __init__(self, store: Any) -> None:
        """Wrap a store."""
        self.store = store
        self.renewal_failed = False

    def __getattr__(self, name: str) -> Any:
        """Delegate everything this wrapper does not override."""
        return getattr(self.store, name)

    async def execute_write(
        self, query: str, parameters: dict[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Fail the first renewal, as a dropped connection would."""
        if query == renew_lease_query() and not self.renewal_failed:
            self.renewal_failed = True
            raise ConnectionError("injected renewal failure")
        return await self.store.execute_write(query, parameters)


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestCutoverJobConcurrency:
    """Concurrent lease acquisition against real Neo4j."""

    async def test_simultaneous_acquire_yields_one_winner(self) -> None:
        """Two racers for one key converge to a single winner.

        Both ``MERGE`` on the same ``document_key`` under the uniqueness
        constraint: exactly one claimant gets back its own token, with no
        constraint violation surfacing to either caller.
        """
        store = build_test_store()
        await store.connect()
        key = f"cutover-concurrency-{uuid4().hex}"
        try:
            await store.ensure_unique_constraint(
                label=CUTOVER_JOB_LABEL, properties=["document_key"]
            )
            tokens = [str(uuid4()), str(uuid4())]

            async def acquire(token: str) -> list[dict[str, Any]]:
                expires = datetime.now(UTC) + timedelta(seconds=60)
                return await store.execute_write(
                    acquire_lease_query(),
                    {
                        "job_id": str(uuid4()),
                        "document_key": key,
                        "verb": "add",
                        "lease_token": token,
                        "lease_expires_at": _epoch_millis(expires),
                        "affected_entity_ids": [],
                        "created_at": datetime.now(UTC).isoformat(),
                    },
                )

            first_rows, second_rows = await asyncio.gather(
                acquire(tokens[0]), acquire(tokens[1])
            )
            winners = [
                token
                for token, rows in zip(tokens, (first_rows, second_rows), strict=True)
                if rows and rows[0]["lease_token"] == token
            ]
            assert len(winners) == 1
        finally:
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.close()


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestCutoverJobLeaseLifetime:
    """A live job keeps an unexpired lease through every phase."""

    async def test_expired_lease_cannot_be_renewed(self) -> None:
        """A worker cannot revive its own lease after it expires."""
        store = build_test_store()
        await store.connect()
        key = f"cutover-expired-renewal-{uuid4().hex}"
        job_id = str(uuid4())
        token = str(uuid4())
        try:
            await store.ensure_unique_constraint(
                label=CUTOVER_JOB_LABEL, properties=["document_key"]
            )
            await store.execute_write(
                acquire_lease_query(),
                {
                    "job_id": job_id,
                    "document_key": key,
                    "verb": "add",
                    "lease_token": token,
                    "lease_expires_at": _epoch_millis(
                        datetime.now(UTC) - timedelta(seconds=1)
                    ),
                    "affected_entity_ids": [],
                    "created_at": datetime.now(UTC).isoformat(),
                },
            )

            renewed = await store.execute_write(
                renew_lease_query(),
                {
                    "job_id": job_id,
                    "lease_token": token,
                    "lease_expires_at": _epoch_millis(
                        datetime.now(UTC) + timedelta(seconds=300)
                    ),
                },
            )

            assert renewed == []
        finally:
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.close()

    @pytest.mark.parametrize(
        ("state", "transition"),
        [
            ("pending", commit_job_query()),
            ("committed", start_cleaning_query()),
            ("cleaning", finish_cleaning_query()),
        ],
    )
    async def test_expired_lease_cannot_advance_phase(
        self, state: str, transition: str
    ) -> None:
        """A worker cannot advance any phase after its lease expires."""
        store = build_test_store()
        await store.connect()
        key = f"cutover-expired-transition-{uuid4().hex}"
        job_id = str(uuid4())
        token = str(uuid4())
        try:
            await store.ensure_unique_constraint(
                label=CUTOVER_JOB_LABEL, properties=["document_key"]
            )
            await store.execute_write(
                acquire_lease_query(),
                {
                    "job_id": job_id,
                    "document_key": key,
                    "verb": "add",
                    "lease_token": token,
                    "lease_expires_at": _epoch_millis(
                        datetime.now(UTC) - timedelta(seconds=1)
                    ),
                    "affected_entity_ids": [],
                    "created_at": datetime.now(UTC).isoformat(),
                },
            )
            await store.execute_write(
                "MATCH (job:CutoverJob {id: $job_id}) SET job.state = $state",
                {"job_id": job_id, "state": state},
            )

            transitioned = await store.execute_write(
                transition,
                {
                    "job_id": job_id,
                    "lease_token": token,
                    "component_seed_ids": [],
                    "created_entity_ids": [],
                },
            )

            assert transitioned == []
        finally:
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.close()

    async def test_recovery_renews_lease_during_slow_cleanup(self) -> None:
        """Recovery can finish cleanup that outlasts its initial lease."""
        store = build_test_store()
        await store.connect()
        key = f"cutover-slow-recovery-{uuid4().hex}"
        job_id = str(uuid4())
        token = str(uuid4())
        affected_entity_id = str(uuid4())
        prune_ran = False
        try:
            await store.ensure_unique_constraint(
                label=CUTOVER_JOB_LABEL, properties=["document_key"]
            )
            await store.execute_write(
                acquire_lease_query(),
                {
                    "job_id": job_id,
                    "document_key": key,
                    "verb": "add",
                    "lease_token": token,
                    "lease_expires_at": _epoch_millis(
                        datetime.now(UTC) + timedelta(seconds=300)
                    ),
                    "affected_entity_ids": [affected_entity_id],
                    "created_at": datetime.now(UTC).isoformat(),
                },
            )
            assert await store.execute_write(
                commit_job_query(),
                {
                    "job_id": job_id,
                    "lease_token": token,
                    "component_seed_ids": [],
                    "created_entity_ids": [],
                },
            )
            await store.execute_write(
                "MATCH (job:CutoverJob {id: $job_id}) "
                "SET job.lease_expires_at_ms = $lease_expires_at",
                {
                    "job_id": job_id,
                    "lease_expires_at": _epoch_millis(
                        datetime.now(UTC) - timedelta(seconds=1)
                    ),
                },
            )

            async def slow_prune(
                _: list[object],
                __: list[object],
                ___: list[object],
                _vector_work: VectorWork,
            ) -> None:
                nonlocal prune_ran
                prune_ran = True
                await asyncio.sleep(1.1)

            recovered = await resume_incomplete_jobs(
                store, roll_forward=slow_prune, lease_ttl_seconds=1
            )
            rows = await store.execute_read(
                "MATCH (job:CutoverJob {id: $job_id}) RETURN job.state AS state, "
                "job.lease_token AS lease_token, "
                "job.lease_expires_at_ms AS lease_expires_at_ms, timestamp() AS now",
                {"job_id": job_id},
            )

            assert recovered == [job_id], {"prune_ran": prune_ran, "job": rows}
            assert [row["state"] for row in rows] == ["done"]
            assert prune_ran
        finally:
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.close()

    async def test_recovery_does_not_rollback_a_pending_job_renewed_after_scan(
        self,
    ) -> None:
        """Recovery fences a stale expiry result before deleting pending writes."""
        store = build_test_store()
        await store.connect()
        key = f"cutover-stale-pending-{uuid4().hex}"
        job_id = str(uuid4())
        token = str(uuid4())
        try:
            await store.ensure_unique_constraint(
                label=CUTOVER_JOB_LABEL, properties=["document_key"]
            )
            await store.execute_write(
                acquire_lease_query(),
                {
                    "job_id": job_id,
                    "document_key": key,
                    "verb": "add",
                    "lease_token": token,
                    "lease_expires_at": _epoch_millis(
                        datetime.now(UTC) - timedelta(seconds=1)
                    ),
                    "affected_entity_ids": [],
                    "created_at": datetime.now(UTC).isoformat(),
                },
            )
            await store.execute_write(
                "CREATE (:TestCutoverPending {_pending_job_id: $job_id})",
                {"job_id": job_id},
            )
            recovering_store = _PromotePendingJobStore(store, job_id)

            recovered = await resume_incomplete_jobs(recovering_store)
            job_rows = await store.execute_read(
                "MATCH (job:CutoverJob {id: $job_id}) RETURN job.state AS state",
                {"job_id": job_id},
            )
            pending_rows = await store.execute_read(
                "MATCH (node:TestCutoverPending {_pending_job_id: $job_id}) "
                "RETURN count(node) AS count",
                {"job_id": job_id},
            )

            assert recovering_store.renewed
            assert recovered == []
            assert job_rows == [{"state": "pending"}]
            assert pending_rows == [{"count": 1}]
        finally:
            await store.execute_write(
                "MATCH (node:TestCutoverPending {_pending_job_id: $job_id}) "
                "DETACH DELETE node",
                {"job_id": job_id},
            )
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.close()

    async def test_cleaning_job_is_not_resumable_while_its_lease_is_live(
        self,
    ) -> None:
        """Entering cleaning must not make the job look abandoned.

        A concurrent ``Graph.open`` resume decides from ``lease_expired``;
        it must read ``False`` for a job that just started cleaning.
        """
        store = build_test_store()
        await store.connect()
        key = f"cutover-cleaning-lease-{uuid4().hex}"
        job_id = str(uuid4())
        token = str(uuid4())
        try:
            await store.ensure_unique_constraint(
                label=CUTOVER_JOB_LABEL, properties=["document_key"]
            )
            expires = datetime.now(UTC) + timedelta(seconds=300)
            await store.execute_write(
                acquire_lease_query(),
                {
                    "job_id": job_id,
                    "document_key": key,
                    "verb": "add",
                    "lease_token": token,
                    "lease_expires_at": _epoch_millis(expires),
                    "affected_entity_ids": [],
                    "created_at": datetime.now(UTC).isoformat(),
                },
            )
            seed_id = str(uuid4())
            params = {
                "job_id": job_id,
                "lease_token": token,
                "component_seed_ids": [seed_id],
                "created_entity_ids": [],
            }
            assert await store.execute_write(commit_job_query(), params)
            assert await store.execute_write(start_cleaning_query(), params)

            rows = await store.execute_read(find_incomplete_jobs_query())
            [row] = [r for r in rows if r["id"] == job_id]
            assert row["state"] == "cleaning"
            assert row["component_seed_ids"] == [seed_id]
            assert row["lease_expired"] is False
        finally:
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.close()

    async def test_slow_job_keeps_its_lease_past_the_ttl(self) -> None:
        """A phase longer than the TTL is not stolen by a concurrent resume."""
        store = build_test_store()
        await store.connect()
        key = f"cutover-slow-{uuid4().hex}"
        seen: dict[str, str] = {}
        resumed: list[str] = []
        ttl_seconds = 5

        async def slow_write(job_id: Any) -> None:
            seen["job_id"] = str(job_id)
            await asyncio.sleep(ttl_seconds + 1)
            resumed.extend(await resume_incomplete_jobs(store))

        async def cleanup(
            _: list[object],
            __: list[object],
            ___: list[object],
            _vector_work: VectorWork,
        ) -> None:
            return None

        try:
            await store.setup_constraints()
            await run_cutover_job(
                verb="add",
                created_entity_ids=[],
                document_key=key,
                affected_entity_ids=[],
                graph_store=store,
                settings=CutoverJobSettings(lease_ttl_seconds=ttl_seconds),
                pending_write=slow_write,
                cleanup=cleanup,
                deferred=DeferredWrites(),
            )
            assert seen["job_id"] not in resumed
            rows = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $key}) RETURN job.state AS s",
                {"key": key},
            )
            assert rows == [{"s": "done"}]
        finally:
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.close()

    async def test_slow_resolved_entity_summary_keeps_the_lease(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A summary longer than the TTL does not cost a job its lease.

        The summary of a resolved entity can call an LLM. The job writes its
        match decisions and its resolved entity under its fence, and a renewal
        must still get through while the summary runs.
        """
        store = build_test_store()
        await store.connect()
        tag = uuid4().hex
        key = f"cutover-slow-summary-{tag}"
        label = validate_identifier(f"SlowSummary{tag[:12]}")
        schema = GraphSchema(
            name="slow-summary-probe",
            version="1",
            entities=[EntityType(label=label, description="Probe entity.")],
            relations=[],
        )
        first, second = (
            Entity(id=uuid4(), label=label, name=name, properties={"probe": tag})
            for name in ("Ada", "Ada Lovelace")
        )
        decision = MatchDecision(
            entity_a_id=first.id,
            entity_b_id=second.id,
            comparator="FuzzyMatch",
            score=0.98,
            decided_at=datetime.now(UTC),
        )
        ttl_seconds = 10
        compute = resolved_entities.compute_resolved_entity

        async def slow_compute(*args: Any, **kwargs: Any) -> ResolvedEntity:
            await asyncio.sleep(ttl_seconds * 1.5)
            return await compute(*args, **kwargs)

        monkeypatch.setattr(resolved_entities, "compute_resolved_entity", slow_compute)
        deferred = DeferredWrites()

        async def pending(job_id: UUID) -> None:
            await store.upsert_nodes(
                label,
                [first.to_node_record(), second.to_node_record()],
                pending_job_id=job_id,
                deferred=deferred,
            )
            await resolved_entities.write_matches_and_rebuild(
                [decision],
                graph_store=store,
                schema=schema,
                members=[first, second],
                pending_job_id=str(job_id),
                deferred=deferred,
            )

        async def cleanup(
            _: list[object],
            __: list[object],
            ___: list[object],
            _vector_work: VectorWork,
        ) -> None:
            return None

        try:
            await store.ensure_unique_constraint(
                label=CUTOVER_JOB_LABEL, properties=["document_key"]
            )
            await run_cutover_job(
                verb="add",
                created_entity_ids=[],
                document_key=key,
                affected_entity_ids=[],
                graph_store=store,
                settings=CutoverJobSettings(lease_ttl_seconds=ttl_seconds),
                pending_write=pending,
                cleanup=cleanup,
                deferred=deferred,
            )

            jobs = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $key}) RETURN job.state AS s",
                {"key": key},
            )
            resolved = await store.execute_read(
                f"MATCH (:{NODE_IDENTITY_LABEL} {{id: $id}})"
                f"-[:{RESOLVED_AS}]->(r:{RESOLVED_ENTITY_LABEL}) "
                "RETURN r._pending_job_id AS pending",
                {"id": str(first.id)},
            )
            assert jobs == [{"s": "done"}]
            assert resolved == [{"pending": None}]
        finally:
            await store.execute_write(
                f"MATCH (:{NODE_IDENTITY_LABEL} {{probe: $tag}})"
                f"-[:{RESOLVED_AS}]->(r:{RESOLVED_ENTITY_LABEL}) "
                "DETACH DELETE r",
                {"tag": tag},
            )
            await store.execute_write(
                "MATCH (n {probe: $tag}) DETACH DELETE n", {"tag": tag}
            )
            await store.execute_write(
                f"MATCH (a:{MERGE_ALIAS_LABEL}) WHERE a.merge_key STARTS WITH $prefix "
                "DELETE a",
                {"prefix": f"{label}:"},
            )
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.close()

    async def test_job_survives_a_failed_lease_renewal(self) -> None:
        """A job that outlives its first lease completes after a renewal error.

        The pending write runs past the lease that acquiring the job set, so
        the job reaches ``done`` only if a renewal after the failed one went
        through.
        """
        store = build_test_store()
        await store.connect()
        flaky = _FailFirstRenewalStore(store)
        key = f"cutover-renewal-retry-{uuid4().hex}"
        ttl_seconds = 3

        async def slow_write(_job_id: Any) -> None:
            await asyncio.sleep(ttl_seconds * 1.5)

        async def cleanup(
            _: list[object],
            __: list[object],
            ___: list[object],
            _vector_work: VectorWork,
        ) -> None:
            return None

        try:
            await store.ensure_unique_constraint(
                label=CUTOVER_JOB_LABEL, properties=["document_key"]
            )
            await run_cutover_job(
                verb="add",
                created_entity_ids=[],
                document_key=key,
                affected_entity_ids=[],
                graph_store=flaky,
                settings=CutoverJobSettings(lease_ttl_seconds=ttl_seconds),
                pending_write=slow_write,
                cleanup=cleanup,
                deferred=DeferredWrites(),
            )

            rows = await store.execute_read(
                "MATCH (job:CutoverJob {document_key: $key}) RETURN job.state AS s",
                {"key": key},
            )
            assert flaky.renewal_failed
            assert rows == [{"s": "done"}]
        finally:
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.close()


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestStalledJobWrites:
    """A worker that lost its job to a takeover can no longer write pending rows."""

    @pytest.mark.parametrize("taken_over", [False, True])
    async def test_stalled_job_writes_nothing_after_takeover(
        self, taken_over: bool
    ) -> None:
        """Pending writes of a stalled job raise and leave no row behind.

        Job A's lease expires while its worker is still running. Recovery
        claims A, which keeps A's id and moves it to ``rolling_back``. With
        ``taken_over`` the rollback also finishes and job B acquires the same
        document, so A's node is gone. In both windows A's late writes would
        carry A's tag, and no later rollback would remove them.
        """
        store = build_test_store()
        await store.connect()
        key = f"cutover-stalled-{uuid4().hex}"
        stalled_job_id = uuid4()
        stalled_token = str(uuid4())
        rollback_token = uuid4()
        node_id = uuid4()
        merge_key = f"stalled-{uuid4().hex}"
        try:
            await store.ensure_unique_constraint(
                label=CUTOVER_JOB_LABEL, properties=["document_key"]
            )
            await store.execute_write(
                acquire_lease_query(),
                {
                    "job_id": str(stalled_job_id),
                    "document_key": key,
                    "verb": "add",
                    "lease_token": stalled_token,
                    "lease_expires_at": _epoch_millis(
                        datetime.now(UTC) - timedelta(seconds=1)
                    ),
                    "affected_entity_ids": [],
                    "created_at": datetime.now(UTC).isoformat(),
                },
            )
            claimed = await store.execute_write(
                claim_pending_job_query(),
                {
                    "job_id": str(stalled_job_id),
                    "expected_lease_token": stalled_token,
                    "lease_pid": 123,
                    "lease_host": "test-host",
                    "lease_token": str(rollback_token),
                    "lease_expires_at": _epoch_millis(
                        datetime.now(UTC) + timedelta(seconds=60)
                    ),
                },
            )
            assert claimed == [{"id": str(stalled_job_id)}]
            if taken_over:
                assert await rollback_job_rows(
                    store, job_id=stalled_job_id, token=rollback_token
                )
                acquired = await store.execute_write(
                    acquire_lease_query(),
                    {
                        "job_id": str(uuid4()),
                        "document_key": key,
                        "verb": "add",
                        "lease_token": str(uuid4()),
                        "lease_expires_at": _epoch_millis(
                            datetime.now(UTC) + timedelta(seconds=60)
                        ),
                        "affected_entity_ids": [],
                        "created_at": datetime.now(UTC).isoformat(),
                    },
                )
                assert acquired[0]["id"] != str(stalled_job_id)

            with pytest.raises(GraphStoreFenceError):
                await store.upsert_nodes(
                    "TestCutoverStalled",
                    [
                        NodeRecord(
                            id=node_id,
                            labels=["TestCutoverStalled"],
                            properties={"name": "late"},
                        )
                    ],
                    pending_job_id=stalled_job_id,
                    deferred=DeferredWrites(),
                )
            with pytest.raises(GraphStoreFenceError):
                await store.execute_write(
                    upsert_merge_alias_query(),
                    {
                        "merge_keys": [merge_key],
                        "entity_id": str(node_id),
                        "pending_job_id": str(stalled_job_id),
                    },
                )

            nodes = await store.execute_read(
                f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: $id}}) RETURN n.id AS id",
                {"id": str(node_id)},
            )
            aliases = await store.execute_read(
                f"MATCH (a:{MERGE_ALIAS_LABEL} {{merge_key: $merge_key}}) "
                "RETURN a.merge_key AS merge_key",
                {"merge_key": merge_key},
            )
            assert nodes == []
            assert aliases == []
        finally:
            await store.execute_write(
                f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: $id}}) DETACH DELETE n",
                {"id": str(node_id)},
            )
            await store.execute_write(
                f"MATCH (a:{MERGE_ALIAS_LABEL} {{merge_key: $merge_key}}) "
                "DETACH DELETE a",
                {"merge_key": merge_key},
            )
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.close()

    @pytest.mark.parametrize("live", [True, False])
    async def test_fence_follows_the_job_state_not_the_returned_rows(
        self, live: bool
    ) -> None:
        """A write for a live job passes and a write for an unknown job raises.

        The two writes cover both ways a row count misleads: an empty batch
        returns no row for a live job, and a query that ends in an aggregate
        returns a row even when the guard matched no job.
        """
        store = build_test_store()
        await store.connect()
        key = f"cutover-fence-{uuid4().hex}"
        node_id = uuid4()
        try:
            job_id = await create_live_job(store, key) if live else uuid4()
            writes = [
                store.upsert_nodes(
                    "TestCutoverFence",
                    [
                        NodeRecord(
                            id=node_id, labels=["TestCutoverFence"], properties={}
                        )
                    ],
                    pending_job_id=job_id,
                    deferred=DeferredWrites(),
                ),
                store.execute_write(
                    set_embedding_query("embedding"),
                    {"records": [], "pending_job_id": str(job_id)},
                ),
                store.execute_write(
                    replace_component_resolved_entities_query(),
                    {"member_ids": [str(node_id)], "pending_job_id": str(job_id)},
                ),
            ]

            for write in writes:
                if live:
                    await write
                else:
                    with pytest.raises(GraphStoreFenceError):
                        await write

            nodes = await store.execute_read(
                f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: $id}}) RETURN n.id AS id",
                {"id": str(node_id)},
            )
            assert nodes == ([{"id": str(node_id)}] if live else [])
        finally:
            await store.execute_write(
                f"MATCH (n:{NODE_IDENTITY_LABEL} {{id: $id}}) DETACH DELETE n",
                {"id": str(node_id)},
            )
            await store.execute_write(
                "MATCH (job:CutoverJob {document_key: $key}) DETACH DELETE job",
                {"key": key},
            )
            await store.close()


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestRollbackJobRowsAgainstRealNeo4j:
    """Rollback executed against a real Neo4j instance.

    The rollback statements chain per-label and per-type matches, and a
    relationship match with zero rows silently drops the whole result row
    unless it is optional, which no substring-based unit test can catch. These
    tests run the rollback against a real job, including the case where the
    job tagged no relationships.
    """

    async def test_rollback_with_no_relationships_still_deletes_the_job_node(
        self,
    ) -> None:
        """Rollback deletes the job node even when no relationship is tagged."""
        store = build_test_store()
        await store.connect()
        job_id = str(uuid4())
        token = str(uuid4())
        try:
            await store.execute_write(
                f"CREATE (job:{CUTOVER_JOB_LABEL} {{id: $job_id, document_key: $key, "
                "state: 'pending', lease_token: $token}) "
                "CREATE (a:TestCutoverPending {name: 'a', _pending_job_id: $job_id})",
                {
                    "job_id": job_id,
                    "key": f"rollback-test-{job_id}",
                    "token": token,
                },
            )
            begun = await store.execute_write(
                begin_rollback_query(), {"job_id": job_id, "lease_token": token}
            )
            rolled_back = await rollback_job_rows(
                store, job_id=UUID(job_id), token=UUID(token)
            )
            assert begun == [{"id": job_id}]
            assert rolled_back is True
            job_left = await store.execute_read(
                f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) RETURN job",
                {"job_id": job_id},
            )
            assert job_left == []
        finally:
            await store.execute_write(
                "MATCH (n:TestCutoverPending) DETACH DELETE n", {}
            )
            await store.execute_write(
                f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) DETACH DELETE job",
                {"job_id": job_id},
            )
            await store.close()

    async def test_claimed_rollback_with_no_pending_data_still_deletes_the_job_node(
        self,
    ) -> None:
        """A claimed rollback releases a lease before a pending write starts."""
        store = build_test_store()
        await store.connect()
        job_id = str(uuid4())
        token = str(uuid4())
        try:
            await store.execute_write(
                f"CREATE (job:{CUTOVER_JOB_LABEL} {{"
                "id: $job_id, document_key: $key, state: 'pending', "
                "lease_token: $token, lease_expires_at_ms: $lease_expires_at})",
                {
                    "job_id": job_id,
                    "key": f"rollback-empty-test-{job_id}",
                    "token": token,
                    "lease_expires_at": _epoch_millis(
                        datetime.now(UTC) + timedelta(seconds=60)
                    ),
                },
            )
            begun = await store.execute_write(
                begin_rollback_query(), {"job_id": job_id, "lease_token": token}
            )
            rolled_back = await rollback_job_rows(
                store, job_id=UUID(job_id), token=UUID(token)
            )
            assert begun == [{"id": job_id}]
            assert rolled_back is True
            job_left = await store.execute_read(
                f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) RETURN job",
                {"job_id": job_id},
            )
            assert job_left == []
        finally:
            await store.execute_write(
                f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) DETACH DELETE job",
                {"job_id": job_id},
            )
            await store.close()
