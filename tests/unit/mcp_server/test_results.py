"""Unit tests for the size of task-history tool results as the SDK sends them.

The result of a record_event call with a full-size payload must fit the
default response limit. The limit counts one copy, and the result arrives twice,
as structured content and as JSON text.
"""

import json
from datetime import UTC, datetime
from typing import TypeVar
from uuid import uuid4

import pytest
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import TextContent
from pydantic_core import to_json

from agrag.common.data_models.task import Event, EventKind, RecordEventResult
from agrag.mcp_server.results import bounded_result


_DEFAULT_RESPONSE_CHARS = 1_000_000
_T = TypeVar("_T")


def _recorded(payload: str) -> RecordEventResult:
    """Return a recorded event result that carries the payload."""
    event = Event(
        id=uuid4(),
        task_id=uuid4(),
        sequence=1,
        kind=EventKind.TOOL_RESULT,
        role=None,
        tool_name="search",
        payload=payload,
        payload_sha256="0" * 64,
        truncated=True,
        author="agent",
        recorded_at=datetime.now(UTC),
    )
    return RecordEventResult(recorded=True, event=event)


async def _awaited(value: _T) -> _T:
    """Return the value as an awaitable, like a completed history operation."""
    return value


class TestBoundedResult:
    """A task-history result is bounded by the size of one serialized copy."""

    async def test_full_size_payload_event_stays_under_the_default_limit(
        self,
    ) -> None:
        """A 32,000-character event arrives whole in both channels."""
        response = await bounded_result(
            5.0,
            _DEFAULT_RESPONSE_CHARS,
            _awaited(_recorded("x" * 32_000)),
        )

        assert len(to_json(response.structured_content)) > 32_000
        block = response.content[0]
        assert isinstance(block, TextContent)
        assert json.loads(block.text) == response.structured_content

    async def test_result_over_the_limit_is_refused(self) -> None:
        """A result larger than the limit raises instead of being truncated."""
        with pytest.raises(ToolError, match="Nothing was returned"):
            await bounded_result(5.0, 100, _awaited(_recorded("y" * 200)))
