"""Match Docling units to source line spans."""

import logging
import re
from bisect import bisect_left

from agrag.common.data_models.document import DocumentSection, Unit


def _tokens(text: str) -> list[tuple[str, int]]:
    newlines = [index for index, char in enumerate(text) if char == "\n"]
    return [
        (match.group().casefold(), bisect_left(newlines, match.start()) + 1)
        for match in re.finditer(r"[^\W_]+", text)
    ]


def _unit_text(unit: Unit) -> str:
    if unit.rows:
        return " ".join(cell for row in unit.rows for cell in row)
    return unit.text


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

            match_start = None
            match_end = None
            candidate = 0
            for index in range(cursor, len(source_tokens)):
                if source_tokens[index][0] == unit_tokens[candidate]:
                    if match_start is None:
                        match_start = index
                    candidate += 1
                    if candidate == len(unit_tokens):
                        match_end = index
                        break

            if match_start is None or match_end is None:
                unmatched += 1
                continue

            unit.line_start = source_tokens[match_start][1] + header_line_offset
            unit.line_end = source_tokens[match_end][1] + header_line_offset
            cursor = match_end + 1

    logging.getLogger(__name__).debug(
        "Matched source lines for %d/%d units in %s",
        total - unmatched,
        total,
        source_uri or "document",
    )
