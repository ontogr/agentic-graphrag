"""Commit admission against blocks that arrive while a job is in flight.

Each case stages a pending match against a real graph store, changes the
committed rules before the commit, and checks that the commit refuses the
match and leaves no derived group behind. The JSON file written at the end of
each case is the repeatable record of what the commit published.
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.graph_record import DeferredWrites
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.common.data_models.resolved_entity import BlockSource
from agrag.common.data_models.vector_record import VectorWork
from agrag.cypher.entities import validate_identifier
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.ingestion._cutover import run_cutover_job
from agrag.ingestion.match_blocks import write_keep_apart_blocks
from agrag.ingestion.reports import AddResult
from agrag.ingestion.resolved_entities import MatchDecision, write_matches_and_rebuild
from agrag.ingestion.settings import CutoverJobSettings
from tests.integration._backend import build_test_store


def _schema(label: str) -> GraphSchema:
    """Build the smallest schema for the probe label used by one case."""
    return GraphSchema(
        name="commit-admission-probe",
        version="1",
        entities=[EntityType(label=label, description="Probe entity.")],
        relations=[],
    )


def _entity(label: str, name: str) -> Entity:
    """Build a committed entity with a live merge key."""
    return Entity(id=uuid4(), label=label, name=name, source_chunk_ids=[uuid4()])


def _decision(first: UUID, second: UUID) -> list[MatchDecision]:
    """Build one confirmed match decision between two entities."""
    return [
        MatchDecision(
            entity_a_id=first,
            entity_b_id=second,
            comparator="fuzzy_fast_path",
            decided_at=datetime.now(UTC),
        )
    ]


async def _pending_rebuild(
    store: GraphStore,
    schema: GraphSchema,
    decision: list[MatchDecision],
    members: Sequence[Entity],
    *,
    job_id: UUID,
    deferred: DeferredWrites,
) -> None:
    """Stage one match and its resolved entity under the job's tag."""
    await write_matches_and_rebuild(
        decision,
        graph_store=store,
        schema=schema,
        members=list(members),
        pending_job_id=str(job_id),
        deferred=deferred,
    )


async def _block(
    store: GraphStore, first: UUID, second: UUID, *, source: BlockSource
) -> None:
    """Write a committed keep apart block for one pair."""

    async def write(transaction: GraphStoreTransaction) -> None:
        await write_keep_apart_blocks(
            transaction, [(first, second)], block_source=source, pending_job_id=None
        )

    await store.run_in_transaction(write)


async def _cleanup(
    _: list[UUID], __: list[UUID], ___: list[UUID], _vector_work: VectorWork
) -> str:
    """Leave committed rows untouched during cleanup."""
    return "cleaned"


class TestCommitAdmission:
    """A commit rechecks pending matches after committed rules changed."""

    async def test_commit_sees_a_block_staged_by_its_own_job(
        self, tmp_path: Path
    ) -> None:
        """A job's pending block stops a match joined through another writer."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        first, second, third = (
            _entity(label, "Astra Quasar"),
            _entity(label, "Borealis Quasar"),
            _entity(label, "Cygnus Quasar"),
        )
        await store.upsert_nodes(
            label,
            [entity.to_node_record() for entity in (first, second, third)],
        )

        async def pending(job_id: UUID) -> AddResult:
            deferred = DeferredWrites()
            await _pending_rebuild(
                store,
                schema,
                _decision(first.id, third.id),
                [first, third],
                job_id=job_id,
                deferred=deferred,
            )

            async def block(transaction: GraphStoreTransaction) -> None:
                await write_keep_apart_blocks(
                    transaction,
                    [(first.id, second.id)],
                    block_source=BlockSource.MODEL,
                    pending_job_id=str(job_id),
                )

            await store.run_in_transaction(block)
            await write_matches_and_rebuild(
                _decision(second.id, third.id),
                graph_store=store,
                schema=schema,
                members=[second, third],
            )
            return AddResult()

        try:
            result = await run_cutover_job(
                verb="add",
                created_entity_ids=[],
                document_key=uuid4().hex,
                affected_entity_ids=[],
                graph_store=store,
                settings=CutoverJobSettings(),
                pending_write=pending,
                cleanup=_cleanup,
                deferred=DeferredWrites(),
            )
            assert result[0].refused_matches >= 1
            active = await store.execute_read(
                "MATCH (a:_Node)-[match:MATCHES]->(b:_Node) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "AND match.active = true RETURN a.id AS a, b.id AS b",
                {"ids": [str(first.id), str(second.id), str(third.id)]},
            )
            assert frozenset((str(first.id), str(third.id))) not in {
                frozenset((row["a"], row["b"])) for row in active
            }
            grouped = await store.execute_read(
                "MATCH (resolved:ResolvedEntity) "
                "WHERE all(member IN $members "
                "WHERE member IN resolved.member_ids) "
                "RETURN resolved.member_ids AS members",
                {"members": [str(first.id), str(third.id)]},
            )
            assert grouped == []
            (tmp_path / "pending-block-commit.json").write_text(
                json.dumps({"refused_matches": result[0].refused_matches})
            )
        finally:
            await store.execute_write(f"MATCH (node:{label}) DETACH DELETE node")
            await store.execute_write("MATCH (block:KEEP_APART) DELETE block")
            await store.execute_write("MATCH (node:ResolvedEntity) DETACH DELETE node")
            await store.execute_write("MATCH (job:CutoverJob) DETACH DELETE job")
            await store.close()

    async def test_refused_pending_match_leaves_no_stale_group(
        self, tmp_path: Path
    ) -> None:
        """A user block during a job removes the pending resolved entity."""
        store = build_test_store()
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        schema = _schema(label)
        first, second = (
            _entity(label, "Aurora Meridian"),
            _entity(label, "Boreal Meridian"),
        )
        await store.upsert_nodes(
            label,
            [entity.to_node_record() for entity in (first, second)],
        )

        async def pending(job_id: UUID) -> AddResult:
            deferred = DeferredWrites()
            await _pending_rebuild(
                store,
                schema,
                _decision(first.id, second.id),
                [first, second],
                job_id=job_id,
                deferred=deferred,
            )
            await _block(store, first.id, second.id, source=BlockSource.USER)
            return AddResult()

        try:
            result = await run_cutover_job(
                verb="add",
                created_entity_ids=[],
                document_key=uuid4().hex,
                affected_entity_ids=[],
                graph_store=store,
                settings=CutoverJobSettings(),
                pending_write=pending,
                cleanup=_cleanup,
                deferred=DeferredWrites(),
            )
            assert result[0].refused_matches == 1
            active = await store.execute_read(
                "MATCH (a:_Node)-[match:MATCHES]->(b:_Node) "
                "WHERE a.id IN $ids AND b.id IN $ids "
                "AND match.active = true RETURN a.id AS a, b.id AS b",
                {"ids": [str(first.id), str(second.id)]},
            )
            assert active == []
            memberships = await store.execute_read(
                "MATCH (a:_Node)-[member:RESOLVED_AS]->(resolved:ResolvedEntity) "
                "WHERE a.id IN $ids RETURN a.id AS id",
                {"ids": [str(first.id), str(second.id)]},
            )
            assert memberships == []
            (tmp_path / "refused-group-commit.json").write_text(
                json.dumps({"refused_matches": result[0].refused_matches})
            )
        finally:
            await store.execute_write(f"MATCH (node:{label}) DETACH DELETE node")
            await store.execute_write("MATCH (block:KEEP_APART) DELETE block")
            await store.execute_write("MATCH (node:ResolvedEntity) DETACH DELETE node")
            await store.execute_write("MATCH (job:CutoverJob) DETACH DELETE job")
            await store.close()
