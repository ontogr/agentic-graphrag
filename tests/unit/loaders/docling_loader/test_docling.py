"""Tests for the docling loaders with mocked conversion.

The tests mock the converter so they run fast and without models or the network. The
integration suite runs the real PDF pipeline, and ``test_docling_sections.py`` runs
the real converter on small files that need no model.
"""

from io import BytesIO
from unittest.mock import patch

import pytest


pytest.importorskip("docling")

from docling_core.types.doc import (  # noqa: E402
    BoundingBox,
    CoordOrigin,
    DocItemLabel,
    DoclingDocument,
    ProvenanceItem,
    Size,
)

from agrag.common.data_models.document import Unit  # noqa: E402
from agrag.loaders.docling.loader import DoclingLoader, DoclingPdfLoader  # noqa: E402
from agrag.loaders.errors import (  # noqa: E402
    DocumentConversionError,
    DocumentTooLargeError,
    MissingExtraError,
)
from agrag.loaders.types import ReadOptions, SourceRef  # noqa: E402


pytestmark = pytest.mark.filterwarnings("ignore::UserWarning")

_RAW = b"# Title\n\nbody"


def _source(uri: str = "doc.md", size: int | None = len(_RAW)) -> SourceRef:
    return SourceRef(uri=uri, extension="." + uri.rsplit(".", 1)[1], byte_size=size)


class TestSourceLimits:
    """The loader refuses a source over the byte limit before it converts."""

    @pytest.mark.parametrize(
        "size", [len(_RAW), None], ids=["reported-size", "unknown-size"]
    )
    def test_oversized_source_raises_before_conversion(self, size: int | None) -> None:
        """A source over the limit never reaches the converter, sized or not."""
        with patch("agrag.loaders.docling.loader.slim_converter") as converter:
            read_options = ReadOptions(max_document_bytes=len(_RAW) - 1)
            with pytest.raises(DocumentTooLargeError):
                list(
                    DoclingLoader().load(
                        _source(size=size), BytesIO(_RAW), read_options
                    )
                )

        converter.assert_not_called()

    @pytest.mark.parametrize("limit", [0, -1, True])
    def test_rejects_a_limit_that_is_not_a_positive_integer(self, limit: int) -> None:
        """A bad limit is a caller error, not a conversion error."""
        read_options = ReadOptions(max_document_bytes=limit)

        with pytest.raises(ValueError, match="positive integer"):
            list(DoclingLoader().load(_source(), BytesIO(_RAW), read_options))


class TestConversionFailure:
    """Any failure while docling converts a source is an ingestion error."""

    @pytest.mark.parametrize("error", ["conversion", "os", "other"])
    def test_a_failed_conversion_raises_document_conversion_error(
        self, error: str
    ) -> None:
        """Walker policies such as SKIP catch only the wrapped error."""
        from docling.exceptions import ConversionError  # noqa: PLC0415

        failure = {
            "conversion": ConversionError("no model"),
            "os": OSError("disk"),
            "other": RuntimeError("model download failed"),
        }[error]
        with patch("agrag.loaders.docling.loader.slim_converter") as converter:
            converter.return_value.convert.side_effect = failure
            with pytest.raises(DocumentConversionError):
                list(DoclingLoader().load(_source(), BytesIO(_RAW), ReadOptions()))

    def test_a_failed_export_raises_document_conversion_error(self) -> None:
        """A failure after the conversion still counts as a conversion failure."""
        with patch("agrag.loaders.docling.loader.slim_converter") as converter:
            document = converter.return_value.convert.return_value.document
            document.export_to_markdown.side_effect = RuntimeError("export failed")
            with pytest.raises(DocumentConversionError):
                list(DoclingLoader().load(_source(), BytesIO(_RAW), ReadOptions()))

    def test_a_section_building_bug_propagates_unwrapped(self) -> None:
        """A failure after the export is not reported as a conversion failure."""
        with patch("agrag.loaders.docling.loader.slim_converter") as converter:
            document = converter.return_value.convert.return_value.document
            document.export_to_markdown.return_value = ""
            document.iterate_items.side_effect = KeyError("section bug")
            with pytest.raises(KeyError, match="section bug"):
                list(DoclingLoader().load(_source(), BytesIO(_RAW), ReadOptions()))

    def test_a_missing_pdf_package_names_the_extra(self) -> None:
        """The PDF loader without its extra says which extra to install."""
        pdf = b"%PDF-1.4 fake"
        with (
            patch("agrag.loaders.docling.loader.ocr_choice", return_value="off"),
            patch(
                "agrag.loaders.docling.loader.pdf_converter",
                side_effect=ImportError("No module named docling_ibm_models"),
            ),
            pytest.raises(MissingExtraError, match="docling"),
        ):
            list(
                DoclingPdfLoader().load(
                    _source("doc.pdf", len(pdf)), BytesIO(pdf), ReadOptions()
                )
            )

    def test_a_broken_core_install_is_not_hidden_as_a_conversion_error(self) -> None:
        """A missing package is an install problem that SKIP must not swallow."""
        with (
            patch(
                "agrag.loaders.docling.loader.slim_converter",
                side_effect=ImportError("broken"),
            ),
            pytest.raises(ImportError, match="broken") as raised,
        ):
            list(DoclingLoader().load(_source(), BytesIO(_RAW), ReadOptions()))

        assert not isinstance(raised.value, DocumentConversionError)


class TestPageBoxes:
    """Page boxes use a top-left origin."""

    def _units(self, box: BoundingBox, page_no: int = 1) -> list[Unit]:
        """Load a one-paragraph document whose page 1 is 200 points high."""
        doc = DoclingDocument(name="t")
        doc.add_page(page_no=1, size=Size(width=100, height=200))
        doc.add_text(
            label=DocItemLabel.TEXT,
            text="x",
            prov=ProvenanceItem(page_no=page_no, bbox=box, charspan=(0, 1)),
        )
        with patch("agrag.loaders.docling.loader.pdf_converter") as converter:
            converter.return_value.convert.return_value.document = doc
            source = _source("scan.png", 1)
            (document,) = DoclingPdfLoader().load(source, BytesIO(b"x"), ReadOptions())
        return [unit for section in document.sections for unit in section.units]

    @pytest.mark.parametrize(
        ("box", "expected"),
        [
            (
                BoundingBox(
                    l=10, t=190, r=50, b=150, coord_origin=CoordOrigin.BOTTOMLEFT
                ),
                (10, 10, 50, 50),
            ),
            (
                BoundingBox(l=1, t=2, r=3, b=4, coord_origin=CoordOrigin.TOPLEFT),
                (1, 2, 3, 4),
            ),
        ],
        ids=["bottom-left-is-flipped", "top-left-is-kept"],
    )
    def test_a_box_is_given_from_the_top_left(
        self, box: BoundingBox, expected: tuple[int, int, int, int]
    ) -> None:
        """A bottom-left box is flipped with the page height."""
        (unit,) = self._units(box)

        span = unit.pages[0].bbox
        assert (span.x0, span.y0, span.x1, span.y1) == expected

    def test_a_bottom_left_box_on_an_unknown_page_is_left_out(self) -> None:
        """The flip needs the page height, so the span is dropped."""
        box = BoundingBox(l=10, t=190, r=50, b=150, coord_origin=CoordOrigin.BOTTOMLEFT)

        (unit,) = self._units(box, page_no=7)

        assert unit.pages == []
