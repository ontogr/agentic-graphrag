"""Retention operations against a real project history graph."""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import patch
from uuid import UUID

import pytest

from agrag.common.data_models.decision import (
    DecisionSupportInput,
    EventSupportInput,
    ReviewState,
)
from agrag.common.data_models.graph_record import (
    DeferredWrites,
    NodeRecord,
    RelationRecord,
    UpsertResult,
)
from agrag.common.data_models.retention import RetentionErrorCode
from agrag.common.data_models.task import (
    EventKind,
    StepResultBasis,
    StepResultValidity,
    StepState,
)
from agrag.common.data_models.write_result import WriteErrorCode
from agrag.decisions import DecisionTraces
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.history.retention import HistoryRetention
from agrag.history.tasks import ConversationHistory
from tests.integration._backend import build_test_store, selected_backend


class _FailingTransaction(GraphStoreTransaction):
    """A transaction handle that raises on one chosen write."""

    def __init__(self, tx: GraphStoreTransaction, *, fail_on_write: int) -> None:
        self._tx = tx
        self._fail_on_write = fail_on_write
        self._writes = 0

    async def execute_read(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        return await self._tx.execute_read(query, parameters)

    async def execute_write(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        self._writes += 1
        if self._writes == self._fail_on_write:
            raise RuntimeError("simulated failure during redaction")
        return await self._tx.execute_write(query, parameters)

    async def upsert_nodes(
        self,
        label: str,
        nodes: Sequence[NodeRecord],
        *,
        batch_size: int = 256,
        pending_job_id: UUID | None = None,
        deferred: DeferredWrites | None = None,
    ) -> UpsertResult | None:
        return await self._tx.upsert_nodes(
            label,
            nodes,
            batch_size=batch_size,
            pending_job_id=pending_job_id,
            deferred=deferred,
        )

    async def upsert_relations(
        self,
        relations: Sequence[RelationRecord],
        *,
        batch_size: int = 256,
        pending_job_id: UUID | None = None,
        deferred: DeferredWrites | None = None,
    ) -> UpsertResult | None:
        return await self._tx.upsert_relations(
            relations,
            batch_size=batch_size,
            pending_job_id=pending_job_id,
            deferred=deferred,
        )


class _PausedTransaction(_FailingTransaction):
    """A transaction handle that waits before one chosen write."""

    def __init__(
        self,
        tx: GraphStoreTransaction,
        *,
        reached: asyncio.Event,
        release: asyncio.Event,
        pause_on_write: int = 1,
    ) -> None:
        super().__init__(tx, fail_on_write=0)
        self._reached = reached
        self._release = release
        self._pause_on_write = pause_on_write
        self._writes = 0
        self._paused = False

    async def execute_write(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        self._writes += 1
        if self._writes == self._pause_on_write and not self._paused:
            self._paused = True
            self._reached.set()
            await self._release.wait()
        return await self._tx.execute_write(query, parameters)


class _PausedBeforeQueryTransaction(_FailingTransaction):
    """A transaction handle that waits before a query fragment is executed."""

    def __init__(
        self,
        tx: GraphStoreTransaction,
        *,
        reached: asyncio.Event,
        release: asyncio.Event,
        fragment: str,
    ) -> None:
        super().__init__(tx, fail_on_write=0)
        self._reached = reached
        self._release = release
        self._fragment = fragment
        self._paused = False

    async def execute_write(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        if not self._paused and self._fragment in query:
            self._paused = True
            self._reached.set()
            await self._release.wait()
        return await self._tx.execute_write(query, parameters)


@asynccontextmanager
async def _wrapped_transactions(
    store: GraphStore,
    wrap: Callable[[GraphStoreTransaction], GraphStoreTransaction],
):
    """Pass every transaction of the store instance through ``wrap``."""
    original = store.run_in_transaction

    async def wrapped_run(
        work: Callable[[GraphStoreTransaction], Awaitable[Any]],
    ) -> Any:
        async def wrapped_work(tx: GraphStoreTransaction) -> Any:
            return await work(wrap(tx))

        return await original(wrapped_work)

    with patch.object(store, "run_in_transaction", wrapped_run):
        yield


@asynccontextmanager
async def _failing_writes(store: GraphStore, *, fail_on_write: int):
    """Make one write in each transaction fail on the store instance."""
    async with _wrapped_transactions(
        store, lambda tx: _FailingTransaction(tx, fail_on_write=fail_on_write)
    ):
        yield


class TestHistoryRetention:
    """Project-scoped event and task retention behavior."""

    async def test_redact_event_refuses_a_stale_revision(self, store, project):
        """A redaction approved for an older event state changes nothing."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("revision", "record a redactable event")
        event = await tasks.record_event(
            "revision", EventKind.NOTE, payload="private text", request_id="revision-1"
        )

        if event.event is None:
            pytest.fail("Expected event.event to be present")
        result = await HistoryRetention(store, project, "agent").redact_event(
            str(event.event.id), expected_revision='{"stale": true}'
        )
        rows = await store.execute_read(
            "MATCH (e:HistoryEvent {id: $id}) RETURN e.payload AS payload",
            {"id": str(event.event.id)},
        )

        assert not result.recorded
        assert result.error is RetentionErrorCode.REVISION_CHANGED
        assert rows[0]["payload"] == "private text"

    async def test_redact_event_is_idempotent_and_preserves_event_identity(
        self, store, project, other_project
    ):
        """Redaction removes body text and retains event metadata and hash."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("notes", "record notes")
        event = await tasks.record_event(
            "notes", EventKind.NOTE, payload="private text", request_id="event-1"
        )
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        await tasks.set_step(
            "notes",
            "use tool output",
            StepState.COMPLETED,
            result_event_sequence=event.event.sequence,
            result_basis=StepResultBasis.SUPPORTED,
            supports=[
                EventSupportInput(task_name="notes", sequence=event.event.sequence)
            ],
        )
        decision = await DecisionTraces(
            store, project_id=project, agent_id="agent"
        ).record_decision(
            "notes",
            "private-event",
            "use the tool output",
            "event support",
            supports=[
                EventSupportInput(task_name="notes", sequence=event.event.sequence)
            ],
        )
        assert decision.recorded
        retention = HistoryRetention(store, project, "agent")

        result = await retention.redact_event(
            str(event.event.id), request_id="redact-1"
        )
        replay = await retention.redact_event(
            str(event.event.id), request_id="redact-1"
        )
        reused = await retention.redact_event("another-event-id", request_id="redact-1")
        foreign = await HistoryRetention(store, other_project, "agent").redact_event(
            str(event.event.id)
        )
        rows = await store.execute_read(
            "MATCH (t:HistoryTask {project_id: $project_id})-[:HAS_EVENT]->"
            "(e:HistoryEvent {id: $event_id}) RETURN e AS event",
            {"project_id": project, "event_id": str(event.event.id)},
        )

        assert result.recorded and replay == result
        assert not reused.recorded
        assert reused.error is RetentionErrorCode.REQUEST_ID_REUSED
        assert not foreign.recorded
        assert rows[0]["event"]["payload"] == "[REDACTED]"
        assert rows[0]["event"]["payload_sha256"] == event.event.payload_sha256
        assert rows[0]["event"]["id"] == str(event.event.id)
        assert rows[0]["event"]["sequence"] == event.event.sequence
        assert rows[0]["event"]["kind"] == event.event.kind.value
        if rows[0]["event"]["redacted_at"] is None:
            pytest.fail("Expected value to be present")
        exact = await tasks.fetch_event("notes", event.event.sequence)
        if exact.event is None:
            pytest.fail("Expected exact.event to be present")
        if exact.event.redacted_at is None:
            pytest.fail("Expected exact.event.redacted_at to be present")
        assert exact.event.payload == "[REDACTED]"
        replayed_event = await tasks.record_event(
            "notes", EventKind.NOTE, payload="private text", request_id="event-1"
        )
        if replayed_event.event is None:
            pytest.fail("Expected replayed_event.event to be present")
        assert replayed_event.event.payload == "[REDACTED]"
        assert replayed_event.event.redacted_at == exact.event.redacted_at
        if decision.decision is None:
            pytest.fail("Expected decision.decision to be present")
        assert str(decision.decision.id) in result.affected_decision_ids
        current = await DecisionTraces(
            store, project_id=project, agent_id="agent"
        ).get_decision(decision.decision.id)
        if current.decision is None:
            pytest.fail("Expected current.decision to be present")
        assert current.decision.review_state.value == "needs_review"
        view = await tasks.get_task("notes")
        if view.view is None:
            pytest.fail("Expected view.view to be present")
        completed = view.view.steps[StepState.COMPLETED][0]
        assert completed.state is StepState.COMPLETED
        assert completed.result_validity is StepResultValidity.UNAVAILABLE

    async def test_delete_task_flags_event_dependents_and_removes_owned_history(
        self, store, project
    ):
        """Deleting a source task flags direct dependents and removes its graph."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("source", "source work")
        await tasks.create_task("consumer", "dependent work")
        event = await tasks.record_event("source", EventKind.NOTE, payload="source")
        consumer_event = await tasks.record_event(
            "consumer", EventKind.NOTE, payload="consumer"
        )
        decisions = DecisionTraces(store, project_id=project, agent_id="agent")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        decision = await decisions.record_decision(
            "consumer",
            "choice",
            "keep",
            "based on source",
            supports=[
                EventSupportInput(task_name="source", sequence=event.event.sequence)
            ],
        )

        result = await HistoryRetention(store, project, "agent").delete_task("source")
        if decision.decision is None:
            pytest.fail("Expected decision.decision to be present")
        decision_rows = await store.execute_read(
            "MATCH (t:HistoryTask {project_id: $project_id})-[:MADE]->"
            "(d:Decision {id: $id}) "
            "RETURN d.review_state AS review_state, "
            "d.review_reason AS review_reason",
            {"project_id": project, "id": str(decision.decision.id)},
        )
        task_after = await tasks.list_events("source")
        consumer_after = await tasks.list_events("consumer")

        assert result.recorded
        assert result.affected_decision_ids == [str(decision.decision.id)]
        assert decision_rows == [
            {"review_state": "needs_review", "review_reason": "source_removed"}
        ]
        assert not task_after.found
        if consumer_event.event is None:
            pytest.fail("Expected consumer_event.event to be present")
        assert consumer_after.events[0].id == consumer_event.event.id

    async def test_redaction_blanks_decisions_that_rest_on_the_event(
        self, store, project
    ):
        """Direct and dependent decisions lose their text and keep their flag."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("source", "source work")
        await tasks.create_task("consumer", "consumer work")
        event = await tasks.record_event(
            "source", EventKind.NOTE, payload="PRIVATE-PAYLOAD"
        )
        history = DecisionTraces(store, project_id=project, agent_id="agent")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        direct = await history.record_decision(
            "consumer",
            "direct",
            "DIRECT-CONCLUSION",
            "DIRECT-RATIONALE",
            assumptions=["DIRECT-ASSUMPTION"],
            open_questions=["DIRECT-QUESTION"],
            supports=[
                EventSupportInput(task_name="source", sequence=event.event.sequence)
            ],
        )
        if direct.decision is None:
            pytest.fail("Expected direct.decision to be present")
        dependent = await history.supersede_decision(
            direct.decision.id,
            "DEPENDENT-CONCLUSION",
            "DEPENDENT-RATIONALE",
            reason="DEPENDENT-REASON",
            supports=[
                DecisionSupportInput(decision_id=str(direct.decision.id)),
            ],
        )
        assert direct.recorded and dependent.recorded

        result = await HistoryRetention(store, project, "agent").redact_event(
            str(event.event.id)
        )
        direct_after = await history.get_decision(direct.decision.id)
        if dependent.decision is None:
            pytest.fail("Expected dependent.decision to be present")
        dependent_after = await history.get_decision(dependent.decision.id)
        reason_rows = await store.execute_read(
            "MATCH (d:Decision {id: $id}) RETURN d.supersession_reason AS reason",
            {"id": str(dependent.decision.id)},
        )

        assert result.recorded
        assert {str(direct.decision.id), str(dependent.decision.id)} <= set(
            result.affected_decision_ids
        )
        for decision in (direct_after.decision, dependent_after.decision):
            if decision is None:
                pytest.fail("Expected decision to be present")
            assert decision.conclusion == ""
            assert decision.rationale == ""
            assert decision.assumptions == []
            assert decision.open_questions == []
            assert decision.review_state is ReviewState.NEEDS_REVIEW
        assert reason_rows[0]["reason"] is None

    @pytest.mark.parametrize("legacy_request", [False, True])
    async def test_stored_request_results_hold_no_removed_text(
        self, store, project, legacy_request: bool
    ):
        """Redaction and deletion also remove text from unlinked requests."""
        payload = "PRIVATE-PAYLOAD-SENTINEL"
        conclusion = "DECISION-TEXT-SENTINEL"
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("source", "source work")
        await tasks.create_task("consumer", "consumer work")
        event = await tasks.record_event(
            "source", EventKind.NOTE, payload=payload, request_id="ev-req"
        )
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        supports = [
            EventSupportInput(task_name="source", sequence=event.event.sequence)
        ]
        history = DecisionTraces(store, project_id=project, agent_id="agent")
        decision = await history.record_decision(
            "consumer",
            "choice",
            conclusion,
            "reason",
            supports=supports,
            request_id="dec-req",
        )
        assert decision.recorded
        if legacy_request:
            await store.execute_write(
                "MATCH (r:HistoryRequest {project_id: $project_id}) "
                "REMOVE r.event_id, r.decision_id, r.task_id",
                {"project_id": project},
            )
        retention = HistoryRetention(store, project, "agent")

        await retention.redact_event(str(event.event.id), request_id="red-req")
        replayed_event = await tasks.record_event(
            "source", EventKind.NOTE, payload=payload, request_id="ev-req"
        )
        replayed_decision = await history.record_decision(
            "consumer",
            "choice",
            conclusion,
            "reason",
            supports=supports,
            request_id="dec-req",
        )
        rows = await store.execute_read(
            "MATCH (r:HistoryRequest {project_id: $project_id}) "
            "RETURN r.result_json AS result_json",
            {"project_id": project},
        )
        if replayed_event.event is None:
            pytest.fail("Expected replayed_event.event to be present")
        assert replayed_event.event.payload == "[REDACTED]"
        if replayed_decision.decision is None:
            pytest.fail("Expected replayed_decision.decision to be present")
        assert replayed_decision.decision.conclusion == ""
        assert all(
            payload not in (row["result_json"] or "")
            and conclusion not in (row["result_json"] or "")
            for row in rows
        )

        deleted = await retention.delete_task("consumer", request_id="del-req")
        remaining = await store.execute_read(
            "MATCH (r:HistoryRequest {project_id: $project_id}) "
            "RETURN r.request_id AS request_id",
            {"project_id": project},
        )

        assert deleted.recorded
        assert "dec-req" not in {row["request_id"] for row in remaining}

    @pytest.mark.skipif(
        selected_backend() != "falkordb",
        reason="FalkorDB keeps earlier writes when a later statement fails",
    )
    async def test_interrupted_redaction_resumes_without_exposing_removed_text(
        self, store: GraphStore, project
    ):
        """A failed FalkorDB scrub resumes and never replays removed text."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("source", "source work")
        await tasks.create_task("consumer", "consumer work")
        event = await tasks.record_event(
            "source", EventKind.NOTE, payload="INTERRUPT-PAYLOAD", request_id="ev-req"
        )
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        supports = [
            EventSupportInput(task_name="source", sequence=event.event.sequence)
        ]
        history = DecisionTraces(store, project_id=project, agent_id="agent")
        decision = await history.record_decision(
            "consumer",
            "choice",
            "INTERRUPT-CONCLUSION",
            "reason",
            supports=supports,
            request_id="dec-req",
        )
        retention = HistoryRetention(store, project, "agent")

        with pytest.raises(RuntimeError):
            async with _failing_writes(store, fail_on_write=4):
                if event.event is None:
                    pytest.fail("Expected event.event to be present")
                await retention.redact_event(str(event.event.id))

        pending = await store.execute_read(
            "MATCH (e:HistoryEvent {id: $id}) RETURN e.redaction_pending AS pending",
            {"id": str(event.event.id)},
        )
        if decision.decision is None:
            pytest.fail("Expected decision.decision to be present")
        partial = await history.get_decision(decision.decision.id)
        replayed = await tasks.record_event(
            "source", EventKind.NOTE, payload="INTERRUPT-PAYLOAD", request_id="ev-req"
        )
        assert pending[0]["pending"] is True
        if partial.decision is None:
            pytest.fail("Expected partial.decision to be present")
        assert partial.decision.conclusion == ""
        if replayed.event is None:
            pytest.fail("Expected replayed.event to be present")
        assert replayed.event.payload == "[REDACTED]"

        resumed = await retention.redact_event(str(event.event.id))
        final = await store.execute_read(
            "MATCH (e:HistoryEvent {id: $id}) RETURN e.redaction_pending AS pending",
            {"id": str(event.event.id)},
        )
        flagged = await history.get_decision(decision.decision.id)

        assert resumed.recorded
        assert final[0]["pending"] is None
        if flagged.decision is None:
            pytest.fail("Expected flagged.decision to be present")
        assert flagged.decision.review_state is ReviewState.NEEDS_REVIEW

    @pytest.mark.skipif(
        selected_backend() != "falkordb",
        reason="FalkorDB keeps earlier writes when a later statement fails",
    )
    async def test_interrupted_redaction_keeps_blanked_decisions_under_review(
        self, store: GraphStore, project
    ):
        """A blanked decision stays under review when its redaction stops early."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("source", "source work")
        await tasks.create_task("consumer", "consumer work")
        event = await tasks.record_event(
            "source", EventKind.NOTE, payload="INTERRUPT-PAYLOAD"
        )
        history = DecisionTraces(store, project_id=project, agent_id="agent")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        decision = await history.record_decision(
            "consumer",
            "choice",
            "INTERRUPT-CONCLUSION",
            "reason",
            supports=[
                EventSupportInput(task_name="source", sequence=event.event.sequence)
            ],
        )
        assert decision.recorded
        retention = HistoryRetention(store, project, "agent")

        with pytest.raises(RuntimeError):
            async with _failing_writes(store, fail_on_write=4):
                if event.event is None:
                    pytest.fail("Expected event.event to be present")
                await retention.redact_event(str(event.event.id))

        if decision.decision is None:
            pytest.fail("Expected decision.decision to be present")
        partial = await history.get_decision(decision.decision.id)
        dependent = await history.record_decision(
            "consumer",
            "follow-up",
            "FOLLOW-UP-CONCLUSION",
            "reason",
            supports=[DecisionSupportInput(decision_id=str(decision.decision.id))],
        )

        if partial.decision is None:
            pytest.fail("Expected partial.decision to be present")
        assert partial.decision.conclusion == ""
        assert partial.decision.review_state is ReviewState.NEEDS_REVIEW
        assert not dependent.recorded
        assert dependent.error is WriteErrorCode.SUPPORT_NEEDS_REVIEW

    async def test_redaction_reaches_decisions_kept_after_their_task_is_deleted(
        self, store, project
    ):
        """Kept decisions are redacted even after their task is deleted."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("source", "source work")
        await tasks.create_task("kept-owner", "owner work")
        await tasks.create_task("downstream", "downstream work")
        event = await tasks.record_event(
            "source", EventKind.NOTE, payload="RETAINED-PAYLOAD"
        )
        history = DecisionTraces(store, project_id=project, agent_id="agent")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        kept = await history.record_decision(
            "kept-owner",
            "kept",
            "RETAINED-CONCLUSION",
            "reason",
            supports=[
                EventSupportInput(task_name="source", sequence=event.event.sequence)
            ],
        )
        if kept.decision is None:
            pytest.fail("Expected kept.decision to be present")
        dependent = await history.record_decision(
            "downstream",
            "later",
            "DOWNSTREAM-CONCLUSION",
            "reason",
            supports=[DecisionSupportInput(decision_id=str(kept.decision.id))],
        )
        assert kept.recorded and dependent.recorded
        retention = HistoryRetention(store, project, "agent")
        deleted = await retention.delete_task("kept-owner", include_decisions=False)

        result = await retention.redact_event(str(event.event.id))
        kept_rows = await store.execute_read(
            "MATCH (d:Decision {id: $id}) RETURN d.conclusion AS conclusion",
            {"id": str(kept.decision.id)},
        )
        if dependent.decision is None:
            pytest.fail("Expected dependent.decision to be present")
        dependent_after = await history.get_decision(dependent.decision.id)

        assert deleted.recorded
        assert result.recorded
        assert {str(kept.decision.id), str(dependent.decision.id)} <= set(
            result.affected_decision_ids
        )
        assert kept_rows[0]["conclusion"] == ""
        if dependent_after.decision is None:
            pytest.fail("Expected dependent_after.decision to be present")
        assert dependent_after.decision.conclusion == ""

    async def test_rejection_racing_a_redaction_replays_without_removed_text(
        self, store: GraphStore, project
    ):
        """A rejection stored during a redaction replays with the text removed."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("source", "source work")
        await tasks.create_task("consumer", "consumer work")
        event = await tasks.record_event(
            "source", EventKind.NOTE, payload="RACE-PAYLOAD"
        )
        history = DecisionTraces(store, project_id=project, agent_id="agent")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        decision = await history.record_decision(
            "consumer",
            "choice",
            "RACE-CONCLUSION",
            "reason",
            supports=[
                EventSupportInput(task_name="source", sequence=event.event.sequence)
            ],
        )
        assert decision.recorded
        reached = asyncio.Event()
        release = asyncio.Event()

        async with (
            build_test_store() as redaction_store,
            _wrapped_transactions(
                redaction_store,
                lambda tx: _PausedTransaction(tx, reached=reached, release=release),
            ),
        ):
            if event.event is None:
                pytest.fail("Expected event.event to be present")
            redaction = asyncio.create_task(
                HistoryRetention(redaction_store, project, "agent").redact_event(
                    str(event.event.id)
                )
            )
            await reached.wait()
            if decision.decision is None:
                pytest.fail("Expected decision.decision to be present")
            rejected = await history.reject_decision(
                decision.decision.id, "withdrawn", request_id="reject-1"
            )
            release.set()
            result = await redaction

        if decision.decision is None:
            pytest.fail("Expected decision.decision to be present")
        replayed = await history.reject_decision(
            decision.decision.id, "withdrawn", request_id="reject-1"
        )
        rows = await store.execute_read(
            "MATCH (r:HistoryRequest {project_id: $project_id}) "
            "RETURN r.result_json AS result_json",
            {"project_id": project},
        )

        assert rejected.recorded
        assert result.recorded
        if replayed.decision is None:
            pytest.fail("Expected replayed.decision to be present")
        assert replayed.decision.conclusion == ""
        assert all("RACE-CONCLUSION" not in (row["result_json"] or "") for row in rows)

    @pytest.mark.parametrize("legacy_request", [False, True])
    async def test_replay_hides_removed_text_in_a_result_stored_before_redaction(
        self, store: GraphStore, project, legacy_request: bool
    ):
        """A stored result that still holds the old text replays blanked."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("source", "source work")
        await tasks.create_task("consumer", "consumer work")
        event = await tasks.record_event(
            "source", EventKind.NOTE, payload="LATE-PAYLOAD"
        )
        history = DecisionTraces(store, project_id=project, agent_id="agent")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        decision = await history.record_decision(
            "consumer",
            "choice",
            "LATE-CONCLUSION",
            "reason",
            supports=[
                EventSupportInput(task_name="source", sequence=event.event.sequence)
            ],
        )
        assert decision.recorded
        if decision.decision is None:
            pytest.fail("Expected decision.decision to be present")
        await history.reject_decision(
            decision.decision.id, "withdrawn", request_id="reject-1"
        )
        stored = await store.execute_read(
            "MATCH (r:HistoryRequest {project_id: $project_id, request_id: "
            "'reject-1'}) "
            "RETURN r.result_json AS result_json",
            {"project_id": project},
        )

        await HistoryRetention(store, project, "agent").redact_event(
            str(event.event.id)
        )
        # A writer that stored its result before the redaction can leave this
        # copy behind; the replay must not return the old text from it.
        await store.execute_write(
            "MATCH (r:HistoryRequest {project_id: $project_id, request_id: "
            "'reject-1'}) "
            "SET r.result_json = $result_json",
            {"project_id": project, "result_json": stored[0]["result_json"]},
        )
        if legacy_request:
            await store.execute_write(
                "MATCH (r:HistoryRequest {project_id: $project_id, request_id: "
                "'reject-1'}) "
                "REMOVE r.decision_id, r.task_id",
                {"project_id": project},
            )
        replayed = await history.reject_decision(
            decision.decision.id, "withdrawn", request_id="reject-1"
        )

        if replayed.decision is None:
            pytest.fail("Expected replayed.decision to be present")
        assert replayed.decision.conclusion == ""

    async def test_decision_recorded_during_redaction_loses_its_text(
        self, store: GraphStore, project
    ):
        """A decision added while redaction starts is blanked with the others."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("source", "source work")
        await tasks.create_task("consumer", "consumer work")
        event = await tasks.record_event(
            "source", EventKind.NOTE, payload="LATE-PAYLOAD"
        )
        history = DecisionTraces(store, project_id=project, agent_id="agent")
        reached = asyncio.Event()
        release = asyncio.Event()

        async with (
            build_test_store() as redaction_store,
            _wrapped_transactions(
                redaction_store,
                lambda tx: _PausedTransaction(tx, reached=reached, release=release),
            ),
        ):
            if event.event is None:
                pytest.fail("Expected event.event to be present")
            redaction = asyncio.create_task(
                HistoryRetention(redaction_store, project, "agent").redact_event(
                    str(event.event.id)
                )
            )
            await reached.wait()
            added = await history.record_decision(
                "consumer",
                "late",
                "LATE-CONCLUSION",
                "reason",
                supports=[
                    EventSupportInput(task_name="source", sequence=event.event.sequence)
                ],
                request_id="late-decision",
            )
            release.set()
            result = await redaction

        if added.decision is None:
            pytest.fail("Expected added.decision to be present")
        after = await history.get_decision(added.decision.id)
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        replayed = await history.record_decision(
            "consumer",
            "late",
            "LATE-CONCLUSION",
            "reason",
            supports=[
                EventSupportInput(task_name="source", sequence=event.event.sequence)
            ],
            request_id="late-decision",
        )
        rows = await store.execute_read(
            "MATCH (r:HistoryRequest {project_id: $project_id}) "
            "RETURN r.result_json AS result_json",
            {"project_id": project},
        )

        assert added.recorded
        assert result.recorded
        assert str(added.decision.id) in result.affected_decision_ids
        if after.decision is None:
            pytest.fail("Expected after.decision to be present")
        assert after.decision.conclusion == ""
        if replayed.decision is None:
            pytest.fail("Expected replayed.decision to be present")
        assert replayed.decision.conclusion == ""
        assert all("LATE-CONCLUSION" not in (row["result_json"] or "") for row in rows)

    @pytest.mark.neo4j_only
    async def test_decision_holding_an_event_lock_cannot_escape_redaction(
        self, store: GraphStore, project
    ):
        """A decision paused after its event check still loses its text."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("source", "source work")
        await tasks.create_task("consumer", "consumer work")
        event = await tasks.record_event(
            "source", EventKind.NOTE, payload="HELD-PAYLOAD"
        )
        history = DecisionTraces(store, project_id=project, agent_id="agent")
        reached = asyncio.Event()
        release = asyncio.Event()

        async with (
            build_test_store() as decision_store,
            _wrapped_transactions(
                decision_store,
                lambda tx: _PausedBeforeQueryTransaction(
                    tx,
                    reached=reached,
                    release=release,
                    fragment="CREATE (t)-[:MADE]->(d:",
                ),
            ),
        ):
            if event.event is None:
                pytest.fail("Expected event.event to be present")
            recording = asyncio.create_task(
                DecisionTraces(
                    decision_store, project_id=project, agent_id="agent"
                ).record_decision(
                    "consumer",
                    "held",
                    "HELD-CONCLUSION",
                    "reason",
                    supports=[
                        EventSupportInput(
                            task_name="source", sequence=event.event.sequence
                        )
                    ],
                    request_id="held-decision",
                )
            )
            await reached.wait()
            redaction = asyncio.create_task(
                HistoryRetention(store, project, "agent").redact_event(
                    str(event.event.id)
                )
            )
            # Redaction waits for the event lock. Only release the decision
            # once that wait is visible, so an unlocked writer stays behind.
            await asyncio.wait({redaction}, timeout=2.0)
            release.set()
            added = await recording
            result = await redaction

        if added.decision is None:
            pytest.fail("Expected added.decision to be present")
        after = await history.get_decision(added.decision.id)
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        replayed = await history.record_decision(
            "consumer",
            "held",
            "HELD-CONCLUSION",
            "reason",
            supports=[
                EventSupportInput(task_name="source", sequence=event.event.sequence)
            ],
            request_id="held-decision",
        )

        assert added.recorded
        assert result.recorded
        if after.decision is None:
            pytest.fail("Expected after.decision to be present")
        assert after.decision.conclusion == ""
        if replayed.decision is None:
            pytest.fail("Expected replayed.decision to be present")
        assert replayed.decision.conclusion == ""

    @pytest.mark.neo4j_only
    async def test_decision_citing_an_affected_decision_cannot_escape_redaction(
        self, store: GraphStore, project
    ):
        """A decision citing an affected decision keeps none of the removed text."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("source", "source work")
        await tasks.create_task("consumer", "consumer work")
        event = await tasks.record_event(
            "source", EventKind.NOTE, payload="PARENT-PAYLOAD"
        )
        history = DecisionTraces(store, project_id=project, agent_id="agent")
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        parent = await history.record_decision(
            "consumer",
            "parent",
            "PARENT-CONCLUSION",
            "reason",
            supports=[
                EventSupportInput(task_name="source", sequence=event.event.sequence)
            ],
        )
        if parent.decision is None:
            pytest.fail("Expected parent.decision to be present")
        reached = asyncio.Event()
        release = asyncio.Event()

        async with (
            build_test_store() as redaction_store,
            _wrapped_transactions(
                redaction_store,
                lambda tx: _PausedBeforeQueryTransaction(
                    tx,
                    reached=reached,
                    release=release,
                    fragment="SET d.conclusion = ''",
                ),
            ),
        ):
            if event.event is None:
                pytest.fail("Expected event.event to be present")
            redaction = asyncio.create_task(
                HistoryRetention(redaction_store, project, "agent").redact_event(
                    str(event.event.id)
                )
            )
            await reached.wait()
            citing = asyncio.create_task(
                history.record_decision(
                    "consumer",
                    "citing",
                    "CITING-CONCLUSION",
                    "reason",
                    supports=[
                        DecisionSupportInput(decision_id=str(parent.decision.id))
                    ],
                    request_id="citing-decision",
                )
            )
            # A citation that waits for the redaction lock stays blocked here.
            # Release redaction once that wait is visible.
            await asyncio.wait({citing}, timeout=2.0)
            release.set()
            result = await redaction
            await citing

        decision_rows = await store.execute_read(
            "MATCH (d:Decision {project_id: $project_id}) "
            "RETURN d.conclusion AS conclusion",
            {"project_id": project},
        )
        request_rows = await store.execute_read(
            "MATCH (r:HistoryRequest {project_id: $project_id}) "
            "RETURN r.result_json AS result_json",
            {"project_id": project},
        )

        assert result.recorded
        assert str(parent.decision.id) in result.affected_decision_ids
        assert all(
            "CITING-CONCLUSION" not in row["conclusion"] for row in decision_rows
        )
        assert all(
            "CITING-CONCLUSION" not in (row["result_json"] or "")
            for row in request_rows
        )

    # A server that has run other cases can let the append finish before the delete.
    @pytest.mark.fresh_server
    async def test_event_recorded_during_deletion_cannot_be_replayed(
        self, store: GraphStore, project
    ):
        """An event written while a task is deleted replays without its text."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("doomed", "work to remove")
        reached = asyncio.Event()
        release = asyncio.Event()

        async with (
            build_test_store() as deletion_store,
            _wrapped_transactions(
                deletion_store,
                lambda tx: _PausedTransaction(
                    tx,
                    reached=reached,
                    release=release,
                    pause_on_write=1 if selected_backend() == "neo4j" else 2,
                ),
            ),
        ):
            deletion = asyncio.create_task(
                HistoryRetention(deletion_store, project, "agent").delete_task("doomed")
            )
            await asyncio.wait_for(reached.wait(), timeout=30)
            if selected_backend() == "neo4j":
                added_task = asyncio.create_task(
                    tasks.record_event(
                        "doomed",
                        EventKind.NOTE,
                        payload="DOOMED-PAYLOAD",
                        request_id="doomed-ev",
                    )
                )
                await asyncio.sleep(0.1)
                assert not added_task.done()
                release.set()
                try:
                    added = await asyncio.wait_for(added_task, timeout=30)
                except Exception as error:
                    added = error
            else:
                added = await asyncio.wait_for(
                    tasks.record_event(
                        "doomed",
                        EventKind.NOTE,
                        payload="DOOMED-PAYLOAD",
                        request_id="doomed-ev",
                    ),
                    timeout=30,
                )
                release.set()
            result = await asyncio.wait_for(deletion, timeout=30)

        replayed = await asyncio.wait_for(
            tasks.record_event(
                "doomed",
                EventKind.NOTE,
                payload="DOOMED-PAYLOAD",
                request_id="doomed-ev",
            ),
            timeout=30,
        )
        rows = await store.execute_read(
            "MATCH (r:HistoryRequest {project_id: $project_id}) "
            "RETURN r.result_json AS result_json",
            {"project_id": project},
        )

        assert result.recorded
        if selected_backend() == "neo4j":
            # The append waits on the task lock and then finds the node deleted.
            assert "EntityNotFound" in str(added)
        else:
            if isinstance(added, Exception):
                raise added
            assert added.recorded
        assert not replayed.recorded
        assert replayed.error == WriteErrorCode.TASK_NOT_FOUND
        assert all("DOOMED-PAYLOAD" not in (row["result_json"] or "") for row in rows)

    @pytest.mark.neo4j_only
    async def test_approved_delete_spares_a_task_recreated_mid_delete(
        self, store: GraphStore, project
    ):
        """A delete approved for one task never removes its same-named successor."""
        tasks = ConversationHistory(store, project_id=project, agent_id="agent")
        await tasks.create_task("swapped", "approved work")
        approved = await tasks.get_task("swapped")
        reached = asyncio.Event()
        release = asyncio.Event()

        async with (
            build_test_store() as deletion_store,
            _wrapped_transactions(
                deletion_store,
                lambda tx: _PausedTransaction(tx, reached=reached, release=release),
            ),
        ):
            deletion = asyncio.create_task(
                HistoryRetention(deletion_store, project, "agent").delete_task(
                    "swapped",
                    expected_task_id=approved.task_id,
                    expected_created_at=approved.created_at,
                )
            )
            await asyncio.wait_for(reached.wait(), timeout=30)
            await HistoryRetention(store, project, "agent").delete_task("swapped")
            await tasks.create_task("swapped", "approved work")
            release.set()
            result = await asyncio.wait_for(deletion, timeout=30)

        after = await tasks.get_task("swapped")

        assert not result.recorded
        assert result.error is RetentionErrorCode.REVISION_CHANGED
        assert after.found
