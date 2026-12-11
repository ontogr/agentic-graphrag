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

            match_start = None
            next_position = cursor
            for token in unit_tokens:
                positions = positions_by_token.get(token, [])
                candidate = bisect_left(positions, next_position)
                if candidate == len(positions):
                    unmatched += 1
                    break
                position = positions[candidate]
                if match_start is None:
                    match_start = position
                next_position = position + 1
            else:
                if match_start is not None:
                    unit.line_start = source_tokens[match_start][1] + header_line_offset
                    unit.line_end = (
                        source_tokens[next_position - 1][1] + header_line_offset
                    )
                    cursor = next_position

    logging.getLogger(__name__).debug(
        "Unmatched source lines for %d/%d units in %s",
        unmatched,
        total,
        source_uri or "document",
    )
