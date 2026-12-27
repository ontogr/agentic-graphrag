"""Register bounded task and decision tools on the local MCP server."""

import json
from collections.abc import Callable, Sequence
from typing import Annotated, Any
from uuid import UUID

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Elicit, Resolve
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from agrag.common.data_models.decision import (
    DecisionSupportInput,
    DocumentSupportInput,
    EventSupportInput,
    ReaffirmDecisionResult,
    RecordDecisionResult,
    RejectDecisionResult,
    SupportInput,
)
from agrag.common.data_models.evidence import FetchOutcome
from agrag.common.data_models.retention import RetentionResult
from agrag.common.data_models.task import (
    CreateTaskResult,
    EventKind,
    RecordEventResult,
    SetStepResult,
    StepKind,
    StepResultBasis,
    StepState,
    TaskLookup,
)
from agrag.decisions import decision_revision
from agrag.graphdb.base import GraphStore
from agrag.history.retention import event_revision
from agrag.mcp_server.confirm import (
    ConfirmAction,
    ConfirmationResult,
    DestructiveOutcome,
    PreviewOnly,
    gate_confirmation,
    run_destructive,
)
from agrag.mcp_server.results import bounded_result
from agrag.mcp_server.sessions import SessionRegistry, SessionState
from agrag.mcp_server.settings import McpServerSettings


_WRITE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_DESTRUCTIVE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=False,
)


def _require_writable(settings: McpServerSettings) -> None:
    """Refuse a mutation when the server is configured read-only."""
    if settings.read_only:
        raise ToolError("the server is read-only")


def _session_supports(state: SessionState) -> list[SupportInput]:
    """Return the events and decisions whose documents the session read."""
    return [
        *(
            EventSupportInput(task_name=task_name, sequence=sequence)
            for task_name, sequence in sorted(state.read_event_refs)
        ),
        *(
            DecisionSupportInput(decision_id=decision_id)
            for decision_id in sorted(state.read_source_decision_ids)
        ),
    ]


async def _record_session_reads(state: SessionState, task_name: str) -> None:
    """Record the documents and decisions that the session read on a task.

    The scope of a reader then sees the task only where it can see everything the
    task read. The documents behind the events and decisions that the session read
    are recorded too. A store failure raises, so the write does not go on without
    them. A missing or hidden task is left to the write, which reports it.
    """
    await state.history.record_document_reads(
        task_name, sorted(state.read_document_keys)
    )
    await state.history.record_decision_reads(
        task_name, sorted(state.read_decision_ids)
    )
    await state.history.record_source_reads(task_name, _session_supports(state))


async def _record_decision_task_reads(state: SessionState, decision_id: UUID) -> None:
    """Record the session reads on the task that holds a decision, if it is visible."""
    lookup = await state.decisions.get_decision(decision_id)
    if lookup.decision is not None:
        await _record_session_reads(state, lookup.decision.task_name)


