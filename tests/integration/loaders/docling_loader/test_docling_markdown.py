"""Tests for the Markdown and MDX loader with the real docling converter."""

import io

from agrag.loaders.docling.loader import DoclingLoader
from agrag.loaders.types import ReadOptions, SourceRef


def _load(uri: str, extension: str, raw: bytes):
    source = SourceRef(uri=uri, extension=extension)
    return next(iter(DoclingLoader().load(source, io.BytesIO(raw), ReadOptions())))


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
