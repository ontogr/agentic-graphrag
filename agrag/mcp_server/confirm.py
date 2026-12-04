"""Single-use confirmations for destructive MCP tools.

A destructive call shows a preview before it changes anything. A client that
declares form elicitation answers a prompt. A client without that capability
gets a preview and a token, and a second call with the token performs the
action. Tokens and elicitation approvals are kept in process memory, expire
after ten minutes, and are consumed once.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any

from mcp.server.elicitation import (
    AcceptedElicitation,
    CancelledElicitation,
    DeclinedElicitation,
    render_elicitation_schema,
)
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Elicit
from mcp.shared.message import ServerMessageMetadata
from mcp.types import (
    CallToolResult,
    ClientCapabilities,
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitResult,
)
from pydantic import BaseModel, Field, ValidationError

from agrag.common.data_models.decision import Decision
from agrag.common.data_models.document_run import DocumentRunStatus
from agrag.common.data_models.mcp_job import McpJobState
from agrag.common.data_models.owner_readiness import OwnerReadinessState
from agrag.mcp_server.results import bounded_result, bounded_value
from agrag.mcp_server.sessions import SessionState


CONFIRMATION_TTL_SECONDS = 600.0
ELICITATION_RELAY_META = "agrag/elicitation-relay"
_MAX_PENDING_CONFIRMATIONS = 256
_MAX_CONSUMED_STATES = 256
_INVALID_CONFIRMATION = "confirmation is invalid or has expired"


class ConfirmAction(BaseModel):
    """The client's answer to a destructive-action prompt."""

    confirm: bool = False


class PreviewOnly(BaseModel):
    """A preview returned to a client that cannot answer a form prompt."""

    confirmation_token: str
    preview: str


class DestructiveOutcome(BaseModel):
    """The reply of a destructive tool, whichever of its outcomes occurred.

    A preview sets ``kind``, ``preview`` and ``confirmation_token``. A decline
    sets ``kind`` and ``declined``. A write sets ``recorded`` and ``error``.
    A started job sets the job fields, and ``kind`` names the job's kind.
    """

    kind: str | None = None
    preview: str | None = None
    confirmation_token: str | None = None
    declined: bool | None = None
    recorded: bool | None = None
    error: str | None = None
    decision: Decision | None = None
    affected_decision_ids: list[str] = Field(default_factory=list)
    job_id: str | None = None
    document_keys: list[str] | None = None
    state: McpJobState | None = None
    progress: str | None = None
    cancellation_requested: bool | None = None
    result: dict[str, Any] | None = None
    lease_expires_at_ms: int | None = None
    embedding: OwnerReadinessState | None = None
    runs: list[DocumentRunStatus] | None = None


ConfirmationResult = (
    AcceptedElicitation[ConfirmAction]
    | DeclinedElicitation
    | CancelledElicitation
    | PreviewOnly
)


@dataclass(frozen=True)
class _Approval:
    """An unconsumed approval bound to one exact call."""

    digest: str
    revision: str
    expires_at: float


def supports_form_elicitation(capabilities: ClientCapabilities | None) -> bool:
    """Report whether the connected client declared form elicitation."""
    elicitation = capabilities.elicitation if capabilities is not None else None
    return elicitation is not None and (
        elicitation.form is not None or elicitation.url is None
    )


