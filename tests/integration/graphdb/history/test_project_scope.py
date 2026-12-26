"""Integration tests that task history stays inside one project.

A task created under one project must be invisible to another project, even
when the other project uses the same task name.
"""

import pytest

from agrag.common.data_models.task import EventKind, StepState
from agrag.common.data_models.write_result import WriteErrorCode
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory


class TestProjectScope:
    """Reads and writes from another project never reach a task."""

    async def test_task_of_another_project_is_not_found_or_writable(
        self,
        store: GraphStore,
        project: str,
        other_project: str,
    ) -> None:
        """Exact-name reads and writes from project B do not touch project A."""
        owner = ConversationHistory(store, project_id=project, agent_id="agent-a")
        await owner.create_task("shared name", "Goal A")
        await owner.record_event("shared name", EventKind.NOTE, payload="from A")
        outsider = ConversationHistory(
            store, project_id=other_project, agent_id="agent-b"
        )

        lookup = await outsider.get_task("shared name")
        page = await outsider.list_events("shared name")
        event = await outsider.record_event(
            "shared name", EventKind.NOTE, payload="from B"
        )
        step = await outsider.set_step("shared name", "step", StepState.COMPLETED)

        assert lookup.found is False
        assert lookup.view is None
        assert page.found is False
        assert page.events == []
        assert event.recorded is False
        assert event.error == WriteErrorCode.TASK_NOT_FOUND
        assert step.recorded is False
        assert step.error == WriteErrorCode.TASK_NOT_FOUND

        owner_view = await owner.get_task("shared name")
        if owner_view.view is None:
            pytest.fail("Expected owner_view.view to be present")
        assert owner_view.view.goal == "Goal A"
        assert owner_view.view.last_event_sequence == 1
        assert owner_view.view.step_counts[StepState.COMPLETED] == 0

    async def test_same_name_in_another_project_is_a_separate_task(
        self,
        store: GraphStore,
        project: str,
        other_project: str,
    ) -> None:
        """Creating the same name in project B makes a separate task."""
        first = ConversationHistory(store, project_id=project, agent_id="agent-a")
        second = ConversationHistory(
            store, project_id=other_project, agent_id="agent-b"
        )
        created_a = await first.create_task("review", "Goal A")

        created_b = await second.create_task("review", "Goal B")

        if created_a.task is None:
            pytest.fail("Expected created_a.task to be present")
        if created_b.task is None:
            pytest.fail("Expected created_b.task to be present")
        assert created_b.task.id != created_a.task.id
        assert created_b.task.goal == "Goal B"
        lookup_a = await first.get_task("review")
        if lookup_a.view is None:
            pytest.fail("Expected lookup_a.view to be present")
        assert lookup_a.view.goal == "Goal A"
