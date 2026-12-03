"""Record readers: CSV, TSV, JSON Lines, and JSON."""

import csv
import io
import json
from collections.abc import Iterator
from typing import BinaryIO

from pydantic import JsonValue

from agrag.common.data_models.document import Document, SourceFormat
from agrag.loaders.base import RecordLoader
from agrag.loaders.common import (
    build_prose_document,
    build_record_document,
    raw_source_hash,
    read_within_limit,
    source_title,
)
from agrag.loaders.decode import decode_text
from agrag.loaders.errors import MalformedRecordError
from agrag.loaders.types import CsvMode, DecodedText, JsonMode, ReadOptions, SourceRef


class CsvLoader(RecordLoader):
    """Reads CSV and TSV files as one record document per row.

    With ``csv_mode=TABLE`` the loader yields one prose Document for the whole
    source instead.

    Attributes:
        extensions: The ``.csv`` and ``.tsv`` extensions.
    """

    extensions = frozenset({".csv", ".tsv"})

    def load(
        self,
        source: SourceRef,
        stream: BinaryIO,
        read_options: ReadOptions,
        *,
        start_at: int = 0,
    ) -> Iterator[Document]:
        """Yield one record Document per row, or one prose Document for a table.

        Args:
            source: The source to read.
            stream: The open binary stream for the source.
            read_options: The read options. ``csv_delimiter`` overrides the
                separator. ``csv_mode=TABLE`` reads the whole source as one prose
                Document.
            start_at: The record index to resume from.

        Yields:
            One record Document per row in file order, or one prose Document in
            table mode.

        Raises:
            MalformedRecordError: A row fails to parse.
        """
        raw = read_within_limit(stream, source, read_options)
        decoded = decode_text(raw, read_options)
        if read_options.csv_mode == CsvMode.TABLE:
            yield build_prose_document(
                source=source,
                text=decoded.text,
                encoding=decoded.encoding,
                source_format=SourceFormat.CSV,
                loader_name="csv",
                read_options=read_options,
                title=source_title(source),
                source_hash=raw_source_hash(raw),
            )
            return

        delimiter = read_options.csv_delimiter or (
            "\t" if source.extension == ".tsv" else ","
        )
        source_hash = raw_source_hash(raw)
        try:
            reader = csv.DictReader(
                io.StringIO(decoded.text), delimiter=delimiter, strict=True
            )
            for index, row in enumerate(reader):
                if index < start_at:
                    continue
                yield build_record_document(
                    source=source,
                    decoded=decoded,
                    source_format=SourceFormat.CSV,
                    loader_name="csv",
                    read_options=read_options,
                    record_index=index,
                    record=dict(row),
                    source_hash=source_hash,
                    title=str(index),
                )
        except csv.Error as exc:
            raise MalformedRecordError(f"Failed to parse {source.uri}: {exc}") from exc


class JsonlLoader(RecordLoader):
    """Reads JSON Lines files as one document per line.

    A line that holds a JSON object becomes a record Document. A line that holds
    another JSON value becomes a prose Document of its JSON text. With
    ``json_mode=DOCUMENT`` the loader yields one prose Document for the whole
    source.

    Attributes:
        extensions: The ``.jsonl`` and ``.ndjson`` extensions.
    """

    extensions = frozenset({".jsonl", ".ndjson"})

    def load(
        self,
        source: SourceRef,
        stream: BinaryIO,
        read_options: ReadOptions,
        *,
        start_at: int = 0,
    ) -> Iterator[Document]:
        """Yield one Document per non-blank line, or one for the whole source.

        Args:
            source: The source to read.
            stream: The open binary stream for the source.
            read_options: The read options. ``json_mode=DOCUMENT`` reads the whole
                source as one prose Document.
            start_at: The record index to resume from.

        Yields:
            One Document per non-blank line, in file order. A line that is a JSON
            object gives a record Document. A line with any other JSON value gives
            a prose Document.

        Raises:
            MalformedRecordError: A line is not valid JSON.
        """
        raw = read_within_limit(stream, source, read_options)
        decoded = decode_text(raw, read_options)
        if read_options.json_mode == JsonMode.DOCUMENT:
            yield build_prose_document(
                source=source,
                text=decoded.text,
                encoding=decoded.encoding,
                source_format=SourceFormat.JSONL,
                loader_name="jsonl",
                read_options=read_options,
                title=source_title(source),
                source_hash=raw_source_hash(raw),
            )
            return

        source_hash = raw_source_hash(raw)
        record_index = -1
        for line_no, raw_line in enumerate(decoded.text.split("\n")):
            line = raw_line.strip()
            if not line:
                continue
            record_index += 1
            if record_index < start_at:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise MalformedRecordError(
                    f"Failed to parse line {line_no + 1} of {source.uri}: {exc}"
                ) from exc
            yield self._document(
                source, decoded, read_options, record_index, record, source_hash
            )

    @staticmethod
    def _document(  # noqa: PLR0917
        source: SourceRef,
        decoded: DecodedText,
        read_options: ReadOptions,
        index: int,
        record: JsonValue,
        source_hash: str,
    ) -> Document:
        """Build one record Document from a parsed JSON value.

        Args:
            source: The source the record came from.
            decoded: The decoded text and its metadata.
            read_options: The read options.
            index: The 0-based line number.
            record: The parsed JSON value.
            source_hash: The hash of the whole source file.

        Returns:
            The built Document.
        """
        if isinstance(record, dict):
            return build_record_document(
                source=source,
                decoded=decoded,
                source_format=SourceFormat.JSONL,
                loader_name="jsonl",
                read_options=read_options,
                record_index=index,
                record=record,
                source_hash=source_hash,
                title=str(index),
            )
        return build_prose_document(
            source=source,
            text=json.dumps(record, ensure_ascii=False),
            encoding=decoded.encoding,
            source_format=SourceFormat.JSONL,
            loader_name="jsonl",
            read_options=read_options,
            title=str(index),
            source_hash=source_hash,
        )


