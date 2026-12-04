"""Tests for the PDF loader with the real docling models.

The first run downloads the layout and table models, which takes a few minutes and
needs the network.
"""

import io
from pathlib import Path

import pytest

from agrag.chunking import Chunker
from agrag.common.data_models.document import Document, UnitKind
from agrag.common.data_models.provenance import PageProvenance
from agrag.loaders.docling.loader import DoclingPdfLoader
from agrag.loaders.types import ReadOptions, SourceRef


pytest.importorskip("docling_ibm_models")

BOOKMARKED = Path(__file__).parent / "fixtures" / "bookmarked.pdf"


def _load(path: Path) -> Document:
    source = SourceRef(uri=path.name, extension=path.suffix)
    stream = io.BytesIO(path.read_bytes())
    return next(iter(DoclingPdfLoader().load(source, stream, ReadOptions())))


def test_bookmarked_pdf_keeps_structure_and_page_provenance() -> None:
    """Load the PDF once and verify its outline, table, and page references."""
    document = _load(BOOKMARKED)

    outline = [
        (section.depth, section.heading)
        for section in document.sections
        if section.heading
    ]
    assert outline[:3] == [
        (1, "Quarterly Operations Report"),
        (2, "Background"),
        (2, "Scope of Work"),
    ]
    assert (3, "Regional Revenue") in outline
    assert (1, "Fake Bold Heading") in outline

    units = [unit for section in document.sections for unit in section.units]
    assert units
    assert all(unit.pages for unit in units)
    tables = [unit for unit in units if unit.kind == UnitKind.TABLE]
    assert len(tables) == 1
    assert len(tables[0].rows) > 1

    chunks = Chunker().chunk(document).chunks
    assert chunks
    assert all(
        isinstance(chunk.provenance, PageProvenance) and chunk.provenance.page_spans
        for chunk in chunks
    )
