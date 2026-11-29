"""Integration tests for document scope leaks in history reads and retries."""

import asyncio

import pytest

from agrag.common.data_models.task import EventKind, WriteErrorCode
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
            first.record_read_keys("shared", [documents.harbor])
        )
        await asyncio.wait_for(started.wait(), timeout=60)
        monkeypatch.setattr(tasks_module, "union_task_read_keys_query", original_query)

        assert await second.record_read_keys("shared", [documents.keep]) is True
        assert await delayed is True

        rows = await store.execute_read(
            "MATCH (t:Task {_agrag_history_record: true, name: $name}) "
            "RETURN t.read_document_keys AS keys",
            {"name": "shared"},
        )
        assert set(rows[0]["keys"]) == {documents.harbor, documents.keep}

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
