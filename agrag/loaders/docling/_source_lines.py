"""Match Docling units to source line spans."""

import logging
import re
from bisect import bisect_left
from collections import defaultdict

from agrag.common.data_models.document import DocumentSection, Unit


def _tokens(text: str) -> list[tuple[str, int]]:
    newlines = [match.end() - 1 for match in re.finditer(r"\r\n|\r|\n", text)]
    return [
        (match.group().casefold(), bisect_left(newlines, match.start()) + 1)
        for match in re.finditer(r"[^\W_]+", text)
    ]


def _unit_text(unit: Unit) -> str:
    if unit.rows:
        return " ".join(cell for row in unit.rows for cell in row)
    return unit.text


# Source markup such as link targets adds a few tokens between the words of a unit.
_MAX_SOURCE_GAP = 8


def _chain_end(
    unit_tokens: list[str],
    positions_by_token: dict[str, list[int]],
    start: int,
) -> int | None:
    """Return the source index of the last unit token, or None if the chain breaks."""
    end = start
    for token in unit_tokens[1:]:
        positions = positions_by_token.get(token, [])
        index = bisect_left(positions, end + 1)
        if index == len(positions) or positions[index] - end - 1 > _MAX_SOURCE_GAP:
            return None
        end = positions[index]
    return end


def _match_span(
    unit_tokens: list[str],
    positions_by_token: dict[str, list[int]],
    cursor: int,
) -> tuple[int, int] | None:
    """Return the tightest source token span for a unit at or after the cursor.

    Every start of the unit's first token is tried, and the shortest span wins, so
    a repeated word in an earlier heading does not stretch the match.
    """
    starts = positions_by_token.get(unit_tokens[0], [])
    best: tuple[int, int] | None = None
    for start in starts[bisect_left(starts, cursor) :]:
        # Only a start inside the first match can be a tighter reading of it. A
        # later one is another copy of the same words.
        if best is not None and start > best[1]:
            break
        end = _chain_end(unit_tokens, positions_by_token, start)
        if end is None:
            continue
        if best is None or end - start < best[1] - best[0]:
            best = (start, end)
        if end - start + 1 == len(unit_tokens):
            break
    return best


def assign_source_lines(
    sections: list[DocumentSection],
    source: bytes,
    header_line_offset: int,
    source_uri: str | None = None,
) -> None:
    """Assign source line spans by matching unit tokens in reading order.

    A unit that cannot be matched leaves the source cursor unchanged, allowing
    later units to match the same source region.
    """
    text = source.decode("utf-8", errors="replace")
    source_tokens = _tokens(text)
    positions_by_token: dict[str, list[int]] = defaultdict(list)
    for index, (token, _) in enumerate(source_tokens):
        positions_by_token[token].append(index)

    cursor = 0
    total = 0
    unmatched = 0

    for section in sections:
        for unit in section.units:
            total += 1
            unit_tokens = [token for token, _ in _tokens(_unit_text(unit))]
            if not unit_tokens:
                unmatched += 1
                continue

            match = _match_span(unit_tokens, positions_by_token, cursor)
            if match is None:
                unmatched += 1
                continue
            start, end = match
            unit.line_start = source_tokens[start][1] + header_line_offset
            unit.line_end = source_tokens[end][1] + header_line_offset
            cursor = end + 1

    logging.getLogger(__name__).debug(
        "Unmatched source lines for %d/%d units in %s",
        unmatched,
        total,
        source_uri or "document",
    )
