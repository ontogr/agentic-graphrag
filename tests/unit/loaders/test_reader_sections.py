"""Tests for the sections that the text and XML readers put on a Document."""

import io

import pytest

from agrag.common.data_models.document import Document
from agrag.common.data_models.normalization import Normalization
from agrag.loaders.base import ProseLoader
from agrag.loaders.prose import TextLoader, XmlLoader
from agrag.loaders.types import ReadOptions, SourceRef


def _load(loader: ProseLoader, name: str, raw: bytes, **options: object) -> Document:
    source = SourceRef(uri=name, extension="." + name.rsplit(".", 1)[1])
    stream = io.BytesIO(raw)
    return next(iter(loader.load(source, stream, ReadOptions(**options))))


class TestTextSections:
    """A text file is one section whose units are its paragraphs."""

    def test_paragraphs_become_units_that_match_the_text(self) -> None:
        """Each unit is an exact slice of the document text."""
        raw = b"First paragraph.\nSame paragraph.\n\n\n  Second one.  \n\nThird."

        document = _load(TextLoader(), "a.txt", raw)

        (section,) = document.sections
        assert section.heading == ""
        assert section.depth == 0
        assert [u.text for u in section.units] == [
            "First paragraph.\nSame paragraph.",
            "Second one.",
            "Third.",
        ]
        for unit in section.units:
            assert document.text[unit.char_start : unit.char_end] == unit.text

    @pytest.mark.parametrize("ending", ["\n", "\r\n", "\r"], ids=["lf", "crlf", "cr"])
    def test_blank_lines_split_paragraphs_whatever_the_line_ending(
        self, ending: str
    ) -> None:
        """CRLF and CR blank lines split like LF ones when they are kept."""
        raw = ending.join(["first", "", "second", "", ""]).encode()

        document = _load(
            TextLoader(), "a.txt", raw, normalization=Normalization(newline="keep")
        )

        assert [u.text for u in document.sections[0].units] == ["first", "second"]

    def test_blank_text_has_no_sections(self) -> None:
        """A file with no text has nothing to chunk."""
        assert _load(TextLoader(), "a.txt", b" \n\n ").sections == []

    def test_no_sections_when_text_is_not_stored(self) -> None:
        """Units point into the text, so they go when the text goes."""
        document = _load(TextLoader(), "a.txt", b"Some text.", store_text=False)

        assert document.text == ""
        assert document.sections == []


class TestXmlSections:
    """An XML file is read as the text of its elements."""

    def test_tags_are_dropped_and_each_element_is_a_line(self) -> None:
        """The text of nested elements stays in order, one line each."""
        raw = b"<doc><title>Report</title><p>One.</p><p>Two.</p></doc>"

        document = _load(XmlLoader(), "a.xml", raw)

        assert document.text == "Report\nOne.\nTwo."
        assert document.source_format.value == "xml"
        assert [u.text for u in document.sections[0].units] == ["Report\nOne.\nTwo."]

    def test_text_of_a_cdata_section_is_not_kept(self) -> None:
        """The reader documents this limit."""
        document = _load(XmlLoader(), "a.xml", b"<a><![CDATA[hidden]]><b>shown</b></a>")

        assert "hidden" not in document.text
        assert "shown" in document.text
