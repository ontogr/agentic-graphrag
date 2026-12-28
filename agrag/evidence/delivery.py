"""Deliver an answer as text in parts that a caller can continue.

Whole items are delivered while they fit, and only an item that is larger than a
reply is split. A piece says which characters it holds, so nothing is cut without a
sign.
"""

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace

from agrag.common.data_models.evidence import EvidenceCoverage
from agrag.common.data_models.record_view import ItemStatus, RecordReply, ReplyItem
from agrag.evidence.cursors import SearchCursorError, digest
from agrag.evidence.view import Continuation, EvidenceView


@dataclass(frozen=True)
class Block:
    """The text of one item, which is split only when it is larger than a reply.

    Attributes:
        handle: The handle of the item.
        status: What happened to the item.
        text: The text of the item.
        documents: Keys of the documents that the text shows without a document handle.
        evidence_id: The evidence id that the text prints for its original text.
    """

    handle: str
    status: ItemStatus
    text: str
    documents: tuple[str, ...] = ()
    evidence_id: str | None = None


def sent_size(text: str) -> int:
    """Return the UTF-8 bytes of a text as JSON sends it, without the outer quotes.

    A tool result travels as JSON, where quotes and line ends take two bytes.
    """
    return len(json.dumps(text, ensure_ascii=False).encode()) - 2


def deliver(
    view: EvidenceView,
    start: Continuation,
    blocks: Sequence[Block],
    *,
    total: int,
    max_bytes: int | None,
    head: Callable[[int], str] = lambda _: "",
    cursor: str | None = None,
    state: str = "",
    interrupted: bool = False,
) -> RecordReply:
    """Return the items that fit, or a piece of the first one when it does not fit.

    Args:
        view: The view that keeps the continuation.
        start: Where the reply starts.
        blocks: The items from there on. They can be fewer than ``total`` allows.
        total: The number of items in the whole answer.
        max_bytes: The most bytes of the text, as ``sent_size`` counts them.
        head: Returns the first line of a reply whose last item has a given number.
        cursor: The cursor that was given, or None for a new request.
        state: The digest of the order of all items.
        interrupted: Whether a read failed that no item tells about.

    Returns:
        The reply, with a cursor when items are left.

    Raises:
        SearchCursorError: The rest of the answer changed since the cursor was given.
        ValueError: ``max_bytes`` is too small to hold any text.
    """
    incomplete = (ItemStatus.FAILED, ItemStatus.PARTIAL)

    def content(offset: int, block: Block | None) -> str:
        return digest([state, block.text if offset and block else ""])

    def reply(
        text: str, items: list[ReplyItem], item: int, offset: int = 0
    ) -> RecordReply:
        following = None
        if item < total:
            following = view.keep(
                replace(
                    start,
                    item=item,
                    offset=offset,
                    content=content(offset, blocks[0]),
                )
            )
        failed = interrupted or any(i.status in incomplete for i in items)
        return RecordReply(
            view_id=view.view_id,
            text=text,
            items=items,
            total=total,
            next_cursor=following,
            coverage=EvidenceCoverage.INTERRUPTED
            if failed
            else EvidenceCoverage.EXHAUSTED,
        )

    if cursor and content(start.offset, blocks[0] if blocks else None) != start.content:
        if not interrupted and all(b.status not in incomplete for b in blocks):
            raise SearchCursorError("stale", listing=True)
        return RecordReply(
            view_id=view.view_id,
            text="The rest could not be read for now. Use the same cursor again.",
            total=total,
            next_cursor=cursor,
            coverage=EvidenceCoverage.INTERRUPTED,
        )
    room = math.inf if max_bytes is None else max_bytes
    if not start.offset:
        used, count = 0, 0
        for number, block in enumerate(blocks, start=1):
            used += sent_size(f"{block.text}\n")
            if sent_size(head(start.item + number)) + used > room:
                break
            count = number
        first = head(start.item + count)
        text = "\n".join(
            [*([first] if first else []), *(block.text for block in blocks[:count])]
        )
        if count or (not blocks and sent_size(text) <= room):
            items = [
                ReplyItem(
                    handle=block.handle,
                    status=block.status,
                    documents=list(block.documents),
                    read_evidence_id=block.evidence_id,
                    evidence_id=block.evidence_id,
                )
                for block in blocks[:count]
            ]
            return reply(text, items, start.item + count)
    if not blocks:
        raise ValueError(f"max_bytes {max_bytes} is too small to hold any text")

    block = blocks[0]

    def piece(stop: int) -> str:
        first = (
            f"{head(start.item + 1)} Item {start.item + 1} of {total}, {block.handle}, "
            f"in pieces that join without a gap. Characters {start.offset + 1} to "
            f"{stop} of {len(block.text)}."
        )
        return f"{first.strip()}\n{block.text[start.offset : stop]}"

    low, high = start.offset, len(block.text)
    while low < high:
        middle = (low + high + 1) // 2
        if sent_size(piece(middle)) <= room:
            low = middle
        else:
            high = middle - 1
    if low == start.offset:
        raise ValueError(f"max_bytes {max_bytes} is too small to hold any text")
    low = _good_end(block.text, start.offset, low)
    done = low == len(block.text)
    whole = done and not start.offset
    items = [
        ReplyItem(
            handle=block.handle,
            status=block.status,
            whole=whole,
            documents=list(block.documents),
            read_evidence_id=block.evidence_id,
            evidence_id=block.evidence_id if done else None,
        )
    ]
    if done:
        return reply(piece(low), items, start.item + 1)
    return reply(piece(low), items, start.item, low)


def _good_end(text: str, start: int, stop: int) -> int:
    """Return the last end of a line or a word in a piece, so that no id is cut.

    A line end in the first half would make the piece short, so a word end is taken
    then. The end of the text and a piece without either stay as they are.
    """
    if stop == len(text):
        return stop
    line = text.rfind("\n", start, stop) + 1
    if line > (start + stop) // 2:
        return line
    word = text.rfind(" ", start, stop) + 1
    return word if word > start else stop
