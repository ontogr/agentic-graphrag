"""Shared text normalization used across resolution and merge-key computation."""

import re


_ABBREVIATIONS = frozenset(
    {
        "Mr",
        "Mrs",
        "Ms",
        "Dr",
        "Prof",
        "St",
        "Jr",
        "Sr",
        "Mt",
        "No",
        "Co",
        "Inc",
        "Ltd",
        "Gen",
        "Gov",
        "Col",
        "Capt",
        "Lt",
        "Sgt",
        "Maj",
        "Rev",
        "Hon",
        "Messrs",
        "vs",
        "etc",
        "Fig",
        "Vol",
        "Ch",
        "Sec",
        "Dept",
        "Corp",
        "Ave",
        "Rd",
        "Jan",
        "Feb",
        "Mar",
        "Apr",
        "Jun",
        "Jul",
        "Aug",
        "Sep",
        "Sept",
        "Oct",
        "Nov",
        "Dec",
    }
)

_BLOCK_PATTERN = re.compile(r"\S(?:.*?\S)?(?=\s*\n\s*\n|\s*\Z)", re.S)
_SENTENCE_END_PATTERN = re.compile(
    r"[.!?][\"\u201d\u2019')\]_]*(?=\s+[A-Z0-9\u201c\"\u2018'_(\[])"
)
_WORD_BEFORE_END_PATTERN = re.compile(r"(\w+)[.!?][\"\u201d\u2019')\]_]*$")


def normalize_text(text: str) -> str:
    """Return text case-folded, with every whitespace run as one space.

    Args:
        text: The text to normalize.

    Returns:
        The case-folded text, with words separated by single spaces.
    """
    return " ".join(text.casefold().split())


def sentence_spans(text: str) -> list[tuple[int, int]]:
    """Return the character offsets of each sentence in text, in order.

    A blank line always ends a sentence. Inside a block, a sentence ends at
    ``.``, ``!`` or ``?`` (with optional closing quotes or brackets) followed
    by whitespace and a capital letter, digit or opening quote. A period after
    a known abbreviation such as ``Mr`` or a single capital initial does not
    end a sentence.

    Spans never include surrounding whitespace. Each span is half-open, so
    ``text[start:end]`` gives the sentence.

    Args:
        text: The text to split.

    Returns:
        A list of ``(start, end)`` offsets. Empty or all-whitespace text gives
        an empty list.
    """
    spans: list[tuple[int, int]] = []
    for block in _BLOCK_PATTERN.finditer(text):
        block_start, block_end = block.span()
        block_text = text[block_start:block_end]
        cuts: list[int] = []
        for match in _SENTENCE_END_PATTERN.finditer(block_text):
            words = _WORD_BEFORE_END_PATTERN.findall(block_text[: match.end()])
            word = words[-1] if words else ""
            if word in _ABBREVIATIONS or (len(word) == 1 and word.isupper()):
                continue
            cuts.append(block_start + match.end())
        piece_starts = [block_start, *cuts]
        piece_ends = [*cuts, block_end]
        for piece_start, piece_end in zip(piece_starts, piece_ends, strict=True):
            piece = text[piece_start:piece_end]
            if not piece.strip():
                continue
            leading = len(piece) - len(piece.lstrip())
            spans.append((piece_start + leading, piece_end))
    return spans


def numbered_sentences(text: str) -> str:
    """Return the sentences of text as numbered lines such as ``[1] First.``.

    Each line holds one sentence from ``sentence_spans`` with every run of
    whitespace collapsed to one space. Numbers are 1-based. A sentence number
    ``n`` maps back to ``sentence_spans(text)[n - 1]``.

    Args:
        text: The text to split and number.

    Returns:
        The numbered sentences joined with newlines. Empty or all-whitespace
        text gives an empty string.
    """
    return "\n".join(
        f"[{number}] {' '.join(text[start:end].split())}"
        for number, (start, end) in enumerate(sentence_spans(text), start=1)
    )
