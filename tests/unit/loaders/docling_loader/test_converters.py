"""Tests for the OCR setting and the converter reuse of the docling loaders.

Docling's ``DocumentConverter`` is replaced with a recording stand-in, so no model
is loaded and nothing is converted.
"""

import io
from pathlib import Path
from types import SimpleNamespace

import pytest

from agrag.loaders.docling._converters import clear_converters
from agrag.loaders.docling.loader import DoclingLoader, DoclingPdfLoader
from agrag.loaders.types import ReadOptions, SourceRef


pytest.importorskip("docling")

TEXT_PDF = (Path(__file__).parent / "fixtures" / "with_text.pdf").read_bytes()


def _scanned_page() -> bytes:
    """Return a one-page PDF that holds an image and no text."""
    image = pytest.importorskip("PIL.Image")
    buffer = io.BytesIO()
    image.new("RGB", (200, 200), "white").save(buffer, format="PDF")
    return buffer.getvalue()


def _join(*files: bytes) -> bytes:
    """Return one PDF with the pages of all the files, in order."""
    pdfium = pytest.importorskip("pypdfium2")
    merged = pdfium.PdfDocument.new()
    for raw in files:
        merged.import_pages(pdfium.PdfDocument(raw))
    buffer = io.BytesIO()
    merged.save(buffer)
    return buffer.getvalue()


def _page_count(raw: bytes) -> int:
    """Return the number of pages in a PDF."""
    pdfium = pytest.importorskip("pypdfium2")
    return len(pdfium.PdfDocument(raw))


@pytest.fixture
def converters(monkeypatch: pytest.MonkeyPatch):
    """Record every converter that is built and the OCR setting of each conversion."""
    from docling.datamodel.base_models import InputFormat  # noqa: PLC0415
    from docling_core.types.doc import DoclingDocument  # noqa: PLC0415

    log = SimpleNamespace(built=0, ocr=[])

    class RecordingConverter:
        def __init__(self, format_options: dict | None = None) -> None:
            log.built += 1
            self._format_options = format_options

        def convert(self, stream: object) -> SimpleNamespace:
            if self._format_options is not None:
                options = self._format_options[InputFormat.PDF].pipeline_options
                mode = options.ocr_options.mode.value if options.do_ocr else "off"
                log.ocr.append(mode)
            return SimpleNamespace(document=DoclingDocument(name="t"))

    monkeypatch.setattr(
        "docling.document_converter.DocumentConverter", RecordingConverter
    )
    clear_converters()
    yield log
    clear_converters()


def _load(loader: DoclingLoader, uri: str, raw: bytes) -> None:
    source = SourceRef(uri=uri, extension=Path(uri).suffix)
    list(loader.load(source, io.BytesIO(raw), ReadOptions()))


class TestOcrAndConverterReuse:
    """OCR follows the pages without a text layer, and converters are reused."""

    def test_pdf_ocr_follows_pages_without_text_and_converters_are_reused(
        self, converters: SimpleNamespace
    ) -> None:
        """At 80% of pages without text a PDF gets full-page OCR."""
        pages = _page_count(TEXT_PDF)
        scan = _scanned_page()
        pdfs = [
            TEXT_PDF,
            scan,
            _join(TEXT_PDF, scan),
            _join(TEXT_PDF, *[scan] * (4 * pages)),
            _join(TEXT_PDF, *[scan] * (3 * pages)),
        ]

        for raw in pdfs:
            _load(DoclingPdfLoader(), "a.pdf", raw)

        assert converters.ocr == ["off", "full_page", "default", "full_page", "default"]
        assert converters.built == 3

    def test_files_that_need_no_model_share_one_converter(
        self, converters: SimpleNamespace
    ) -> None:
        """The converter is built once per process, not once per file."""
        _load(DoclingLoader(), "a.md", b"one")
        _load(DoclingLoader(), "b.md", b"two")

        assert converters.built == 1
