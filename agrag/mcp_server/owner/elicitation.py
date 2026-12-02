"""Relay owner confirmation forms to the stdio client that requested the change."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import monotonic
from typing import Any
from uuid import uuid4

from mcp.client.session import ClientRequestContext
from mcp.server.context import ServerRequestContext
from mcp.types import (
    CallToolRequestParams,
    CallToolResult,
    ElicitRequest,
    ElicitRequestFormParams,
    ElicitRequestParams,
    ElicitResult,
    InputRequiredResult,
    RequestParamsMeta,
    TextContent,
)

from agrag.mcp_server.confirm import (
    CONFIRMATION_TTL_SECONDS,
    ELICITATION_RELAY_META,
    supports_form_elicitation,
)


_CONFIRMATION = "confirmation"
_MAX_PENDING_FORMS = 256


@dataclass
class _Call:
    """The outer request and any form and answer from an earlier round."""

    context: ServerRequestContext[Any, Any]
    expected: ElicitRequestFormParams | None = None
    answer: ElicitResult | None = None
    asked: ElicitRequestFormParams | None = None


@dataclass(frozen=True)
class _PendingForm:
    """An unanswered form bound to one exact tool call."""

    tool: str
    arguments: dict[str, Any] | None
    prompt: ElicitRequestFormParams
    expires_at: float


class ElicitationRelay:
    """Match owner forms to the outer calls running through one proxy."""

    def __init__(self) -> None:
        """Start with no requests or outstanding forms."""
        self._active: dict[str, _Call] = {}
        self._pending: dict[str, _PendingForm] = {}

    async def request(
        self, context: ClientRequestContext, params: ElicitRequestParams
    ) -> ElicitResult:
        """Deliver a form to its calling client or save it for an input round."""
        identifier = (context.meta or {}).get(ELICITATION_RELAY_META)
        call = self._active.get(identifier) if isinstance(identifier, str) else None
        if not isinstance(params, ElicitRequestFormParams) or call is None:
            return ElicitResult(action="cancel")
        outer = call.context
        if outer.session.can_send_request:
            return await outer.session.elicit_form(
                params.message, params.requested_schema, outer.request_id
            )

        # Modern clients return input in a second request. End the owner call
        # without approval while waiting for that request.
        prompt = ElicitRequestFormParams(
            message=params.message, requested_schema=params.requested_schema
        )
        if call.answer is not None and (
            call.answer.action != "accept" or prompt == call.expected
        ):
            return call.answer
        call.asked = prompt
        return ElicitResult(action="cancel")

    async def forward(
        self,
        ctx: ServerRequestContext[Any, Any],
        params: CallToolRequestParams,
        send: Callable[[RequestParamsMeta], Awaitable[CallToolResult]],
    ) -> CallToolResult | InputRequiredResult:
        """Forward one tool call and carry a modern form into its next round."""
        if not supports_form_elicitation(ctx.session.client_capabilities):
            return await send({ELICITATION_RELAY_META: False})

        call = _Call(ctx)
        if params.request_state is not None:
            form = self._pending.pop(params.request_state, None)
            answer = (params.input_responses or {}).get(_CONFIRMATION)
            if (
                form is None
                or form.expires_at <= monotonic()
                or form.tool != params.name
                or form.arguments != params.arguments
                or not isinstance(answer, ElicitResult)
            ):
                return CallToolResult(
                    is_error=True,
                    content=[
                        TextContent(
                            type="text", text="confirmation is invalid or expired"
                        )
                    ],
                )
            call.expected, call.answer = form.prompt, answer

        identifier = uuid4().hex
        self._active[identifier] = call
        try:
            result = await send({ELICITATION_RELAY_META: identifier})
        finally:
            self._active.pop(identifier)
        if call.asked is None or result.is_error:
            return result

        if len(self._pending) >= _MAX_PENDING_FORMS:
            self._pending.pop(next(iter(self._pending)))
        self._pending[identifier] = _PendingForm(
            params.name,
            params.arguments,
            call.asked,
            monotonic() + CONFIRMATION_TTL_SECONDS,
        )
        return InputRequiredResult(
            input_requests={_CONFIRMATION: ElicitRequest(params=call.asked)},
            request_state=identifier,
        )
