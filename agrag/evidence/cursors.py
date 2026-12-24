"""Continue a search or a list from where an earlier page of it ended.

A cursor names a request, a place and the content that the request gave. The next
page runs the request again and is returned only when the content is the same, so
pages of any size never repeat or skip a record.
"""

import hashlib
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any, Generic, Literal, TypeVar

from pydantic import BaseModel


_RecordT = TypeVar("_RecordT", bound=BaseModel)

_LIST_CURSOR = re.compile(r"gl1:([1-9][0-9]{0,8}):([0-9a-f]{16}):([0-9a-f]{16})")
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
_LIST_MESSAGES = {
    "malformed": _CURSOR_MESSAGES["malformed"],
    "different_search": (
        "The cursor belongs to another request or scope. Search again without it."
    ),
    "stale": (
        "The matching records, their order or their document versions changed. "
        "Search again without the cursor."
    ),
}


class SearchCursorError(ValueError):
    """A cursor that cannot continue the search or list it was passed to.

    Start again without a cursor to get the current results.

    Attributes:
        reason: ``malformed`` for text that is not a cursor, ``different_search``
            for a cursor of another query, mode or scope, and ``stale`` when the
            ranked passages or their document versions are no longer the same.
    """

    def __init__(
        self,
        reason: Literal["malformed", "different_search", "stale"],
        *,
        listing: bool = False,
    ) -> None:
        """Set the reason and its message, which a list words for records."""
        self.reason = reason
        messages = _LIST_MESSAGES if listing else _CURSOR_MESSAGES
        super().__init__(messages[reason])


@dataclass(frozen=True)
class Page(Generic[_RecordT]):
    """Part of a list.

    Attributes:
        records: The records of the page.
        offset: The number of records before the page.
        total: The number of records in the whole list.
        next_cursor: Continues the list after the page, or None at its end.
    """

    records: list[_RecordT]
    offset: int
    total: int
    next_cursor: str | None


def digest(value: Any) -> str:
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


def cursor_request(cursor: str) -> str:
    """Return the digest of the request that a list cursor belongs to.

    Raises:
        SearchCursorError: The text is not the cursor of a list.
    """
    parsed = _LIST_CURSOR.fullmatch(cursor)
    if parsed is None:
        raise SearchCursorError("malformed", listing=True)
    return parsed[2]


def take_page(
    records: Sequence[_RecordT],
    *,
    request: str,
    limit: int | None,
    cursor: str | None = None,
    content: Callable[[_RecordT], str] = BaseModel.model_dump_json,
) -> Page[_RecordT]:
    """Return one page of a complete list in a fixed order.

    Args:
        records: The whole list.
        request: The digest of everything that decides the list.
        limit: The most records of the page. None gives the rest of the list.
        cursor: The ``next_cursor`` of an earlier page of the same request.
        content: Returns the text that shows whether a record changed.

    Returns:
        The page.

    Raises:
        SearchCursorError: The cursor is malformed, belongs to another request, or
            names a list whose records changed.
    """
    offset, expected = 0, None
    if cursor is not None:
        if cursor_request(cursor) != request:
            raise SearchCursorError("different_search", listing=True)
        _, offset_text, _, expected = cursor.split(":")
        offset = int(offset_text)
    end = len(records) if limit is None else offset + limit
    more = end < len(records)
    state = (
        digest([content(record) for record in records])
        if more or cursor is not None
        else ""
    )
    if cursor is not None and (expected != state or offset >= len(records)):
        raise SearchCursorError("stale", listing=True)
    return Page(
        records=list(records[offset:end]),
        offset=offset,
        total=len(records),
        next_cursor=f"gl1:{end}:{request}:{state}" if more else None,
    )
