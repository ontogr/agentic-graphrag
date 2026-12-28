"""Tools for conversation history and decisions of the evidence agent."""

import json
from collections.abc import Sequence
from uuid import UUID

from langchain_core.tools import BaseTool, tool

from agrag.agents.middleware import RunState, record_event_or_flag
from agrag.common.data_models.decision import (
    DecisionSupportInput,
    DocumentSupportInput,
    EventSupportInput,
    SupportInput,
)
from agrag.common.data_models.task import (
    EventKind,
    StepKind,
    StepResultBasis,
    StepState,
    TaskView,
)
from agrag.decisions import DecisionTraces
from agrag.history import ConversationHistory


_SUPPORT_REFUSAL_MESSAGES = {
    "support_not_fetched": "A decision support was not fetched in this session.",
    "support_not_current": "A decision support cites a superseded passage.",
    "support_needs_review": "A decision support needs review before it can be cited.",
    "support_decision_not_active": "A decision support is no longer active.",
    "support_decision_not_found": "A decision support could not be found.",
    "support_invalid": "A step result basis does not match its supports.",
}


def _refusal_message(error: str | None) -> str | None:
    """Return a model-facing message for a support refusal, or None."""
    if error is None:
        return None
    return _SUPPORT_REFUSAL_MESSAGES.get(error)


_READ_REFUSED = "This history could not be read safely. Read it again."


async def note_decision_read(
    run_state: RunState,
    history: ConversationHistory,
    task_name: str,
    decision_ids: Sequence[str],
) -> None:
    """Record delivered decision ids on the run and on its task."""
    new_ids = [
        str(item) for item in decision_ids if str(item) not in run_state.decisions_read
    ]
    if not new_ids:
        return
    run_state.decisions_read.extend(new_ids)
    try:
        saved = await history.record_decision_reads(task_name, new_ids)
    except Exception as exc:  # noqa: BLE001 - a store error must flag the run
        run_state.fail_recording(f"decision reads: {exc!r}")
        return
    if not saved:
        run_state.fail_recording(f"decision reads for {task_name}: not saved")


async def _note_source_reads(
    run_state: RunState,
    history: ConversationHistory,
    task_name: str,
    supports: Sequence[SupportInput],
) -> bool:
    """Give the task the document scope of history content it received.

    Returns:
        False when the scope was not recorded, so the content must be withheld.
    """
    if not supports:
        return True
    try:
        return await history.record_source_reads(task_name, supports)
    except Exception as exc:  # noqa: BLE001 - a store error must flag the run
        run_state.fail_recording(f"source reads: {exc!r}")
        return False


async def note_conflict_reads(
    run_state: RunState,
    history: ConversationHistory,
    task_name: str,
    view: TaskView,
) -> bool:
    """Give the task the document scope of the conflicts that its view shows.

    Returns:
        False when the scope was not recorded, so the conflicts must be withheld.
    """
    return await _note_source_reads(
        run_state,
        history,
        task_name,
        [
            DecisionSupportInput(decision_id=str(decision.id))
            for group in view.conflicts
            for decision in group.decisions
        ],
    )


