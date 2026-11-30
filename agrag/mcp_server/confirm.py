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
)
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Elicit
from mcp.types import CallToolResult
from pydantic import BaseModel

from agrag.mcp_server.results import bounded_result, bounded_value


CONFIRMATION_TTL_SECONDS = 600.0
_MAX_PENDING_CONFIRMATIONS = 256
_MAX_CONSUMED_STATES = 256
_INVALID_CONFIRMATION = "confirmation is invalid or has expired"


class ConfirmAction(BaseModel):
    """The client's answer to a destructive-action prompt."""

    confirm: bool = False


class PreviewOnly(BaseModel):
    """A preview returned to a client that cannot answer a form prompt."""

    token: str
    preview: str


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


def session_of(ctx: Context[Any, Any]) -> Any:
    """Return the lifespan state of the current server process."""
    return ctx.request_context.lifespan_context


def supports_form_elicitation(ctx: Context[Any, Any]) -> bool:
    """Report whether the connected client declared form elicitation."""
    capabilities = ctx.client_capabilities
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


def _prune(session: Any) -> None:
    """Drop expired and excess approval records so memory stays bounded."""
    now = time.monotonic()
    pending = session.confirmations
    for key in [key for key, value in pending.items() if value.expires_at <= now]:
        del pending[key]
    while len(pending) > _MAX_PENDING_CONFIRMATIONS:
        pending.pop(next(iter(pending)))
    consumed = session.consumed_states
    for key in [key for key, expiry in consumed.items() if expiry <= now]:
        del consumed[key]
    while len(consumed) > _MAX_CONSUMED_STATES:
        consumed.pop(next(iter(consumed)))


def _remember(session: Any, key: str, approval: _Approval) -> None:
    """Store an approval after pruning stale ones."""
    _prune(session)
    session.confirmations[key] = approval


def _elicitation_key(ctx: Context[Any, Any]) -> str:
    """Return the key for one in-flight elicitation request."""
    return f"elicitation:{ctx.request_id}"


async def gate_confirmation(
    ctx: Context[Any, Any],
    *,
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
    session = session_of(ctx)
    if supports_form_elicitation(ctx):
        _remember(session, approval.digest, approval)
        _remember(session, _elicitation_key(ctx), approval)
        return Elicit(
            f"{operation}\n\n{text}\n\nPreview revision: {approval.digest}\n\n"
            "Confirm this change?",
            ConfirmAction,
        )
    token = secrets.token_urlsafe(24)
    _remember(session, token, approval)
    _remember(session, approval.digest, approval)
    return PreviewOnly(token=token, preview=text)


async def run_destructive(
    ctx: Context[Any, Any],
    outcome: Any,
    *,
    operation: str,
    arguments: Mapping[str, Any],
    scope: frozenset[str],
    preview: Callable[[], Awaitable[tuple[str, str]]],
    confirmation_token: str | None,
    deadline: float,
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
    session = session_of(ctx)
    _prune(session)

    if confirmation_token is not None:
        approval = session.confirmations.get(confirmation_token)
        if (
            approval is None
            or approval.digest != digest
            or approval.expires_at <= time.monotonic()
        ):
            raise ToolError(_INVALID_CONFIRMATION)
        del session.confirmations[confirmation_token]
        session.confirmations.pop(approval.digest, None)
        session.consumed_states[digest] = approval.expires_at
        _prune(session)
        return await bounded_result(deadline, response_limit, apply(revision))

    if isinstance(outcome, (DeclinedElicitation, CancelledElicitation)):
        return bounded_value(response_limit, {"operation": operation, "declined": True})
    if isinstance(outcome, AcceptedElicitation) and isinstance(
        outcome.data, PreviewOnly
    ):
        return bounded_value(
            response_limit,
            {
                "operation": operation,
                "preview": outcome.data.preview,
                "confirmation_token": outcome.data.token,
            },
        )
    if (
        isinstance(outcome, AcceptedElicitation)
        and isinstance(outcome.data, ConfirmAction)
        and outcome.data.confirm
    ):
        elicitation_key = _elicitation_key(ctx)
        approval_key = (
            elicitation_key if elicitation_key in session.confirmations else digest
        )
        approval = session.confirmations.get(approval_key)
        if (
            approval is None
            or approval.revision != revision
            or digest in session.consumed_states
            or approval.expires_at <= time.monotonic()
        ):
            raise ToolError(_INVALID_CONFIRMATION)
        del session.confirmations[approval_key]
        if session.confirmations.get(digest) is approval:
            del session.confirmations[digest]
        session.consumed_states[digest] = approval.expires_at
        _prune(session)
        return await bounded_result(deadline, response_limit, apply(revision))

    return bounded_value(response_limit, {"operation": operation, "declined": True})
