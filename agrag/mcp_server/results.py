"""Bound tool results and shape them for MCP responses."""

import asyncio
from collections.abc import Awaitable
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from pydantic_core import to_json, to_jsonable_python


async def bounded_result(
    timeout_seconds: float,
    response_limit: int,
    operation: Awaitable[Any],
) -> CallToolResult:
    """Apply the timeout and the size cap, then build the tool result.

    Args:
        timeout_seconds: The most seconds the operation may take.
        response_limit: The most UTF-8 bytes of one JSON copy of the result.
        operation: The history, decision, or evidence operation to await.

    Returns:
        The result with the value as structured content.

    Raises:
        ToolError: The operation missed the deadline or the result is too large.
    """
    try:
        async with asyncio.timeout(timeout_seconds):
            value = await operation
    except TimeoutError:
        raise ToolError("tool operation deadline exceeded") from None
    return bounded_value(response_limit, value)


def check_size(size: int, limit: int) -> None:
    """Refuse a reply that is over the limit, instead of cutting it."""
    if size > limit:
        raise ToolError(
            f"Nothing was returned: the reply has {size} bytes and at most {limit} "
            "can be delivered whole. Ask for fewer items in one call."
        )


def bounded_value(response_limit: int, value: Any) -> CallToolResult:
    """Apply the size cap to an already-computed value and build the tool result.

    A caller that needs to act on a value only when it is delivered uses this
    after its own success checks, then attributes the delivered passages.

    Args:
        response_limit: The most UTF-8 bytes of one JSON copy of the result.
        value: The fully computed result.

    Returns:
        The result with the value as structured content, repeated as JSON text for
        clients that show the model only the text block.

    Raises:
        ToolError: The result exceeds the configured response limit.
    """
    structured = to_jsonable_python(value, by_alias=True)
    if not isinstance(structured, dict):
        # Match the wrapped output schema that the SDK advertises for lists.
        structured = {"result": structured}
    payload = to_json(structured)
    check_size(len(payload), response_limit)
    return CallToolResult(
        content=[TextContent(type="text", text=payload.decode())],
        structured_content=structured,
    )
