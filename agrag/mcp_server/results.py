"""Bound tool results and shape them for MCP responses."""

import asyncio
from collections.abc import Awaitable
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, TextContent
from pydantic_core import to_json, to_jsonable_python


# The SDK sends a text block beside every structured result. This wrapper keeps
# that block short, so structured data is sent once.
RESULT_TEXT = "The result is in structuredContent."


async def bounded_result(
    timeout_seconds: float,
    response_limit: int,
    operation: Awaitable[Any],
) -> CallToolResult:
    """Apply the timeout and the size cap, then build the tool result.

    Args:
        timeout_seconds: The most seconds the operation may take.
        response_limit: The most characters the sent result may take: the
            structured JSON plus the text block.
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


def bounded_value(response_limit: int, value: Any) -> CallToolResult:
    """Apply the size cap to an already-computed value and build the tool result.

    A caller that needs to act on a value only when it is delivered uses this
    after its own success checks, then attributes the delivered passages.

    Args:
        response_limit: The most characters the sent result may take.
        value: The fully computed result.

    Returns:
        The result with the value as structured content.

    Raises:
        ToolError: The result exceeds the configured response limit.
    """
    structured = to_jsonable_python(value, by_alias=True)
    if not isinstance(structured, dict):
        # Match the wrapped output schema that the SDK advertises for lists.
        structured = {"result": structured}
    if len(to_json(structured)) + len(RESULT_TEXT) > response_limit:
        raise ToolError("tool result exceeds the configured response limit")
    return CallToolResult(
        content=[TextContent(type="text", text=RESULT_TEXT)],
        structured_content=structured,
    )