class JsonLoader(RecordLoader):
    """Reads JSON files, disambiguating arrays from objects.

    Attributes:
        extensions: The ``.json`` extension.
    """

    extensions = frozenset({".json"})

    def load(
        self,
        source: SourceRef,
        stream: BinaryIO,
        read_options: ReadOptions,
        *,
        start_at: int = 0,
    ) -> Iterator[Document]:
        """Yield documents from a JSON source.

        A top-level array becomes one record Document per element, unless ``json_mode``
        is
        ``DOCUMENT``, which yields one prose Document holding the whole array. A
        top-level
        object becomes one prose Document.

        Args:
            source: The source to read.
            stream: The open binary stream for the source.
            read_options: The read options. ``json_mode`` overrides the sniff.
            start_at: The record index to resume from (arrays only).

        Yields:
            One or more Documents, in file order.

        Raises:
            MalformedRecordError: The source is not valid JSON.
        """
        raw = read_within_limit(stream, source, read_options)
        decoded = decode_text(raw, read_options)
        try:
            parsed = json.loads(decoded.text)
        except json.JSONDecodeError as exc:
            raise MalformedRecordError(f"Failed to parse {source.uri}: {exc}") from exc

        source_hash = raw_source_hash(raw)
        if isinstance(parsed, list) and read_options.json_mode != JsonMode.DOCUMENT:
            for index, element in enumerate(parsed):
                if index < start_at:
                    continue
                yield self._element(
                    source, decoded, read_options, index, element, source_hash
                )
            return

        if isinstance(parsed, list):
            text = json.dumps(parsed, ensure_ascii=False)
        elif isinstance(parsed, dict):
            text = (
                str(parsed.get(read_options.text_column))
                if read_options.text_column and read_options.text_column in parsed
                else json.dumps(parsed, ensure_ascii=False)
            )
        else:
            text = json.dumps(parsed, ensure_ascii=False)
        yield build_prose_document(
            source=source,
            text=text,
            encoding=decoded.encoding,
            source_format=SourceFormat.JSON,
            loader_name="json",
            read_options=read_options,
            title=source_title(source),
            source_hash=source_hash,
        )

    @staticmethod
    def _element(  # noqa: PLR0917
        source: SourceRef,
        decoded: DecodedText,
        read_options: ReadOptions,
        index: int,
        element: JsonValue,
        source_hash: str,
    ) -> Document:
        """Build one record Document from a parsed JSON array element.

        Args:
            source: The source the element came from.
            decoded: The decoded text and its metadata.
            read_options: The read options.
            index: The 0-based element position.
            element: The parsed JSON value.
            source_hash: The hash of the whole source file.

        Returns:
            The built Document.
        """
        if isinstance(element, dict):
            return build_record_document(
                source=source,
                decoded=decoded,
                source_format=SourceFormat.JSON,
                loader_name="json",
                read_options=read_options,
                record_index=index,
                record=element,
                source_hash=source_hash,
                title=str(index),
            )
        return build_prose_document(
            source=source,
            text=json.dumps(element, ensure_ascii=False),
            encoding=decoded.encoding,
            source_format=SourceFormat.JSON,
            loader_name="json",
            read_options=read_options,
            title=str(index),
            source_hash=source_hash,
        )
