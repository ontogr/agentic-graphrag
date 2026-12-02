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
from pydantic import BaseModel, Field

from agrag.common.data_models.decision import (
    Decision,
    DocumentSupportInput,
    ReaffirmDecisionResult,
    RecordDecisionResult,
    RejectDecisionResult,
    SupportInput,
)
from agrag.common.data_models.evidence import FetchOutcome
from agrag.common.data_models.retention import RetentionErrorCode, RetentionResult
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
from agrag.common.data_models.write_result import WriteErrorCode
from agrag.decisions import decision_revision
from agrag.graphdb.base import GraphStore
from agrag.history.retention import event_revision
from agrag.mcp_server.confirm import (
    ConfirmAction,
    ConfirmationResult,
    PreviewOnly,
    gate_confirmation,
    run_destructive,
)
from agrag.mcp_server.results import bounded_result
from agrag.mcp_server.sessions import SessionRegistry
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


class DestructiveOutcome(BaseModel):
    """A destructive result: an applied change, a preview, or a decline."""

    recorded: bool | None = None
    error: WriteErrorCode | RetentionErrorCode | None = None
    decision: Decision | None = None
    affected_decision_ids: list[str] = Field(default_factory=list)
    operation: str | None = None
    preview: str | None = None
    confirmation_token: str | None = None
    declined: bool | None = None


def _require_writable(settings: McpServerSettings) -> None:
    """Refuse a mutation when the server is configured read-only."""
    if settings.read_only:
        raise ToolError("the server is read-only")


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
        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            state.history.create_task(task_name, goal, request_id=request_id),
        )

    @server.tool(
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
        name: Annotated[str | None, Field(max_length=200)] = None,
    ) -> Annotated[CallToolResult, RecordEventResult]:
        """Append one message, tool call, tool result or note."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)
        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            state.history.record_event(
                task_name,
                kind,
                role=role,
                name=name,
                payload=payload,
                request_id=request_id,
            ),
        )

    @server.tool(annotations=_WRITE, description="Create or update a named task step.")
    async def set_step(  # noqa: PLR0917
        ctx: Context[Any, Any],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        name: Annotated[str, Field(min_length=1, max_length=200)],
        state: StepState,
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
        kind: StepKind = StepKind.OTHER,
        result_event_seq: Annotated[int | None, Field(ge=1)] = None,
        result_basis: StepResultBasis = StepResultBasis.UNKNOWN,
        supports: Annotated[list[SupportInput] | None, Field(max_length=20)] = None,
    ) -> Annotated[CallToolResult, SetStepResult]:
        """Set a step state with its result basis and trusted source evidence."""
        session = sessions.state(ctx)
        settings = session.settings
        _require_writable(settings)
        fetched = list(fetched_evidence_for(ctx))
        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            session.history.set_step(
                task_name,
                name,
                state,
                kind=kind,
                result_event_seq=result_event_seq,
                result_basis=result_basis,
                supports=supports or (),
                fetched_evidence=fetched,
                request_id=request_id,
            ),
        )

    @server.tool(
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
        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            state.decisions.record_decision(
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
            ),
        )

    @server.tool(
        annotations=_WRITE,
        description="Supersede a decision while preserving its history.",
    )
    async def supersede_decision(  # noqa: PLR0917
        ctx: Context[Any, Any],
        decision_id: UUID,
        conclusion: Annotated[str, Field(min_length=1, max_length=4000)],
        rationale: Annotated[str, Field(min_length=1, max_length=8000)],
        explanation: Annotated[str, Field(min_length=1, max_length=4000)],
        supports: Annotated[list[SupportInput], Field(min_length=1, max_length=20)],
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
        assumptions: Annotated[list[str], Field(max_length=20)],
        open_questions: Annotated[list[str], Field(max_length=20)],
    ) -> Annotated[CallToolResult, RecordDecisionResult]:
        """Record a same-choice replacement with its reason and support."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)
        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            state.decisions.supersede_decision(
                decision_id,
                conclusion,
                rationale,
                explanation=explanation,
                supports=supports,
                fetched_evidence=list(fetched_evidence_for(ctx)),
                consulted=list(consulted_for(ctx)),
                assumptions=assumptions,
                open_questions=open_questions,
                request_id=request_id,
            ),
        )

    @server.tool(
        annotations=_WRITE,
        description=(
            "Reaffirm an active decision using current fetched document evidence."
        ),
    )
    async def reaffirm_decision(
        ctx: Context[Any, Any],
        decision_id: UUID,
        evidence_ids: Annotated[list[str], Field(min_length=1, max_length=20)],
        explanation: Annotated[str, Field(min_length=1, max_length=4000)],
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
    ) -> Annotated[CallToolResult, ReaffirmDecisionResult]:
        """Reaffirm a decision with evidence fetched in this server session."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)
        supports = [DocumentSupportInput(evidence_id=item) for item in evidence_ids]
        return await bounded_result(
            settings.request_deadline_seconds,
            settings.max_response_chars,
            state.decisions.reaffirm_decision(
                decision_id,
                supports,
                fetched_evidence=list(fetched_evidence_for(ctx)),
                explanation=explanation,
                request_id=request_id,
            ),
        )

    @server.tool(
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
        state = lookup.model_dump(mode="json")
        status = (state.get("decision") or {}).get("status") or "not found"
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
            deadline=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def event_redaction_preview(
        ctx: Context[Any, Any], task_name: str, seq: int
    ) -> tuple[str, str, str]:
        """Resolve an event, describe its redaction and bind the preview state."""
        state = sessions.state(ctx)
        lookup = await state.history.fetch_event(task_name, seq)
        if not lookup.found or lookup.event is None:
            raise ToolError("event not found")
        event = lookup.event
        revision = event_revision(event)
        text = (
            f"Redact event {seq} of task {task_name} ({event.kind.value}). "
            "Its body will be replaced and decisions resting on it will be flagged."
        )
        return str(event.id), text, revision

    async def redact_event_gate(
        ctx: Context[Any, Any],
        task_name: str,
        seq: int,
        request_id: str,
        confirmation_token: str | None = None,
    ) -> Elicit[ConfirmAction] | ConfirmAction | PreviewOnly:
        """Preview an event redaction and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)

        async def preview() -> tuple[str, str]:
            _, text, revision = await event_redaction_preview(ctx, task_name, seq)
            return text, revision

        return await gate_confirmation(
            ctx,
            state=state,
            operation="redact_event",
            arguments={
                "task_name": task_name,
                "seq": seq,
                "request_id": request_id,
            },
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
        )

    @server.tool(
        annotations=_DESTRUCTIVE,
        description="Blank an event body while keeping its identity and history.",
    )
    async def redact_event(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(redact_event_gate)],
        task_name: Annotated[str, Field(min_length=1, max_length=200)],
        seq: Annotated[int, Field(ge=1)],
        request_id: Annotated[str, Field(min_length=1, max_length=64)],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Redact one event after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings
        _require_writable(settings)

        async def preview() -> tuple[str, str]:
            _, text, revision = await event_redaction_preview(ctx, task_name, seq)
            return text, revision

        async def apply(revision: str) -> RetentionResult:
            event_id, _, _ = await event_redaction_preview(ctx, task_name, seq)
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
                "seq": seq,
                "request_id": request_id,
            },
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            deadline=settings.request_deadline_seconds,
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
            deadline=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )
