"""Integration tests for steps and the bounded resume view of a task.

The resume view must read the same from a new ConversationHistory object on the same
database, which stands in for a fresh process. It must never include event
bodies.
"""

import pytest

from agrag.common.data_models.decision import DocumentSupport, DocumentSupportInput
from agrag.common.data_models.task import (
    EventKind,
    StepKind,
    StepResultBasis,
    StepResultValidity,
    StepState,
)
from agrag.common.data_models.write_result import WriteErrorCode
from agrag.evidence import fetch_evidence
from agrag.graphdb.base import GraphStore
from agrag.history import ConversationHistory
from tests.integration.graphdb.history.conftest import DocumentEnv
from tests.integration.retrieval.evidence._corpus import (
    KEEP_TEXT,
    make_document,
    span_evidence_id,
)


class TestTaskView:
    """The resume view keeps every step state and bounds its size."""

    async def test_source_activation_invalidates_completed_result(
        self, store: GraphStore, project: str, documents: DocumentEnv
    ) -> None:
        """Unrelated updates preserve reuse; a new cited activation requires review."""
        history = ConversationHistory(store, project_id=project, agent_id="agent-a")
        await history.create_task("source-result", "Analyze a policy")
        event = await history.record_event(
            "source-result", EventKind.NOTE, payload="Policy analysis"
        )
        evidence_id = span_evidence_id(documents.keep, KEEP_TEXT, 0, 60)
        fetched = await fetch_evidence(
            store, [evidence_id], scope=frozenset({documents.keep})
        )
        if event.event is None:
            pytest.fail("Expected event.event to be present")
        recorded = await history.set_step(
            "source-result",
            "analyze",
            StepState.COMPLETED,
            result_event_sequence=event.event.sequence,
            result_basis=StepResultBasis.SUPPORTED,
            supports=[DocumentSupportInput(evidence_id=evidence_id)],
            fetched_evidence=fetched.outcomes,
        )
        assert recorded.recorded is True
        first = await history.list_steps("source-result", StepState.COMPLETED)
        assert first.steps[0].result_validity is StepResultValidity.REUSABLE
        await documents.graph.add(
            documents=[make_document(documents.harbor, "Unrelated replacement text.")]
        )
        unaffected = await history.list_steps("source-result", StepState.COMPLETED)
        assert unaffected.steps[0].result_validity is StepResultValidity.REUSABLE
        await documents.graph.add(
            documents=[
                make_document(documents.keep, KEEP_TEXT + "\nNew policy qualification.")
            ]
        )
        changed = await history.list_steps("source-result", StepState.COMPLETED)
        assert changed.steps[0].state is StepState.COMPLETED
        assert changed.steps[0].result_validity is StepResultValidity.NEEDS_REVIEW
        [support] = changed.steps[0].result_supports
        if not isinstance(support, DocumentSupport):
            pytest.fail("The completed step must retain its document support")
        assert support.evidence_id == evidence_id

    async def test_keeps_all_five_step_states_for_a_new_instance(
        self, store: GraphStore, project: str
    ) -> None:
        """A new ConversationHistory reads state and result references."""
        history = ConversationHistory(store, project_id=project, agent_id="agent-a")
        await history.create_task("audit", "Audit the vendor list")
        await history.record_event(
            "audit", EventKind.TOOL_RESULT, tool_name="fetch", payload="vendor rows"
        )
        await history.set_step(
            "audit", "fetch vendors", StepState.COMPLETED, result_event_sequence=1
        )
        await history.set_step("audit", "match names", StepState.IN_PROGRESS)
        await history.set_step("audit", "check tax ids", StepState.FAILED)
        await history.set_step("audit", "confirm address", StepState.UNKNOWN)
        await history.set_step("audit", "send letters", StepState.NOT_STARTED)

        fresh = ConversationHistory(store, project_id=project, agent_id="agent-b")
        lookup = await fresh.get_task("audit")

        assert lookup.found is True
        if lookup.view is None:
            pytest.fail("Expected lookup.view to be present")
        view = lookup.view
        assert view.goal == "Audit the vendor list"
        assert view.last_event_sequence == 1
        assert view.step_counts == dict.fromkeys(StepState, 1)
        assert [s.name for s in view.steps[StepState.COMPLETED]] == ["fetch vendors"]
        assert view.steps[StepState.COMPLETED][0].result_event_sequence == 1
        assert [s.name for s in view.steps[StepState.UNKNOWN]] == ["confirm address"]
        assert {
            step.name
            for state, group in view.steps.items()
            if state != StepState.COMPLETED
            for step in group
        } == {"match names", "check tax ids", "confirm address", "send letters"}
        assert view.steps_truncated is False
        page = await fresh.list_events("audit", after_sequence=0, limit=1)
        assert page.events[0].kind == EventKind.TOOL_RESULT
        assert page.events[0].payload == "vendor rows"

    async def test_caps_sixty_steps_and_repeats_the_same_view(
        self, store: GraphStore, project: str
    ) -> None:
        """Sixty steps show at most fifty, report full counts, and read identically."""
        history = ConversationHistory(store, project_id=project, agent_id="agent-a")
        await history.create_task("bulk", "Process sixty items")
        result_event = await history.record_event(
            "bulk", EventKind.NOTE, payload="work finished"
        )
        for index in range(10):
            await history.set_step(
                "bulk", f"open-{index:02d}", StepState.IN_PROGRESS, kind=StepKind.READ
            )
        for index in range(50):
            if result_event.event is None:
                pytest.fail("Expected result_event.event to be present")
            await history.set_step(
                "bulk",
                f"done-{index:02d}",
                StepState.COMPLETED,
                result_event_sequence=result_event.event.sequence,
            )

        fresh = ConversationHistory(store, project_id=project, agent_id="agent-b")
        first = await fresh.get_task("bulk")
        second = await fresh.get_task("bulk")

        if first.view is None:
            pytest.fail("Expected first.view to be present")
        assert first.view == second.view
        view = first.view
        shown = [step for group in view.steps.values() for step in group]
        assert len(shown) == 50
        assert view.steps_truncated is True
        assert view.step_counts[StepState.IN_PROGRESS] == 10
        assert view.step_counts[StepState.COMPLETED] == 50
        assert sum(view.step_counts.values()) == 60
        assert all(
            step.name.startswith("open-") for step in view.steps[StepState.IN_PROGRESS]
        )

    async def test_view_holds_no_event_bodies(
        self, store: GraphStore, project: str
    ) -> None:
        """The resume view never carries the text of an event."""
        history = ConversationHistory(store, project_id=project, agent_id="agent-a")
        await history.create_task("private", "Keep bodies out of the view")
        await history.record_event(
            "private", EventKind.MESSAGE, payload="BODY-SENTINEL-7f3a"
        )

        lookup = await history.get_task("private")

        if lookup.view is None:
            pytest.fail("Expected lookup.view to be present")
        assert "BODY-SENTINEL-7f3a" not in lookup.view.model_dump_json()

    async def test_unknown_task_gives_a_not_found_result(
        self, store: GraphStore, project: str
    ) -> None:
        """Reading a task that does not exist returns found false and no view."""
        history = ConversationHistory(store, project_id=project, agent_id="agent-a")

        lookup = await history.get_task("never created")

        assert lookup.found is False
        assert lookup.view is None

    async def test_lists_steps_in_bounded_pages_with_a_name_cursor(
        self, store: GraphStore, project: str
    ) -> None:
        """A page exposes the next step name without loading later steps."""
        history = ConversationHistory(store, project_id=project, agent_id="agent-a")
        await history.create_task("paged", "Read steps a page at a time")
        result_event = await history.record_event(
            "paged", EventKind.NOTE, payload="work finished"
        )
        for name in ("step-a", "step-b", "step-c"):
            if result_event.event is None:
                pytest.fail("Expected result_event.event to be present")
            await history.set_step(
                "paged",
                name,
                StepState.COMPLETED,
                result_event_sequence=result_event.event.sequence,
            )

        first = await history.list_steps("paged", StepState.COMPLETED, limit=2)
        second = await history.list_steps(
            "paged",
            StepState.COMPLETED,
            after_name=first.next_after_name,
            limit=2,
        )

        assert [step.name for step in first.steps] == ["step-a", "step-b"]
        assert first.truncated is True
        assert first.next_after_name == "step-b"
        assert [step.name for step in second.steps] == ["step-c"]
        assert second.truncated is False

    async def test_independent_completed_result_remains_reusable_after_other_event(
        self, store: GraphStore, project: str
    ) -> None:
        """Independent outputs do not depend on later unrelated task events."""
        history = ConversationHistory(store, project_id=project, agent_id="agent-a")
        await history.create_task("independent", "Keep independent work reusable")
        await history.record_event("independent", EventKind.NOTE, payload="result")
        await history.set_step(
            "independent",
            "calculate",
            StepState.COMPLETED,
            result_event_sequence=1,
            result_basis=StepResultBasis.INDEPENDENT,
        )
        await history.record_event("independent", EventKind.NOTE, payload="unrelated")

        page = await history.list_steps("independent", StepState.COMPLETED)

        assert page.steps[0].result_validity is StepResultValidity.REUSABLE

    async def test_supported_result_without_support_references_is_not_reusable(
        self, store: GraphStore, project: str
    ) -> None:
        """A supported result with no provenance cannot be reused."""
        history = ConversationHistory(store, project_id=project, agent_id="agent-a")
        await history.create_task("unsupported", "Do not trust missing provenance")
        await history.record_event("unsupported", EventKind.NOTE, payload="result")
        result = await history.set_step(
            "unsupported",
            "analyze",
            StepState.COMPLETED,
            result_event_sequence=1,
            result_basis=StepResultBasis.SUPPORTED,
        )

        assert result.recorded is False
        if result.error is None:
            pytest.fail("Expected result.error to be present")
        assert result.error.value == "support_required"

    async def test_completed_step_needs_a_result_event(
        self, store: GraphStore, project: str
    ) -> None:
        """A completed step without a result event is refused and not stored."""
        history = ConversationHistory(store, project_id=project, agent_id="agent-a")
        await history.create_task("no-result", "Record only finished work")

        result = await history.set_step("no-result", "done", StepState.COMPLETED)
        page = await history.list_steps("no-result", StepState.COMPLETED)

        assert result.recorded is False
        assert result.error is WriteErrorCode.RESULT_REQUIRED
        assert page.steps == []
