"""Continue a passage search from where an earlier page of it ended.

A cursor names a search, a place in its ranking and the content of that ranking.
The next page runs the search again and is returned only when the ranking is the
same, so pages of any size never repeat or skip a passage.
"""

import hashlib
import json
import re
from typing import Any, Literal


_CURSOR = re.compile(r"es1:([1-9][0-9]{0,8}):([0-9a-f]{16}):([0-9a-f]{16})")
_CURSOR_MESSAGES = {
    "malformed": "The cursor is not valid. Copy next_cursor from the last result.",
    "different_search": (
        "The cursor belongs to another query, mode or scope. Search again without it."
    ),
    "stale": (
        "The matching passages, their order or their document versions changed. "
        "Search again without the cursor."
    ),
}


class SearchCursorError(ValueError):
    """A cursor that cannot continue the search it was passed to.

    Start again without a cursor to get the current passages.

    Attributes:
        reason: ``malformed`` for text that is not a cursor, ``different_search``
            for a cursor of another query, mode or scope, and ``stale`` when the
            ranked passages or their document versions are no longer the same.
    """

    def __init__(
        self, reason: Literal["malformed", "different_search", "stale"]
    ) -> None:
        """Set the reason and its message."""
        self.reason = reason
        super().__init__(_CURSOR_MESSAGES[reason])


def _digest(value: Any) -> str:
    """Return a short digest of a JSON value, for comparison only."""
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()[:16]


def _write_cursor(offset: int, request: str, content: str) -> str:
    """Return the cursor for a place in the ranking of one search.

    Args:
        offset: The number of passages before the next page.
        request: The digest of the search.
        content: The digest of the whole ranking.

    Returns:
        The cursor.
    """
    return f"es1:{offset}:{request}:{content}"


def _read_cursor(cursor: str | None, request: str) -> tuple[int, str | None]:
    """Return the offset and the ranking digest that a cursor names.

    Args:
        cursor: The cursor, or None for the first page.
        request: The digest of the search it must belong to.

    Returns:
        The place, and None as the ranking digest without a cursor.

    Raises:
        SearchCursorError: The cursor is malformed or names another search.
    """
    if cursor is None:
        return 0, None
    parsed = _CURSOR.fullmatch(cursor)
    if parsed is None:
        raise SearchCursorError("malformed")
    if parsed[2] != request:
        raise SearchCursorError("different_search")
    return int(parsed[1]), parsed[3]
