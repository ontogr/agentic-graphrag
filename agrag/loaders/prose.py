"""Prose readers: plain text and XML."""

import re
from bisect import bisect_right
from collections.abc import Iterator
from typing import BinaryIO

from selectolax.parser import HTMLParser

from agrag.common.data_models.document import Document, SourceFormat
from agrag.loaders.base import ProseLoader
from agrag.loaders.common import (
    EXTENSION_FORMAT,
    build_prose_document,
    raw_source_hash,
    read_within_limit,
    source_title,
    text_sections,
)
from agrag.loaders.decode import decode_text
from agrag.loaders.types import ReadOptions, SourceRef


class TextLoader(ProseLoader):
    """Reads plain-text and log files with original 1-based line ranges.

    Attributes:
        extensions: The ``.txt`` and ``.log`` extensions.
    """

    extensions = frozenset({".txt", ".log"})

    def load(
        self,
        source: SourceRef,
        stream: BinaryIO,
        read_options: ReadOptions,
        *,
        start_at: int = 0,
    ) -> Iterator[Document]:
        """Yield one prose Document from the source.

        Args:
            source: The source to read.
            stream: The open binary stream for the source.
            read_options: The read options for this call.
            start_at: Ignored by prose loaders.

        Yields:
            One Document holding the decoded text.
        """
        raw = read_within_limit(stream, source, read_options)
        decoded = decode_text(raw, read_options)
        source_format = EXTENSION_FORMAT[source.extension]
        sections = text_sections(decoded.text)
        line_starts = [
            match.end() for match in re.finditer(r"\r\n|\r|\n", decoded.text)
        ]
        for section in sections:
            for unit in section.units:
                if unit.char_start is not None and unit.char_end is not None:
                    unit.line_start = bisect_right(line_starts, unit.char_start) + 1
                    unit.line_end = bisect_right(line_starts, unit.char_end - 1) + 1
        yield build_prose_document(
            source=source,
            text=decoded.text,
            encoding=decoded.encoding,
            source_format=source_format,
            loader_name="text",
            read_options=read_options,
            title=source_title(source),
            sections=sections,
            source_hash=raw_source_hash(raw),
        )


class XmlLoader(ProseLoader):
    """Reads an XML file as the text of its elements.

    The loader drops the tags and joins the text it finds with newlines. Text in
    an element with mixed content is split at its child elements. Text inside a
    CDATA section is not kept.

    Attributes:
        extensions: The ``.xml`` extension.
    """

    extensions = frozenset({".xml"})

    def load(
        self,
        source: SourceRef,
        stream: BinaryIO,
        read_options: ReadOptions,
        *,
        start_at: int = 0,
    ) -> Iterator[Document]:
        """Yield one prose Document from the text of the elements.

        Args:
            source: The source to read.
            stream: The open binary stream for the source.
            read_options: The read options for this call.
            start_at: Ignored by prose loaders.

        Yields:
            One Document holding the element text.
        """
        raw = read_within_limit(stream, source, read_options)
        decoded = decode_text(raw, read_options)
        text = HTMLParser(decoded.text).text(separator="\n", strip=True)
        yield build_prose_document(
            source=source,
            text=text,
            encoding=decoded.encoding,
            source_format=SourceFormat.XML,
            loader_name="xml",
            read_options=read_options,
            title=source_title(source),
            sections=text_sections(text),
            source_hash=raw_source_hash(raw),
        )