def register_write_tools(  # noqa: PLR0915
    server: MCPServer,
    store: GraphStore,
    sessions: SessionRegistry,
    *,
    fetched_evidence_for: Callable[[Context[Any, Any]], Sequence[FetchOutcome]],
    consulted_for: Callable[[Context[Any, Any]], Sequence[FetchOutcome]],
) -> None:
    """Register task and decision operations with each session's project identity.

    Args:
        server: MCP server that receives the tools.
        store: Graph store used by the history and decision services.
        sessions: Per-session project, author, access gates and limits.
        fetched_evidence_for: Returns complete evidence fetches from this
            server process, never from model-controlled arguments.
        consulted_for: Returns text-bearing evidence outcomes from this server
            process, including outcomes that are not citation-eligible.
    """

    @server.tool(
        name="agrag_create_task",
        annotations=_WRITE,
        description=(
            "Create a task or return its existing record. A name with another "
            "goal returns task_exists."
        ),
    )
    async def create_task(
        ctx: Context[Any, Any],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        goal: Annotated[str, Field(min_length=1, max_length=4000)],
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
    ) -> Annotated[CallToolResult, CreateTaskResult]:
        """Create a task in the configured project with a retry key."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)

        async def create() -> CreateTaskResult:
            return await state.history.create_task(
                task_name,
                goal,
                request_id=request_id,
                read_document_keys=sorted(state.read_document_keys),
                read_decision_ids=sorted(state.read_decision_ids),
                read_supports=_session_supports(state),
            )

        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            create(),
        )

    @server.tool(
        name="agrag_record_event",
        annotations=_WRITE,
        description=(
            "Append a bounded raw event. The payload hash covers the full "
            "supplied text."
        ),
    )
    async def record_event(  # noqa: PLR0917
        ctx: Context[Any, Any],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        kind: EventKind,
        payload: Annotated[str, Field(max_length=1_000_000)],
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
        role: Annotated[str | None, Field(max_length=100)] = None,
        tool_name: Annotated[str | None, Field(max_length=200)] = None,
    ) -> Annotated[CallToolResult, RecordEventResult]:
        """Append one message, tool call, tool result or note."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)

        async def record() -> RecordEventResult:
            await _record_session_reads(state, task_name)
            return await state.history.record_event(
                task_name,
                kind,
                role=role,
                tool_name=tool_name,
                payload=payload,
                request_id=request_id,
            )

        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            record(),
        )

    @server.tool(
        name="agrag_set_step",
        annotations=_WRITE,
        description="Create or update a named task step.",
    )
    async def set_step(  # noqa: PLR0917
        ctx: Context[Any, Any],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        name: Annotated[str, Field(min_length=1, max_length=200)],
        state: StepState,
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
        kind: StepKind = StepKind.OTHER,
        result_event_sequence: Annotated[int | None, Field(ge=1)] = None,
        result_basis: StepResultBasis = StepResultBasis.UNKNOWN,
        supports: Annotated[list[SupportInput] | None, Field(max_length=20)] = None,
    ) -> Annotated[CallToolResult, SetStepResult]:
        """Set a step state with its result basis and trusted source evidence."""
        session = sessions.state(ctx)
        settings = session.settings
        _require_writable(settings)
        fetched = list(fetched_evidence_for(ctx))

        async def set_the_step() -> SetStepResult:
            await _record_session_reads(session, task_name)
            return await session.history.set_step(
                task_name,
                name,
                state,
                kind=kind,
                result_event_sequence=result_event_sequence,
                result_basis=result_basis,
                supports=supports or (),
                fetched_evidence=fetched,
                request_id=request_id,
            )

        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            set_the_step(),
        )

    @server.tool(
        name="agrag_record_decision",
        annotations=_WRITE,
        description=(
            "Record a decision with explicit support references. Document "
            "evidence must have been fetched by this server session."
        ),
    )
    async def record_decision(  # noqa: PLR0917
        ctx: Context[Any, Any],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        choice_key: Annotated[str, Field(min_length=1, max_length=200)],
        conclusion: Annotated[str, Field(min_length=1, max_length=4000)],
        rationale: Annotated[str, Field(min_length=1, max_length=8000)],
        supports: Annotated[list[SupportInput], Field(min_length=1, max_length=20)],
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
        assumptions: Annotated[list[str], Field(max_length=20)],
        open_questions: Annotated[list[str], Field(max_length=20)],
    ) -> Annotated[CallToolResult, RecordDecisionResult]:
        """Record a supported decision with a safe retry key."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)
        fetched = list(fetched_evidence_for(ctx))
        consulted = list(consulted_for(ctx))

        async def record() -> RecordDecisionResult:
            await _record_session_reads(state, task_name)
            return await state.decisions.record_decision(
                task_name,
                choice_key,
                conclusion,
                rationale,
                supports=supports,
                fetched_evidence=fetched,
                consulted=consulted,
                assumptions=assumptions,
                open_questions=open_questions,
                request_id=request_id,
            )

        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            record(),
        )

    @server.tool(
        name="agrag_supersede_decision",
        annotations=_WRITE,
        description="Supersede a decision while preserving its history.",
    )
    async def supersede_decision(  # noqa: PLR0917
        ctx: Context[Any, Any],
        decision_id: UUID,
        conclusion: Annotated[str, Field(min_length=1, max_length=4000)],
        rationale: Annotated[str, Field(min_length=1, max_length=8000)],
        reason: Annotated[str, Field(min_length=1, max_length=4000)],
        supports: Annotated[list[SupportInput], Field(min_length=1, max_length=20)],
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
        assumptions: Annotated[list[str], Field(max_length=20)],
        open_questions: Annotated[list[str], Field(max_length=20)],
    ) -> Annotated[CallToolResult, RecordDecisionResult]:
        """Record a same-choice replacement with its reason and support."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)

        async def supersede() -> RecordDecisionResult:
            await _record_decision_task_reads(state, decision_id)
            return await state.decisions.supersede_decision(
                decision_id,
                conclusion,
                rationale,
                reason=reason,
                supports=supports,
                fetched_evidence=list(fetched_evidence_for(ctx)),
                consulted=list(consulted_for(ctx)),
                assumptions=assumptions,
                open_questions=open_questions,
                request_id=request_id,
            )

        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            supersede(),
        )

    @server.tool(
        name="agrag_reaffirm_decision",
        annotations=_WRITE,
        description=(
            "Reaffirm an active decision using current fetched document evidence."
        ),
    )
    async def reaffirm_decision(
        ctx: Context[Any, Any],
        decision_id: UUID,
        evidence_ids: Annotated[list[str], Field(min_length=1, max_length=20)],
        reason: Annotated[str, Field(min_length=1, max_length=4000)],
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
    ) -> Annotated[CallToolResult, ReaffirmDecisionResult]:
        """Reaffirm a decision with evidence fetched in this server session."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)
        supports = [DocumentSupportInput(evidence_id=item) for item in evidence_ids]

        async def reaffirm() -> ReaffirmDecisionResult:
            await _record_decision_task_reads(state, decision_id)
            return await state.decisions.reaffirm_decision(
                decision_id,
                supports,
                fetched_evidence=list(fetched_evidence_for(ctx)),
                reason=reason,
                request_id=request_id,
            )

        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            reaffirm(),
        )

    @server.tool(
        name="agrag_continue_decision_review",
        annotations=_WRITE,
        description="Continue bounded project-scoped decision review propagation.",
    )
    async def continue_decision_review(
        ctx: Context[Any, Any],
        limit: Annotated[int, Field(ge=1, le=100)] = 20,
    ) -> Annotated[CallToolResult, int]:
        """Process at most the requested number of queued review units."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)
        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            state.decisions.continue_decision_review(limit=limit),
        )

    async def decision_rejection_preview(
        ctx: Context[Any, Any], decision_id: UUID, reason: str
    ) -> tuple[str, str]:
        """Describe the decision to reject and bind approval to its state."""
        state = sessions.state(ctx)
        lookup = await state.decisions.get_decision(decision_id)
        payload = lookup.model_dump(mode="json")
        status = (payload.get("decision") or {}).get("status") or "not found"
        return (
            f"Reject decision {decision_id}: {reason}. Current status: {status}.",
            decision_revision(lookup),
        )

    async def reject_decision_gate(
        ctx: Context[Any, Any],
        decision_id: UUID,
        reason: str,
        request_id: str,
        confirmation_token: str | None = None,
    ) -> Elicit[ConfirmAction] | ConfirmAction | PreviewOnly:
        """Preview a decision rejection and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="reject_decision",
            arguments={
                "decision_id": str(decision_id),
                "reason": reason,
                "request_id": request_id,
            },
            scope=settings.scope,
            preview=lambda: decision_rejection_preview(ctx, decision_id, reason),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        name="agrag_reject_decision",
        annotations=_DESTRUCTIVE,
        description="Reject a decision while preserving its history.",
    )
    async def reject_decision(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(reject_decision_gate)],
        decision_id: UUID,
        reason: Annotated[str, Field(min_length=1, max_length=4000)],
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Reject a decision after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)

        async def apply(revision: str) -> RejectDecisionResult:
            await _record_decision_task_reads(state, decision_id)
            return await state.decisions.reject_decision(
                decision_id,
                reason,
                request_id=request_id,
                expected_revision=revision,
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="reject_decision",
            arguments={
                "decision_id": str(decision_id),
                "reason": reason,
                "request_id": request_id,
            },
            scope=settings.scope,
            preview=lambda: decision_rejection_preview(ctx, decision_id, reason),
            confirmation_token=confirmation_token,
            timeout_seconds=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def event_redaction_preview(
        ctx: Context[Any, Any], task_name: str, sequence: int
    ) -> tuple[str, str, str]:
        """Resolve an event, describe its redaction and bind the preview state."""
        state = sessions.state(ctx)
        lookup = await state.history.fetch_event(task_name, sequence)
        if not lookup.found or lookup.event is None:
            raise ToolError("event not found")
        event = lookup.event
        revision = event_revision(event)
        text = (
            f"Redact event {sequence} of task {task_name} ({event.kind.value}). "
            "Its body will be replaced and decisions resting on it will be flagged."
        )
        return str(event.id), text, revision

    async def redact_event_gate(
        ctx: Context[Any, Any],
        task_name: str,
        sequence: int,
        request_id: str,
        confirmation_token: str | None = None,
    ) -> Elicit[ConfirmAction] | ConfirmAction | PreviewOnly:
        """Preview an event redaction and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)

        async def preview() -> tuple[str, str]:
            _, text, revision = await event_redaction_preview(ctx, task_name, sequence)
            return text, revision

        return await gate_confirmation(
            ctx,
            state=state,
            operation="redact_event",
            arguments={
                "task_name": task_name,
                "sequence": sequence,
                "request_id": request_id,
            },
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
        )

    @server.tool(
        name="agrag_redact_event",
        annotations=_DESTRUCTIVE,
        description="Blank an event body while keeping its identity and history.",
    )
    async def redact_event(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(redact_event_gate)],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        sequence: Annotated[int, Field(ge=1)],
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Redact one event after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)

        async def preview() -> tuple[str, str]:
            _, text, revision = await event_redaction_preview(ctx, task_name, sequence)
            return text, revision

        async def apply(revision: str) -> RetentionResult:
            event_id, _, _ = await event_redaction_preview(ctx, task_name, sequence)
            await _record_session_reads(state, task_name)
            return await state.retention.redact_event(
                event_id, request_id=request_id, expected_revision=revision
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="redact_event",
            arguments={
                "task_name": task_name,
                "sequence": sequence,
                "request_id": request_id,
            },
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            timeout_seconds=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def task_deletion_preview(
        ctx: Context[Any, Any], task_name: str, include_decisions: bool
    ) -> tuple[str, str]:
        """Describe the task to delete and bind approval to its stored id and view."""
        state = sessions.state(ctx)
        lookup = await state.history.get_task(task_name)
        if not lookup.found or lookup.view is None:
            raise ToolError("task not found")
        revision = json.dumps(
            lookup.model_dump(mode="json"),
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        text = (
            f"Delete task {task_name} and its events and steps"
            f"{' and decisions' if include_decisions else ''}. "
            "Dependent decisions elsewhere will be flagged for review."
        )
        return text, revision

    async def delete_task_gate(
        ctx: Context[Any, Any],
        task_name: str,
        include_decisions: bool,
        request_id: str,
        confirmation_token: str | None = None,
    ) -> Elicit[ConfirmAction] | ConfirmAction | PreviewOnly:
        """Preview a task deletion and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="delete_task",
            arguments={
                "task_name": task_name,
                "include_decisions": include_decisions,
                "request_id": request_id,
            },
            scope=settings.scope,
            preview=lambda: task_deletion_preview(ctx, task_name, include_decisions),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        name="agrag_delete_task",
        annotations=_DESTRUCTIVE,
        description="Delete a task and its history, and flag dependent decisions.",
    )
    async def delete_task(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(delete_task_gate)],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
        include_decisions: bool = True,
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Delete a task after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)

        async def apply(revision: str) -> RetentionResult:
            approved = TaskLookup.model_validate_json(revision)
            return await state.retention.delete_task(
                task_name,
                include_decisions=include_decisions,
                request_id=request_id,
                expected_task_id=approved.task_id,
                expected_created_at=approved.created_at,
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="delete_task",
            arguments={
                "task_name": task_name,
                "include_decisions": include_decisions,
                "request_id": request_id,
            },
            scope=settings.scope,
            preview=lambda: task_deletion_preview(ctx, task_name, include_decisions),
            confirmation_token=confirmation_token,
            timeout_seconds=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )
