"""Tests for the sections that the docling loader builds from real small files."""

import hashlib
import io
from pathlib import Path

import pytest

from agrag.common.data_models.document import Document, SourceFormat, UnitKind
from agrag.loaders.docling.loader import DoclingLoader
from agrag.loaders.types import ReadOptions, SourceRef


pytest.importorskip("docling")

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str, uri: str | None = None, **options: object) -> Document:
    path = FIXTURES / name
    source = SourceRef(uri=uri or name, extension=Path(uri or name).suffix)
    stream = io.BytesIO(path.read_bytes())
    return next(iter(DoclingLoader().load(source, stream, ReadOptions(**options))))


def _outline(document: Document) -> list[tuple[int, str]]:
    return [(section.depth, section.heading) for section in document.sections]


class TestDoclingSections:
    """Real conversions preserve structure across supported formats."""

    def test_headings_nest_by_level(self) -> None:
        """A heading sits under the nearest shallower heading."""
        document = _load("structured.md")

        assert _outline(document) == [
            (0, "Platform Guide"),
            (1, "Setup"),
            (2, "Requirements"),
            (3, "Python"),
            (3, "Node"),
            (2, "Install"),
            (1, "Usage"),
            (1, "Setext Heading"),
            (1, "Appendix"),
        ]
        assert [s.parent for s in document.sections] == [
            None,
            0,
            1,
            2,
            2,
            1,
            0,
            0,
            0,
        ]
        assert document.title == "Structured Doc"
        assert document.metadata == {"title": "Structured Doc"}
        assert document.source_format.value == "markdown"
        assert document.loader_name == "docling"
        raw = (FIXTURES / "structured.md").read_bytes()
        assert (
            document.content_hash == hashlib.sha256(document.text.encode()).hexdigest()
        )
        assert document.source_hash == hashlib.sha256(raw).hexdigest()

    @pytest.mark.parametrize("suffix", ["markdown", "mdx"])
    def test_markdown_suffixes_keep_sections(self, suffix: str) -> None:
        """Markdown and MDX suffixes preserve Markdown section structure."""
        document = _load("structured.md", uri=f"notes.{suffix}")

        assert document.sections
        assert document.source_format.value == "markdown"

    @pytest.mark.parametrize("name", ["structured.html", "structured.xlsx"])
    def test_sections_have_content(self, name: str) -> None:
        """HTML and spreadsheet sections contain at least one unit."""
        assert any(section.units for section in _load(name).sections)

    def test_a_table_unit_has_rows(self) -> None:
        """The docx fixture holds one table. Its rows are kept as text."""
        document = _load("structured.docx")

        tables = [
            u for s in document.sections for u in s.units if u.kind == UnitKind.TABLE
        ]
        assert not any(u.pages for s in document.sections for u in s.units)
        assert len(tables) == 1
        assert len(tables[0].rows) >= 2
        assert all(isinstance(cell, str) for row in tables[0].rows for cell in row)

    def test_slide_content_keeps_its_page(self) -> None:
        """A presentation unit identifies its slide."""
        slides = _load("structured.pptx")

        assert any(u.pages for s in slides.sections for u in s.units)

    def test_adoc_file_gives_nested_sections_with_content(self) -> None:
        """Headings nest and units hold the section text."""
        document = _load("../../fixtures/sample.adoc", uri="sample.adoc")

        assert document.source_format == SourceFormat.ASCIIDOC
        assert [(s.heading, s.depth) for s in document.sections] == [
            ("Sample Guide", 0),
            ("Setup", 1),
            ("Details", 2),
        ]
        assert document.sections[2].parent == 1
        assert all(s.units for s in document.sections)

    def test_text_is_not_stored_when_the_option_is_off(self) -> None:
        """The sections go with the text, as for every other loader."""
        document = _load("structured.md", store_text=False)

        assert document.text == ""
        assert document.sections == []
