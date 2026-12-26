"""Tests for the heading depth that the PDF loader reads from dotted numbers."""

import io
from unittest.mock import patch

import pytest


pytest.importorskip("docling")

from docling_core.types.doc import DoclingDocument  # noqa: E402

from agrag.loaders.docling.loader import DoclingPdfLoader  # noqa: E402
from agrag.loaders.types import ReadOptions, SourceRef  # noqa: E402


def _depths(headings: list[tuple[str, int]]) -> list[int]:
    """Load a document with these (heading, level) pairs and return the depths."""
    doc = DoclingDocument(name="t")
    for text, level in headings:
        doc.add_heading(text=text, level=level)
    with patch("agrag.loaders.docling.loader.pdf_converter") as converter:
        converter.return_value.convert.return_value.document = doc
        source = SourceRef(uri="scan.png", extension=".png")
        (document,) = DoclingPdfLoader().load(source, io.BytesIO(b"x"), ReadOptions())
    return [section.depth for section in document.sections]


class TestNumberedHeadingDepths:
    """Numbering is used only when it is the one signal."""

    def test_only_a_leading_dotted_number_sets_the_depth(self) -> None:
        """The depth is the count of dotted parts; other headings stay at 1."""
        headings = {
            "Abstract": 1,
            "1 Introduction": 1,
            "2.1 Training Deep Networks": 2,
            "5.4.1 Optimal Architecture": 3,
            "3. Methods": 1,
            "4) Results": 1,
            "110th": 1,
            "Figure 1.1. Overview": 1,
            "A Contributions": 1,
        }

        depths = _depths([(heading, 1) for heading in headings])

        assert depths == list(headings.values())

    @pytest.mark.parametrize(
        "headings",
        [
            [("1 A", 1), ("1.1 B", 1), ("2.1 C", 2)],
            [("Intro", 1), ("Body", 1), ("1.1 Notes", 1), ("Summary", 1)],
            [("1 A", 1), ("1.1 B", 1)],
        ],
        ids=["has-bookmark", "mostly-unnumbered", "too-few"],
    )
    def test_numbering_is_ignored_when_it_cannot_be_trusted(
        self, headings: list[tuple[str, int]]
    ) -> None:
        """A bookmark level, few numbers or few headings turn numbering off."""
        assert _depths(headings) == [level for _, level in headings]
