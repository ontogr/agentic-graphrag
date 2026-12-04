"""Integration tests for document scope leaks in history reads and retries."""

import asyncio

import pytest

from agrag.common.data_models.decision import EventSupportInput
from agrag.common.data_models.task import (
    EventKind,
    StepResultBasis,
    StepState,
)
from agrag.common.data_models.write_result import WriteErrorCode
from agrag.decisions import DecisionTraces
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory
from agrag.history import tasks as tasks_module


class TestScopeLeaks:
    """Narrow scopes never receive content or metadata from hidden tasks."""

    @pytest.mark.parametrize("read", ["list_events", "fetch_event"])
    async def test_private_event_written_after_visibility_check_is_not_returned(
        self,
        store: GraphStore,
        project: str,
        documents,
        monkeypatch: pytest.MonkeyPatch,
        read: str,
    ) -> None:
        """A private event committed between the two reads stays hidden."""
        wide = ConversationHistory(
            store,
            project_id=project,
            agent_id="wide",
            scope=frozenset({documents.keep, documents.harbor}),
        )
        narrow = ConversationHistory(
            store,
            project_id=project,
            agent_id="narrow",
            scope=frozenset({documents.keep}),
        )
        await wide.create_task("shared", "Shared goal")
        original_read = store.execute_read
        inject = False

        async def read_then_write(query, parameters=None):
            nonlocal inject
            rows = await original_read(query, parameters)
            if inject:
                inject = False
                added = await wide.record_event(
                    "shared",
                    EventKind.MESSAGE,
                    payload="private harbor text",
                    read_document_keys=[documents.harbor],
                )
                assert added.recorded
            return rows

        monkeypatch.setattr(store, "execute_read", read_then_write)
        inject = True

        if read == "list_events":
            result = await narrow.list_events("shared")
            payloads = [event.payload for event in result.events]
        else:
            result = await narrow.fetch_event("shared", 1)
            payloads = [result.event.payload] if result.event is not None else []

        assert result.found is False
        assert payloads == []

    @pytest.mark.parametrize("read", ["list_steps", "get_task"])
    async def test_private_step_written_after_visibility_check_is_not_returned(
        self,
        store: GraphStore,
        project: str,
        documents,
        monkeypatch: pytest.MonkeyPatch,
        read: str,
    ) -> None:
        """A step of a task that turns private after the check stays hidden."""
        wide = ConversationHistory(
            store,
            project_id=project,
            agent_id="wide",
            scope=frozenset({documents.keep, documents.harbor}),
        )
        narrow = ConversationHistory(
            store,
            project_id=project,
            agent_id="narrow",
            scope=frozenset({documents.keep}),
        )
        await wide.create_task("shared", "Shared goal")
        original_read = store.execute_read
        inject = True

        async def read_then_write(query, parameters=None):
            nonlocal inject
            rows = await original_read(query, parameters)
            if inject:
                inject = False
                await wide.record_document_reads("shared", [documents.harbor])
                recorded = await wide.set_step(
                    "shared", "harbor review", StepState.IN_PROGRESS
                )
                assert recorded.recorded
            return rows

        monkeypatch.setattr(store, "execute_read", read_then_write)

        if read == "list_steps":
            result = await narrow.list_steps("shared", StepState.IN_PROGRESS)
            assert result.steps == []
        else:
            lookup = await narrow.get_task("shared")
            assert lookup.found is False
            assert lookup.view is None

    async def test_hidden_event_support_is_reported_unavailable(
        self, store: GraphStore, project: str, documents
    ) -> None:
        """A support whose task became private shows neither its task nor state."""
        wide = ConversationHistory(
            store,
            project_id=project,
            agent_id="wide",
            scope=frozenset({documents.keep, documents.harbor}),
        )
        narrow = ConversationHistory(
            store,
            project_id=project,
            agent_id="narrow",
            scope=frozenset({documents.keep}),
        )
        await wide.create_task("source", "Source goal")
        source = await wide.record_event("source", EventKind.MESSAGE, payload="text")
        await wide.create_task("shared", "Shared goal")
        result = await wide.record_event(
            "shared", EventKind.MESSAGE, payload="shared result"
        )
        assert source.event is not None
        if result.event is None:
            pytest.fail("Expected result.event to be present")
        recorded = await wide.set_step(
            "shared",
            "review",
            StepState.COMPLETED,
            result_event_sequence=result.event.sequence,
            result_basis=StepResultBasis.SUPPORTED,
            supports=[
                EventSupportInput(task_name="source", sequence=source.event.sequence)
            ],
        )
        assert recorded.recorded
        await wide.record_document_reads("source", [documents.harbor])

        page = await narrow.list_steps("shared", StepState.COMPLETED)

        assert [step.result_validity for step in page.steps] == ["unavailable"]
        assert [step.result_supports for step in page.steps] == [[]]

    async def test_create_task_does_not_return_a_hidden_existing_task(
        self, store: GraphStore, project: str, documents
    ) -> None:
        """A caller that cannot see a task cannot receive its stored metadata."""
        wide = ConversationHistory(
            store,
            project_id=project,
            agent_id="wide",
            scope=frozenset({documents.keep, documents.harbor}),
        )
        narrow = ConversationHistory(
            store,
            project_id=project,
            agent_id="narrow",
            scope=frozenset({documents.keep}),
        )
        await wide.create_task("private", "Secret goal")
        await wide.record_event(
            "private",
            EventKind.NOTE,
            payload="private text",
            read_document_keys=[documents.harbor],
        )

        result = await narrow.create_task("private", "Secret goal")

        assert result.recorded is False
        assert result.task is None
        assert result.error is WriteErrorCode.TASK_EXISTS

    async def test_reject_replay_does_not_return_a_hidden_decision(
        self, store: GraphStore, project: str, documents
    ) -> None:
        """A saved rejection replays only for a scope that can read the decision."""
        scope = frozenset({documents.keep, documents.harbor})
        tasks = ConversationHistory(
            store, project_id=project, agent_id="wide", scope=scope
        )
        wide = DecisionTraces(store, project_id=project, agent_id="wide", scope=scope)
        narrow = DecisionTraces(
            store,
            project_id=project,
            agent_id="narrow",
            scope=frozenset({documents.keep}),
        )
        await tasks.create_task("source", "Private goal")
        event = await tasks.record_event(
            "source",
            EventKind.NOTE,
            payload="source text",
            read_document_keys=[documents.harbor],
        )
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        recorded = await wide.record_decision(
            "source",
            "choice",
            "secret conclusion",
            "secret rationale",
            supports=[
                EventSupportInput(task_name="source", sequence=event.event.sequence)
            ],
        )
        if recorded.decision is None:
            pytest.fail("Expected recorded.decision to be present")
        first = await wide.reject_decision(
            recorded.decision.id, "withdrawn", request_id="reject-scope"
        )
        assert first.recorded is True

        replay = await narrow.reject_decision(
            recorded.decision.id, "withdrawn", request_id="reject-scope"
        )

        assert replay.recorded is False
        assert replay.error is WriteErrorCode.DECISION_NOT_FOUND
        assert (await narrow.get_decision(recorded.decision.id)).found is False

    async def test_event_replay_does_not_return_a_hidden_payload(
        self, store: GraphStore, project: str, documents
    ) -> None:
        """A saved event result replays only for a scope that can read its task."""
        wide = ConversationHistory(
            store,
            project_id=project,
            agent_id="wide",
            scope=frozenset({documents.keep, documents.harbor}),
        )
        narrow = ConversationHistory(
            store,
            project_id=project,
            agent_id="narrow",
            scope=frozenset({documents.keep}),
        )
        await wide.create_task("source", "Private goal")
        first = await wide.record_event(
            "source",
            EventKind.NOTE,
            payload="private text",
            read_document_keys=[documents.harbor],
            request_id="event-scope",
        )
        assert first.recorded is True

        replay = await narrow.record_event(
            "source", EventKind.NOTE, payload="private text", request_id="event-scope"
        )

        assert replay.recorded is False
        assert replay.error is WriteErrorCode.TASK_NOT_FOUND

    @pytest.mark.neo4j_only
    async def test_concurrent_read_key_updates_keep_both_documents(
        self,
        store: GraphStore,
        project: str,
        documents,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A delayed read-key write cannot erase a key added while it ran.

        Neo4j lets the read and the write interleave with another writer.
        FalkorDB serializes graph writes, so only Neo4j exposes the race.
        """
        first = ConversationHistory(store, project_id=project, agent_id="first")
        second = ConversationHistory(store, project_id=project, agent_id="second")
        await first.create_task("shared", "Shared goal")
        original_query = tasks_module.union_task_read_keys_query
        delayed_query = original_query().replace(
            "SET t.read_document_keys = keys",
            "UNWIND range(1, 200000) AS i WITH t, keys SET t.read_document_keys = keys",
        )
        started = asyncio.Event()
        run_in_transaction = store.run_in_transaction

        async def run_with_signal(work):
            async def signal_query(transaction):
                execute_write = transaction.execute_write

                async def execute_and_signal(query, parameters=None):
                    if "range(1, 200000)" in query:
                        started.set()
                    return await execute_write(query, parameters)

                monkeypatch.setattr(transaction, "execute_write", execute_and_signal)
                return await work(transaction)

            return await run_in_transaction(signal_query)

        monkeypatch.setattr(store, "run_in_transaction", run_with_signal)
        monkeypatch.setattr(
            tasks_module,
            "union_task_read_keys_query",
            lambda: delayed_query,
        )
        delayed = asyncio.create_task(
            first.record_document_reads("shared", [documents.harbor])
        )
        await asyncio.wait_for(started.wait(), timeout=60)
        monkeypatch.setattr(tasks_module, "union_task_read_keys_query", original_query)

        assert await second.record_document_reads("shared", [documents.keep]) is True
        assert await delayed is True

        rows = await store.execute_read(
            "MATCH (t:HistoryTask {_agrag_history_record: true, name: $name}) "
            "RETURN t.read_document_keys AS keys",
            {"name": "shared"},
        )
        assert set(rows[0]["keys"]) == {documents.harbor, documents.keep}
