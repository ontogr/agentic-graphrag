"""Tests for the Markdown and MDX loader with the real docling converter."""

import io

from agrag.common.data_models.document import Document, Unit
from agrag.loaders.docling.loader import DoclingLoader
from agrag.loaders.types import ReadOptions, SourceRef


def _load(uri: str, extension: str, raw: bytes):
    source = SourceRef(uri=uri, extension=extension)
    return next(iter(DoclingLoader().load(source, io.BytesIO(raw), ReadOptions())))


def _units_by_text(document: Document) -> dict[str, Unit]:
    return {unit.text: unit for section in document.sections for unit in section.units}


def test_front_matter_with_an_impossible_date_stays_in_the_body() -> None:
    """Load the file and leave a front matter block with an invalid date in the body."""
    document = _load(
        "impossible.md",
        ".md",
        b"---\ntitle: Impossible\ndate: 2024-02-30\n---\n# Heading\n\n"
        b"Body text stays.\n",
    )

    assert document.published_at is None
    assert document.metadata == {}
    assert "2024-02-30" in document.text
    assert "Body text stays." in document.text


def test_mdx_inline_and_indented_code_keeps_component_like_text() -> None:
    """Keep JSX-like tags inside code spans and indented code blocks."""
    document = _load(
        "guide.mdx",
        ".mdx",
        b"Use `<Note/>` here.\n\n    <Note/>\n\nReal <Note/> here.\n",
    )

    assert "`<Note/>`" in document.text
    assert document.text.count("<Note/>") == 2


def test_unit_lines_ignore_repeated_words_in_an_earlier_heading() -> None:
    """Match a paragraph to its own lines when a heading repeats its words."""
    document = _load(
        "notes.md",
        ".md",
        b"# Install notes\n\nInstall the connector.\n",
    )

    [unit] = [unit for section in document.sections for unit in section.units]
    assert unit.text == "Install the connector."
    assert (unit.line_start, unit.line_end) == (3, 3)


def test_mdx_lines_point_at_the_original_file_past_front_matter_and_imports() -> None:
    """Report line numbers of the original file after front matter and imports."""
    document = _load(
        "guide.mdx",
        ".mdx",
        b"---\ntitle: Guide\n---\n"
        b"import Note from './note'\n\n"
        b'<Callout\n  kind="warn">\n'
        b"Read the first paragraph.\n"
        b"</Callout>\n\n"
        b"Read the second paragraph.\n",
    )

    units = _units_by_text(document)
    first = units["Read the first paragraph."]
    second = units["Read the second paragraph."]
    assert (first.line_start, first.line_end) == (8, 8)
    assert (second.line_start, second.line_end) == (11, 11)


def test_unit_lines_keep_a_linked_sentence_apart_from_a_later_plain_copy() -> None:
    """Match a sentence with a link to its own line, not to a later plain copy."""
    document = _load(
        "release.html",
        ".html",
        b"<html><body>\n"
        b'<p>See the <span class="note">release guide</span> before shipping.</p>\n'
        b"<p>Filler text sits here.</p>\n"
        b"<p>See the release guide before shipping.</p>\n"
        b"</body></html>\n",
    )

    lines = [
        (unit.text, unit.line_start, unit.line_end)
        for section in document.sections
        for unit in section.units
    ]
    assert [(start, end) for _, start, end in lines] == [(2, 2), (3, 3), (4, 4)], lines