def make_core_tools(  # noqa: PLR0915
    *,
    run_state: RunState,
    task_name: str,
    history: ConversationHistory,
    decisions: DecisionTraces,
) -> list[BaseTool]:
    """Bind history and decision tools to one trusted task scope and run."""
    bound_task_name = task_name

    @tool
    async def get_task() -> str:
        """Read this task's bounded resume view."""
        lookup = await history.get_task(task_name)
        if lookup.view is not None:
            if not await note_conflict_reads(
                run_state, history, bound_task_name, lookup.view
            ):
                return _READ_REFUSED
            await note_decision_read(
                run_state, history, bound_task_name, lookup.view.decision_ids()
            )
        return lookup.model_dump_json()

    @tool
    async def set_step(  # noqa: PLR0917
        name: str,
        state: StepState,
        kind: StepKind = StepKind.OTHER,
        result: str | None = None,
        result_basis: StepResultBasis = StepResultBasis.UNKNOWN,
        supports: list[SupportInput] | None = None,
    ) -> str:
        """Record task-step progress and the text for a completed step.

        A completed step requires result text that fits the event payload limit.
        Later runs reuse that result instead of repeating the completed work.
        """
        result_event_sequence = None
        if state is StepState.COMPLETED:
            if not result:
                return "A completed step needs its result text."
            event = await record_event_or_flag(
                history,
                task_name,
                run_state,
                EventKind.NOTE,
                tool_name=f"step:{name}",
                payload=result,
            )
            if event is None:
                raise RuntimeError(
                    "Step result could not be recorded; step is unresolved."
                )
            if event.truncated:
                raise RuntimeError("Step result was truncated; step is unresolved.")
            result_event_sequence = event.sequence
        try:
            outcome = await history.set_step(
                task_name,
                name,
                state,
                kind=kind,
                result_event_sequence=result_event_sequence,
                result_basis=result_basis,
                supports=supports or [],
                fetched_evidence=list(run_state.fetches.values()),
            )
        except Exception as exc:
            run_state.fail_recording(f"set_step {name}: {exc!r}")
            raise RuntimeError(f"Step {name!r} could not be recorded.") from exc
        if not outcome.recorded:
            message = _refusal_message(outcome.error.value if outcome.error else None)
            if message is not None:
                return message
            run_state.fail_recording(f"set_step {name}: {outcome.error}")
            raise RuntimeError(f"Step {name!r} could not be recorded: {outcome.error}.")
        if state is StepState.IN_PROGRESS:
            run_state.open_steps[name] = kind
        else:
            run_state.open_steps.pop(name, None)
        return outcome.model_dump_json()

    @tool
    async def record_decision(  # noqa: PLR0917
        choice_key: str,
        conclusion: str,
        rationale: str,
        supports: list[SupportInput],
        assumptions: list[str] | None = None,
        open_questions: list[str] | None = None,
    ) -> str:
        """Record a decision with typed source and decision supports."""
        fetched = list(run_state.fetches.values())
        result = await decisions.record_decision(
            task_name,
            choice_key,
            conclusion,
            rationale,
            supports=supports,
            fetched_evidence=fetched,
            consulted=list(run_state.consulted.values()),
            assumptions=assumptions or [],
            open_questions=open_questions or [],
        )
        if not result.recorded:
            message = _refusal_message(result.error.value if result.error else None)
            if message is not None:
                return message
            run_state.fail_recording(f"record_decision: {result.error}")
        return result.model_dump_json()

    @tool
    async def supersede_decision(  # noqa: PLR0917
        decision_id: str,
        conclusion: str,
        rationale: str,
        reason: str,
        supports: list[SupportInput],
        assumptions: list[str] | None = None,
        open_questions: list[str] | None = None,
    ) -> str:
        """Replace a decision with a supported conclusion."""
        fetched = list(run_state.fetches.values())
        try:
            old_id = UUID(decision_id)
        except ValueError:
            return "decision_id must be the id of an existing decision."
        result = await decisions.supersede_decision(
            old_id,
            conclusion,
            rationale,
            reason=reason,
            supports=supports,
            fetched_evidence=fetched,
            consulted=list(run_state.consulted.values()),
            assumptions=assumptions or [],
            open_questions=open_questions or [],
        )
        if not result.recorded:
            message = _refusal_message(result.error.value if result.error else None)
            if message is not None:
                return message
            run_state.fail_recording(f"supersede_decision: {result.error}")
        return result.model_dump_json()

    @tool
    async def search_decisions(query: str, limit: int = 20) -> str:
        """Find current decisions in this project that can serve as precedents.

        Excludes decisions that need review or have non-current supports. Use
        list_decisions_for_review to inspect this task's pending decisions.
        """
        if not 1 <= limit <= 20:
            return "Limit must be between 1 and 20."
        found = await decisions.search_decisions(query, limit=limit)
        usable = [
            hit.model_dump(mode="json")
            for hit in found
            if hit.decision.review_state.value == "clear"
            and all(support.current for support in hit.decision.supports)
        ]
        if not await _note_source_reads(
            run_state,
            history,
            bound_task_name,
            [
                DecisionSupportInput(decision_id=str(item["decision"]["id"]))
                for item in usable
            ],
        ):
            return _READ_REFUSED
        await note_decision_read(
            run_state,
            history,
            bound_task_name,
            [str(hit["decision"]["id"]) for hit in usable],
        )
        return json.dumps(usable)

    @tool
    async def fetch_event(task_name: str, sequence: int) -> str:
        """Read one event by its task name and sequence number."""
        lookup = await history.fetch_event(task_name, sequence)
        if lookup.event is not None and not await _note_source_reads(
            run_state,
            history,
            bound_task_name,
            [EventSupportInput(task_name=task_name, sequence=sequence)],
        ):
            return _READ_REFUSED
        return lookup.model_dump_json()

    @tool
    async def list_events(
        task_name: str, after_sequence: int | None = None, limit: int = 50
    ) -> str:
        """Read one bounded page of task events."""
        if not 1 <= limit <= 50:
            return "Limit must be between 1 and 50."
        page = await history.list_events(
            task_name, after_sequence=after_sequence, limit=limit
        )
        # One event stands for its task, whose document list covers them all.
        if not await _note_source_reads(
            run_state,
            history,
            bound_task_name,
            [
                EventSupportInput(task_name=task_name, sequence=event.sequence)
                for event in page.events[:1]
            ],
        ):
            return _READ_REFUSED
        return page.model_dump_json()

    @tool
    async def list_steps(
        state: StepState, after_name: str | None = None, limit: int = 50
    ) -> str:
        """Read one bounded page of steps in a task state."""
        if not 1 <= limit <= 50:
            return "Limit must be between 1 and 50."
        page = await history.list_steps(
            task_name, state, after_name=after_name, limit=limit
        )
        return page.model_dump_json()

    @tool
    async def get_decision(decision_id: str) -> str:
        """Read a decision by its id, including its typed supports."""
        try:
            parsed_id = UUID(decision_id)
        except ValueError:
            return "decision_id must be a UUID."
        lookup = await decisions.get_decision(parsed_id)
        if lookup.decision is not None:
            if not await _note_source_reads(
                run_state,
                history,
                bound_task_name,
                [DecisionSupportInput(decision_id=str(parsed_id))],
            ):
                return _READ_REFUSED
            await note_decision_read(
                run_state, history, bound_task_name, [str(lookup.decision.id)]
            )
        return lookup.model_dump_json()

    @tool
    async def list_support_history(
        decision_id: str, after_ordinal: int | None = None, limit: int = 20
    ) -> str:
        """Read one bounded page of a decision's original and refreshed supports."""
        if not 1 <= limit <= 50:
            return "Limit must be between 1 and 50."
        try:
            parsed_id = UUID(decision_id)
        except ValueError:
            return "decision_id must be a UUID."
        page = await decisions.list_support_history(
            parsed_id, after_ordinal=after_ordinal, limit=limit
        )
        if page.supports and not await _note_source_reads(
            run_state,
            history,
            bound_task_name,
            [DecisionSupportInput(decision_id=str(parsed_id))],
        ):
            return _READ_REFUSED
        return page.model_dump_json()

    @tool
    async def list_decisions(include_history: bool = True) -> str:
        """List task decisions, including superseded history by default."""
        page = await decisions.list_decisions(
            task_name, include_history=include_history
        )
        if page.found:
            await note_decision_read(
                run_state,
                history,
                bound_task_name,
                [str(decision.id) for decision in page.page.decisions],
            )
        return page.model_dump_json()

    @tool
    async def list_decisions_for_review(limit: int = 20) -> str:
        """List decisions flagged for review without treating them as false."""
        if not 1 <= limit <= 50:
            return "Limit must be between 1 and 50."
        page = await decisions.list_decisions_for_review(
            task_name=task_name, limit=limit
        )
        await note_decision_read(
            run_state,
            history,
            bound_task_name,
            [str(decision.id) for decision in page.decisions],
        )
        return page.model_dump_json()

    @tool
    async def reaffirm_decision(
        decision_id: str,
        evidence_ids: list[str],
        reason: str = "Reaffirmed after current evidence review.",
    ) -> str:
        """Reaffirm a reviewed decision using current fetched documents."""
        try:
            parsed_id = UUID(decision_id)
        except ValueError:
            return "decision_id must be a UUID."
        supports = [DocumentSupportInput(evidence_id=item) for item in evidence_ids]
        fetched = [
            run_state.fetches[item]
            for item in evidence_ids
            if item in run_state.fetches
        ]
        outcome = await decisions.reaffirm_decision(
            parsed_id,
            supports,
            fetched_evidence=fetched,
            reason=reason,
        )
        if not outcome.recorded:
            message = _refusal_message(outcome.error.value if outcome.error else None)
            if message is not None:
                return message
            run_state.fail_recording(f"reaffirm_decision: {outcome.error}")
        return outcome.model_dump_json()

    @tool
    async def continue_decision_review(limit: int = 20) -> str:
        """Advance queued decision-review propagation by a bounded amount."""
        if not 0 <= limit <= 50:
            return "Limit must be between 0 and 50."
        processed = await decisions.continue_decision_review(limit=limit)
        return json.dumps({"processed": processed})

    return [
        get_task,
        set_step,
        record_decision,
        supersede_decision,
        search_decisions,
        fetch_event,
        list_events,
        list_steps,
        get_decision,
        list_support_history,
        list_decisions,
        list_decisions_for_review,
        reaffirm_decision,
        continue_decision_review,
    ]
