"""Helpers that match entity mentions across extractors and locate them in chunks.

``endpoint_key`` and ``mention_key`` normalize mention text for comparison.
``locate_mentions`` finds where each reported mention sits in the chunk text,
so the code, not the model, sets the offsets.
"""

import re
from collections.abc import Sequence
from pathlib import PurePosixPath

from agrag.common.data_models.document import SourceName
from agrag.loaders.records import CsvLoader, JsonlLoader, JsonLoader


_RECORD_EXTENSIONS = (
    CsvLoader.extensions | JsonlLoader.extensions | JsonLoader.extensions
)


def source_name(
    title: str | None, uri: str | None, document_key: str | None
) -> SourceName | None:
    """Identify one document without exposing its directory or a shared file name.

    Args:
        title: The loader's title, if available.
        uri: The source location.
        document_key: The stable key, with a record suffix for multi-record files.

    Returns:
        The cleaned name, or None when neither field identifies this document.
    """
    if title and title.strip() == "inline":
        title = None
    if uri and (
        uri.startswith("inline://")
        or (document_key and document_key.startswith(f"{uri}:"))
    ):
        uri = None
    name = SourceName(title=title, file_name=uri)
    # A custom key can hide the record suffix. Whole-file reads of these
    # formats use the file name itself as the title.
    if (
        name.file_name
        and name.title
        and name.title != name.file_name
        and PurePosixPath(name.file_name).suffix.lower() in _RECORD_EXTENSIONS
    ):
        return SourceName(title=name.title, file_name=None)
    return name if name.title or name.file_name else None


def endpoint_key(text: str) -> str:
    """Return the key that matches two mentions of the same entity.

    The key folds case and collapses runs of whitespace, so ``"Acme  Corp"``
    and ``"acme corp"`` give the same key.

    Args:
        text: The surface text of a mention.

    Returns:
        The normalized key of the mention.
    """
    return " ".join(text.casefold().split())


def mention_key(text: str) -> str:
    """Return text with every run of whitespace collapsed to one space.

    Chunks keep the line breaks of their source, while a model usually
    answers on one line. Comparing by this key lets both spellings match.

    Args:
        text: A mention as the model wrote it, or as the chunk holds it.

    Returns:
        The text without leading or trailing space and with single spaces
        between words. Empty when text holds only whitespace.
    """
    return " ".join(text.split())


def occurrences(key: str, chunk_text: str) -> list[tuple[int, int]]:
    """Return the (start, end) of the name in each whole-word match of key.

    Both edges need a non-word neighbor, even when the mention edge is
    punctuation, so "U.S." does not match inside "U.S.A.". Underscores are word
    characters, so Markdown emphasis ("_Name_", "__Name__") is allowed as the
    same number of underscores on both sides, and the span excludes it.

    Args:
        key: The mention text, with single spaces between words.
        chunk_text: The text to search.

    Returns:
        The span of each match, in order of appearance.
    """
    body = r"\s+".join(re.escape(word) for word in key.split(" "))
    pattern = r"(?<!\w)(?P<emphasis>_{0,3})(?P<name>" + body + r")(?P=emphasis)(?!\w)"
    return [match.span("name") for match in re.finditer(pattern, chunk_text)]


def quoted_text(quote: str, chunk_text: str) -> str:
    """Return a quote as the chunk writes it, or "" when the chunk does not hold it.

    Args:
        quote: The words a model says it copied.
        chunk_text: The text the model read.

    Returns:
        The matching text of the chunk on one line.
    """
    key = mention_key(quote)
    spans = occurrences(key, chunk_text) if key else []
    return mention_key(chunk_text[slice(*spans[0])]) if spans else ""


def locate_mentions(
    mentions: Sequence[tuple[str, str]], chunk_text: str
) -> list[tuple[int, int] | None]:
    """Return the span in chunk_text of each reported (label, text) mention.

    The model reports names and labels only, so code finds the offsets. A
    mention matches the chunk text case-sensitively, at word boundaries, and
    across any whitespace run. The n-th time the same label and text appear
    in ``mentions``, the result is the n-th occurrence in the chunk; a
    listing past the last occurrence has no span. Two labels on one text
    share the same occurrence, so a name that is both a product and a
    company keeps both labels on one span.

    Args:
        mentions: The model's (label, text) pairs, in answer order.
        chunk_text: The text the model read.

    Returns:
        One entry per mention, in the same order. ``None`` marks a mention
        whose text is empty, is absent from chunk_text, or repeats a text
        the chunk holds fewer times.
    """
    found_by_key: dict[str, list[tuple[int, int]]] = {}
    listed: dict[tuple[str, str], int] = {}
    spans: list[tuple[int, int] | None] = []
    for label, text in mentions:
        key = mention_key(text)
        if not key:
            spans.append(None)
            continue
        if key not in found_by_key:
            found_by_key[key] = occurrences(key, chunk_text)
        nth = listed.get((label, key), 0)
        listed[(label, key)] = nth + 1
        found = found_by_key[key]
        spans.append(found[nth] if nth < len(found) else None)
    return spans
