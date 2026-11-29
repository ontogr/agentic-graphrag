"""Integration tests for document scope leaks in history reads and retries."""

import pytest

from agrag.common.data_models.task import EventKind
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory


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
