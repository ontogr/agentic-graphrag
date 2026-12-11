"""Docling-backed loaders.

``DoclingLoader`` reads Markdown, MDX, HTML, AsciiDoc, DOCX, PPTX and XLSX
without a model. ``DoclingPdfLoader`` reads PDF and image files with the ``docling``
extra. Importing this module does not import the docling library: the loaders import
it when they convert.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Iterator
from contextlib import suppress
from datetime import date, datetime
from importlib.metadata import PackageNotFoundError, version
from typing import TYPE_CHECKING, Any, BinaryIO


if TYPE_CHECKING:
    from docling_core.types.doc import DoclingDocument

from agrag.common.data_models.document import Document, SourceFormat
from agrag.loaders.base import ProseLoader
from agrag.loaders.common import (
    build_prose_document,
    read_within_limit,
    source_title,
)
from agrag.loaders.docling._converters import ocr_choice, pdf_converter, slim_converter
from agrag.loaders.docling._markdown import split_front_matter
from agrag.loaders.docling._mdx import preprocess_mdx
from agrag.loaders.docling._sections import (
    DocumentBody,
    numbered_depths,
    read_body,
    sections_from_docling,
)
from agrag.loaders.docling._source_lines import assign_source_lines
from agrag.loaders.errors import DocumentConversionError, MissingExtraError
from agrag.loaders.types import ReadOptions, SourceRef


class DoclingLoader(ProseLoader):
    """Reads Markdown, MDX, HTML, AsciiDoc, DOCX, PPTX and XLSX files with docling.

    The loader gives a document its sections from the structure that docling finds. It
    reads scalar YAML front matter as metadata and omits MDX imports, exports,
    and component tags outside fenced code. It needs no model or extra. The source
    hash comes from the raw bytes, and the content hash comes from the converted text.

    Attributes:
        extensions: The formats this loader reads.
    """

    _formats: dict[str, SourceFormat] = {
        ".md": SourceFormat.MARKDOWN,
        ".markdown": SourceFormat.MARKDOWN,
        ".mdx": SourceFormat.MARKDOWN,
        ".html": SourceFormat.HTML,
        ".htm": SourceFormat.HTML,
        ".adoc": SourceFormat.ASCIIDOC,
        ".asciidoc": SourceFormat.ASCIIDOC,
        ".docx": SourceFormat.DOCX,
        ".pptx": SourceFormat.PPTX,
        ".xlsx": SourceFormat.XLSX,
    }
    extensions = frozenset(_formats)

    def load(
        self,
        source: SourceRef,
        stream: BinaryIO,
        read_options: ReadOptions,
        *,
        start_at: int = 0,
    ) -> Iterator[Document]:
        """Yield one prose Document parsed by docling.

        Args:
            source: The source to read.
            stream: The open binary stream for the source.
            read_options: The read options.
            start_at: Ignored by prose loaders.

        Yields:
            One Document. When ``read_options.store_text`` is on, its text is the
            docling Markdown export and its sections hold the content; with the flag
            off both are empty. For a Markdown or MDX source, a title set in YAML
            front matter comes first. Otherwise the title is the first heading, or
            the file name, in that order.

        Raises:
            DocumentTooLargeError: The source is larger than the configured byte
                limit.
            MissingExtraError: ``DoclingPdfLoader`` only. A package that docling
                needs is not installed, and the error names the ``docling`` extra.
                It is an ``UnsupportedFormatError``, so SKIP and QUARANTINE treat
                it like an unsupported format.
            ImportError: ``DoclingLoader`` only. A package that docling needs is
                not installed. This is an install problem, not a problem with the
                source, so the walker policies do not catch it.
            DocumentConversionError: Docling or its export failed on the source,
                for any other reason. Walker policies such as SKIP and QUARANTINE
                catch this error.
            ValueError: ``read_options.max_document_bytes`` is not a positive integer.
        """
        raw = read_within_limit(stream, source, read_options)
        source_format = self._formats[source.extension]
        body_bytes, front_matter = raw, {}
        header_line_offset = 0
        try:
            if source_format is SourceFormat.MARKDOWN:
                body_bytes, front_matter = split_front_matter(raw)
                header_line_offset = len(raw[: len(raw) - len(body_bytes)].splitlines())
                if source.extension == ".mdx":
                    body_bytes = preprocess_mdx(body_bytes)
            parsed = self._convert(source, body_bytes)
            text = parsed.export_to_markdown()
        except Exception as exc:
            if isinstance(exc, ImportError):
                if self.extra is None:
                    raise
                raise MissingExtraError(source.extension, self.extra) from exc
            raise DocumentConversionError(
                f"docling could not convert {source.uri}: {exc}"
            ) from exc
        body = read_body(parsed)
        sections = sections_from_docling(body, self._heading_depths(body))
        if source_format in (
            SourceFormat.MARKDOWN,
            SourceFormat.ASCIIDOC,
            SourceFormat.HTML,
        ):
            assign_source_lines(sections, body_bytes, header_line_offset, source.uri)
        try:
            loader_version: str | None = version("docling")
        except PackageNotFoundError:
            try:
                loader_version = version("docling-slim")
            except PackageNotFoundError:
                loader_version = None
        title = front_matter.get("title")
        if not isinstance(title, str):
            title = next(
                (s.heading for s in sections if s.heading), source_title(source)
            )
        metadata = {
            str(key): value.isoformat() if isinstance(value, date) else str(value)
            for key, value in front_matter.items()
            if isinstance(value, (str, int, float, bool, date))
        }
        published_at = None
        if "date" in metadata:
            with suppress(ValueError):
                published_at = datetime.fromisoformat(metadata["date"]).date()
        document = build_prose_document(
            source=source,
            text=text,
            encoding="utf-8",
            source_format=source_format,
            loader_name="docling",
            read_options=read_options,
            title=title,
            sections=sections,
            source_hash=hashlib.sha256(raw).hexdigest(),
            loader_version=loader_version,
        )
        yield document.model_copy(
            update={"metadata": metadata, "published_at": published_at}
        )

    def _convert(self, source: SourceRef, raw: bytes) -> DoclingDocument:
        from docling.datamodel.base_models import DocumentStream  # noqa: PLC0415

        name = (
            source.uri[: -len(source.extension)] + ".md"
            if source.extension == ".mdx"
            else source.uri
        )
        stream = DocumentStream(name=name, stream=io.BytesIO(raw))
        return self._converter(source, raw).convert(stream).document

    def _converter(self, source: SourceRef, raw: bytes) -> Any:
        """Return the docling converter that reads this source."""
        return slim_converter()

    def _heading_depths(self, body: DocumentBody) -> dict[str, int]:
        """Return the heading depths that the document structure does not give."""
        return {}


class DoclingPdfLoader(DoclingLoader):
    """Reads PDF and image files with docling.

    PDF needs the ``docling`` extra, which installs the layout and table models. The
    loader runs OCR on a PDF only where the PDF has no text layer, except for a PDF
    with at least 80% of pages lacking text, which gets full-page OCR. It reads
    heading depth from the bookmarks of the PDF. A PDF with no bookmarks whose
    headings carry dotted numbers gets its depth from the numbers.

    Attributes:
        extensions: The PDF and image formats this loader reads.
        extra: The package extra that installs the models.
        extra_module: The model package that only the extra installs. The core
            docling package is present without the extra, so it cannot prove the
            extra is installed.
    """

    _formats: dict[str, SourceFormat] = {
        ".pdf": SourceFormat.PDF,
        ".png": SourceFormat.IMAGE,
        ".jpg": SourceFormat.IMAGE,
        ".jpeg": SourceFormat.IMAGE,
        ".tif": SourceFormat.IMAGE,
        ".tiff": SourceFormat.IMAGE,
        ".bmp": SourceFormat.IMAGE,
    }
    extensions = frozenset(_formats)
    extra = "docling"
    extra_module = "docling_ibm_models"

    def _converter(self, source: SourceRef, raw: bytes) -> Any:
        """Return the PDF converter, with OCR chosen from the document's text layer."""
        ocr = ocr_choice(raw) if source.extension == ".pdf" else "full"
        return pdf_converter(ocr)

    def _heading_depths(self, body: DocumentBody) -> dict[str, int]:
        """Return heading depths read from the dotted numbers in heading text."""
        return numbered_depths(body)
