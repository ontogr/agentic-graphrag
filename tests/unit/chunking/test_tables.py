"""Tests for table chunks: a whole table, or row groups that repeat the header."""

from functools import cache

import pytest

from agrag.chunking import Chunker
from agrag.common.data_models.document import DocumentSection, Unit, UnitKind
from tests.unit.chunking._section_support import sectioned_document


_count = Chunker().count_tokens


@cache
def _chunker(size: int) -> Chunker:
    """Return one shared chunker per size, so its tokenizer loads once."""
    return Chunker(size=size, min_size=0)


def _chunk_texts(unit: Unit, size: int = 100) -> list[str]:
    """Chunk a document that holds only this table and return the chunk texts."""
    section = DocumentSection(heading="", depth=0, units=[unit])
    return [c.text for c in _chunker(size).chunk(sectioned_document([section])).chunks]


def _table(rows: list[list[str]], **fields: object) -> Unit:
    fields.setdefault("text", fields.get("caption", ""))
    return Unit(kind=UnitKind.TABLE, rows=rows, **fields)


class TestTableTexts:
    """A table becomes Markdown that always carries its header."""

    def test_a_table_that_fits_is_one_chunk(self) -> None:
        """A table that fits is one chunk."""
        unit = _table([["name", "qty"], ["a", "1"], ["b", "2"]])

        texts = _chunk_texts(unit, 100)

        assert texts == ["| name | qty |\n| --- | --- |\n| a | 1 |\n| b | 2 |"]

    def test_every_group_repeats_the_header_and_only_the_first_has_the_caption(
        self,
    ) -> None:
        """Every group repeats the header and only the first has the caption."""
        rows = [["name", "qty"], *[[f"item{i}", str(i)] for i in range(12)]]
        unit = _table(rows, caption="Stock")

        texts = _chunk_texts(unit, 20)

        assert len(texts) > 1
        assert texts[0].startswith("Stock\n| name | qty |")
        assert all("| name | qty |\n| --- | --- |" in text for text in texts)
        assert not any(text.startswith("Stock") for text in texts[1:])
        assert all(_count(text) <= 20 for text in texts)

    def test_no_row_is_lost_or_repeated_across_groups(self) -> None:
        """No row is lost or repeated across groups."""
        rows = [["k", "v"], *[[f"row{i}", "x"] for i in range(30)]]

        texts = _chunk_texts(_table(rows), 25)

        found = [line for text in texts for line in text.split("\n") if "row" in line]
        assert found == [f"| row{i} | x |" for i in range(30)]

    def test_a_row_over_the_size_gets_its_own_group(self) -> None:
        """A row over the size gets its own group."""
        big = " ".join(["word"] * 40)
        unit = _table([["a", "b"], ["small", "1"], [big, "2"], ["small2", "3"]])

        texts = _chunk_texts(unit, 15)

        assert any(big in text for text in texts)
        assert sum(big in text for text in texts) == 1
        assert next(text for text in texts if big in text) == (
            f"| a | b |\n| --- | --- |\n| {big} | 2 |"
        )

    def test_spanned_header_cells_are_written_once(self) -> None:
        """Spanned header cells are written once."""
        unit = _table(
            [["Total", "Total"], ["a", "b"], ["1", "2"]],
            header_rows=2,
        )

        assert _chunk_texts(unit, 100)[0].startswith("| Total a | Total b |")

    @pytest.mark.parametrize(
        ("cell", "expected"),
        [("a|b", "a\\|b"), ("a\\|b", "a\\\\\\|b")],
        ids=["pipe", "backslash-before-pipe"],
    )
    def test_pipes_and_backslashes_in_a_cell_are_escaped(
        self, cell: str, expected: str
    ) -> None:
        """A pipe is escaped, after any literal backslash before it."""
        unit = _table([["h"], [cell]])

        assert expected in _chunk_texts(unit, 100)[0]

    def test_a_table_with_no_rows_gives_no_chunks(self) -> None:
        """A table with no rows gives no chunks."""
        assert _chunk_texts(_table([]), 100) == []
