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

