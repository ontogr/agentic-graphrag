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
        "MATCH (t:Task {_agrag_history_record: true, project_id: $project_id, "
        "name: 'reader'}) RETURN t.read_decision_ids AS ids",
        {"project_id": project},
    )
    assert set(rows[0]["ids"]) == {"seed", *ids}