def _canonical(value: Any) -> str:
    """Serialize a value deterministically for digests."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=True
    )


def digest_of(
    operation: str, arguments: Mapping[str, Any], scope: frozenset[str], revision: str
) -> str:
    """Bind an approval to one tool, its arguments, its scope and its preview."""
    body = _canonical(
        {
            "operation": operation,
            "arguments": arguments,
            "scope": sorted(scope),
            "revision": revision,
        }
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _prune(state: SessionState) -> None:
    """Drop expired and excess approval records so memory stays bounded."""
    now = time.monotonic()
    pending = state.confirmations
    for key in [key for key, value in pending.items() if value.expires_at <= now]:
        del pending[key]
    while len(pending) > _MAX_PENDING_CONFIRMATIONS:
        pending.pop(next(iter(pending)))
    consumed = state.consumed_states
    for key in [key for key, expiry in consumed.items() if expiry <= now]:
        del consumed[key]
    while len(consumed) > _MAX_CONSUMED_STATES:
        consumed.pop(next(iter(consumed)))


def _remember(state: SessionState, key: str, approval: _Approval) -> None:
    """Store an approval after pruning stale ones."""
    _prune(state)
    state.confirmations[key] = approval


def _elicitation_key(ctx: Context[Any, Any]) -> str:
    """Return the key for one in-flight elicitation request."""
    return f"elicitation:{ctx.request_id}"


async def gate_confirmation(
    ctx: Context[Any, Any],
    *,
    state: SessionState,
    operation: str,
    arguments: Mapping[str, Any],
    scope: frozenset[str],
    preview: Callable[[], Awaitable[tuple[str, str]]],
    confirmation_token: str | None,
) -> Elicit[ConfirmAction] | ConfirmAction | PreviewOnly:
    """Decide how a destructive call obtains consent from its client.

    A call that already carries a token skips elicitation; the tool body
    verifies and consumes the token. Otherwise the preview is computed once:
    clients with form elicitation answer a prompt, and all other clients get a
    preview and a single-use token.
    """
    if confirmation_token is not None:
        return ConfirmAction(confirm=True)
    text, revision = await preview()
    approval = _Approval(
        digest=digest_of(operation, arguments, scope, revision),
        revision=revision,
        expires_at=time.monotonic() + CONFIRMATION_TTL_SECONDS,
    )
    relay = (ctx.request_context.meta or {}).get(ELICITATION_RELAY_META)
    if relay is not False and supports_form_elicitation(ctx.client_capabilities):
        _remember(state, approval.digest, approval)
        _remember(state, _elicitation_key(ctx), approval)
        message = (
            f"{operation}\n\n{text}\n\nPreview revision: {approval.digest}\n\n"
            "Confirm this change?"
        )
        if isinstance(relay, str):
            answer = await ctx.session.send_request(
                ElicitRequest(
                    params=ElicitRequestFormParams(
                        message=message,
                        requested_schema=render_elicitation_schema(ConfirmAction),
                        _meta={ELICITATION_RELAY_META: relay},
                    )
                ),
                ElicitResult,
                metadata=ServerMessageMetadata(related_request_id=ctx.request_id),
            )
            if answer.action != "accept":
                return ConfirmAction()
            try:
                return ConfirmAction.model_validate(answer.content)
            except ValidationError:
                raise ToolError("the confirmation form response is invalid") from None
        return Elicit(message, ConfirmAction)
    token = secrets.token_urlsafe(24)
    _remember(state, token, approval)
    _remember(state, approval.digest, approval)
    return PreviewOnly(confirmation_token=token, preview=text)


async def run_destructive(
    ctx: Context[Any, Any],
    outcome: Any,
    *,
    state: SessionState,
    operation: str,
    arguments: Mapping[str, Any],
    scope: frozenset[str],
    preview: Callable[[], Awaitable[tuple[str, str]]],
    confirmation_token: str | None,
    timeout_seconds: float,
    response_limit: int,
    apply: Callable[[str], Awaitable[Any]],
) -> CallToolResult:
    """Apply a destructive operation only after a valid, current approval.

    The preview is recomputed immediately before the action. An approval whose
    revision no longer matches, or which has expired or been consumed, is
    refused without changing anything. The approved revision is passed to the
    action so it can be checked again inside the same write boundary.
    """
    text, revision = await preview()
    digest = digest_of(operation, arguments, scope, revision)
    _prune(state)

    if confirmation_token is not None:
        approval = state.confirmations.get(confirmation_token)
        if (
            approval is None
            or approval.digest != digest
            or approval.expires_at <= time.monotonic()
        ):
            raise ToolError(_INVALID_CONFIRMATION)
        del state.confirmations[confirmation_token]
        state.confirmations.pop(approval.digest, None)
        state.consumed_states[digest] = approval.expires_at
        _prune(state)
        return await bounded_result(timeout_seconds, response_limit, apply(revision))

    if isinstance(outcome, (DeclinedElicitation, CancelledElicitation)):
        return bounded_value(response_limit, {"kind": operation, "declined": True})
    if isinstance(outcome, AcceptedElicitation) and isinstance(
        outcome.data, PreviewOnly
    ):
        return bounded_value(
            response_limit,
            {
                "kind": operation,
                "preview": outcome.data.preview,
                "confirmation_token": outcome.data.confirmation_token,
            },
        )
    if (
        isinstance(outcome, AcceptedElicitation)
        and isinstance(outcome.data, ConfirmAction)
        and outcome.data.confirm
    ):
        approval_key = _elicitation_key(ctx)
        approval = state.confirmations.get(approval_key)
        if (
            approval is None
            or approval.digest != digest
            or approval.revision != revision
            or digest in state.consumed_states
            or approval.expires_at <= time.monotonic()
        ):
            raise ToolError(_INVALID_CONFIRMATION)
        del state.confirmations[approval_key]
        if state.confirmations.get(digest) is approval:
            del state.confirmations[digest]
        state.consumed_states[digest] = approval.expires_at
        _prune(state)
        return await bounded_result(timeout_seconds, response_limit, apply(revision))

    return bounded_value(response_limit, {"kind": operation, "declined": True})
