"""Unit tests for the lifetime of in-process MCP confirmation state.

The approval records live only in server memory, so their expiry and size
bounds cannot be observed through a tool result. These tests drive the confirmation
functions directly with a settable clock and an in-memory session.
"""

from types import SimpleNamespace
from typing import Any

import pytest
from mcp.server.elicitation import AcceptedElicitation
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import (
    ClientCapabilities,
    ElicitationCapability,
    FormElicitationCapability,
)

import agrag.mcp_server.confirm as confirm_module
from agrag.mcp_server.confirm import (
    ConfirmAction,
    digest_of,
    gate_confirmation,
    run_destructive,
)


_OPERATION = "delete_task"
_SCOPE = frozenset({"*"})


class _Clock:
    """A monotonic clock whose value the test controls."""

    def __init__(self) -> None:
        """Start at a fixed point away from the process uptime."""
        self.now = 1000.0

    def monotonic(self) -> float:
        """Return the current value."""
        return self.now


def _session() -> Any:
    """Return the confirmation fields of a server session."""
    return SimpleNamespace(confirmations={}, consumed_states={})


def _context() -> Any:
    """Return a context whose client can answer form elicitation prompts."""
    capabilities = ClientCapabilities(
        elicitation=ElicitationCapability(form=FormElicitationCapability())
    )
    return SimpleNamespace(
        request_id="test-request",
        client_capabilities=capabilities,
        request_context=SimpleNamespace(meta=None),
    )


def _accepted() -> AcceptedElicitation[ConfirmAction]:
    """Return an accepted answer to a confirmation prompt."""
    return AcceptedElicitation[ConfirmAction].model_construct(
        data=ConfirmAction(confirm=True)
    )


async def _preview(revision: str) -> tuple[str, str]:
    """Describe one fictional deletion and report its revision."""
    return f"Delete {revision}", revision


async def _apply(_revision: str = "") -> dict[str, bool]:
    """Report that the fictional deletion was applied."""
    return {"recorded": True}


class TestConfirmationStateLifetime:
    """Consumed approvals expire and stay bounded in server memory."""

    async def test_consumed_approval_expires(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A new approval with the same digest works after the old one expires."""
        clock = _Clock()
        monkeypatch.setattr(confirm_module, "time", clock)
        session = _session()
        ctx = _context()
        arguments = {"task_name": "one"}

        async def preview() -> tuple[str, str]:
            return await _preview("revision-one")

        async def request_approval() -> None:
            await gate_confirmation(
                ctx,
                state=session,
                operation=_OPERATION,
                arguments=arguments,
                scope=_SCOPE,
                preview=preview,
                confirmation_token=None,
            )

        async def apply_approval() -> Any:
            return await run_destructive(
                ctx,
                _accepted(),
                state=session,
                operation=_OPERATION,
                arguments=arguments,
                scope=_SCOPE,
                preview=preview,
                confirmation_token=None,
                timeout_seconds=5.0,
                response_limit=4000,
                apply=_apply,
            )

        digest = digest_of(_OPERATION, arguments, _SCOPE, "revision-one")
        await request_approval()
        assert (await apply_approval()).structured_content["recorded"] is True
        assert digest in session.consumed_states

        await request_approval()
        with pytest.raises(ToolError, match="confirmation is invalid"):
            await apply_approval()

        clock.now += confirm_module.CONFIRMATION_TTL_SECONDS + 1.0
        await request_approval()
        assert (await apply_approval()).structured_content["recorded"] is True

    async def test_consumed_states_do_not_grow_without_bound(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Consumed digests beyond the retention limit are discarded."""
        clock = _Clock()
        monkeypatch.setattr(confirm_module, "time", clock)
        session = _session()
        ctx = _context()
        count = confirm_module._MAX_CONSUMED_STATES + 5

        for index in range(count):
            arguments = {"task_name": f"task-{index}"}

            async def preview(revision=f"revision-{index}") -> tuple[str, str]:
                return await _preview(revision)

            await gate_confirmation(
                ctx,
                state=session,
                operation=_OPERATION,
                arguments=arguments,
                scope=_SCOPE,
                preview=preview,
                confirmation_token=None,
            )
            await run_destructive(
                ctx,
                _accepted(),
                state=session,
                operation=_OPERATION,
                arguments=arguments,
                scope=_SCOPE,
                preview=preview,
                confirmation_token=None,
                timeout_seconds=5.0,
                response_limit=4000,
                apply=_apply,
            )

        assert len(session.consumed_states) <= confirm_module._MAX_CONSUMED_STATES
        assert all(expiry > clock.now for expiry in session.consumed_states.values())


class TestElicitationBinding:
    """Approvals apply only to the request and arguments originally shown."""

    @pytest.mark.parametrize("same_request", [True, False])
    async def test_rejects_approval_for_another_prompt(
        self, same_request: bool
    ) -> None:
        """Refuse an answer for a different request or call arguments."""
        session = _session()
        first = _context()
        second = _context()
        if not same_request:
            second.request_id = "another-request"

        async def preview() -> tuple[str, str]:
            return await _preview("same-revision")

        await gate_confirmation(
            first,
            state=session,
            operation=_OPERATION,
            arguments={"task_name": "one"},
            scope=_SCOPE,
            preview=preview,
            confirmation_token=None,
        )
        arguments = {"task_name": "two"} if same_request else {"task_name": "one"}
        with pytest.raises(ToolError, match="confirmation is invalid"):
            await run_destructive(
                second,
                _accepted(),
                state=session,
                operation=_OPERATION,
                arguments=arguments,
                scope=_SCOPE,
                preview=preview,
                confirmation_token=None,
                timeout_seconds=5.0,
                response_limit=4000,
                apply=_apply,
            )
