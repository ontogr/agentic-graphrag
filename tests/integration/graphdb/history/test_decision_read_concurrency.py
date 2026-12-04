"""Concurrent decision reads keep the ids every reader delivered to a task."""

import asyncio

from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory


async def test_parallel_decision_reads_keep_every_id(store: GraphStore, project: str):
    """Concurrent readers merge their ids instead of overwriting each other."""
    history = ConversationHistory(store, project_id=project, agent_id="agent")
    await history.create_task("reader", "Read earlier work")
    assert await history.record_decision_reads("reader", ["seed"])

    ids = [f"decision-{index}" for index in range(24)]
    recorded = await asyncio.gather(
        *(history.record_decision_reads("reader", [value]) for value in ids)
    )

    assert all(recorded)
    rows = await store.execute_read(
        "MATCH (t:HistoryTask {_agrag_history_record: true, project_id: $project_id, "
        "name: 'reader'}) RETURN t.read_decision_ids AS ids",
        {"project_id": project},
    )
    assert set(rows[0]["ids"]) == {"seed", *ids}


async def test_reports_unrecorded_read_for_task_without_decision_id_list(
    store: GraphStore, project: str
):
    """A task created before decision reads were tracked reports nothing saved."""
    history = ConversationHistory(store, project_id=project, agent_id="agent")
    await history.create_task("legacy", "Read earlier work")
    await store.execute_write(
        "MATCH (t:HistoryTask {_agrag_history_record: true, project_id: $project_id, "
        "name: 'legacy'}) REMOVE t.read_decision_ids",
        {"project_id": project},
    )

    recorded = await history.record_decision_reads("legacy", ["decision-1"])

    assert recorded is False
    rows = await store.execute_read(
        "MATCH (t:HistoryTask {_agrag_history_record: true, project_id: $project_id, "
        "name: 'legacy'}) RETURN t.read_decision_ids AS ids",
        {"project_id": project},
    )
    assert rows[0]["ids"] is None
