"""Tests for the section chunker: packing, splitting, merging and tables."""

import hashlib
from functools import cache
from types import SimpleNamespace

import pytest
from chonkie import ChonkieError

from agrag.chunking import chunker as chunker_module
from agrag.chunking.chunker import Chunker, ChunkingError
from agrag.common.data_models.document import (
    Document,
    DocumentSection,
    Unit,
    UnitKind,
)
from agrag.common.data_models.provenance import (
    BoundingBox,
    PageProvenance,
    PageSpan,
    TextProvenance,
)
from agrag.common.data_models.structure import (
    node_id,
    section_keys,
    unit_keys,
    version_id,
)
from tests.unit.chunking._section_support import (
    page_unit,
    paragraph,
    record_document,
    sectioned_document,
    text_document,
)


def _words(count: int, word: str = "w") -> str:
    return " ".join([word] * count)


def _span(page_no: int) -> PageSpan:
    return PageSpan(page_no=page_no, bbox=BoundingBox(x0=0, y0=0, x1=1, y1=1))


@cache
def _chunker(size: int = 50, min_size: int = 10) -> Chunker:
    """Return one shared chunker per setting, so its tokenizer loads once."""
    return Chunker(size=size, min_size=min_size)


class TestSettings:
    """The settings are checked once and recorded."""

    @pytest.mark.parametrize(
        ("kwargs", "match"),
        [
            ({"size": 100, "min_size": 100}, "min_size must be smaller"),
            ({"size": 0}, "positive"),
            ({"size": 100, "min_size": -1}, "must not be negative"),
        ],
        ids=["min-size-not-below-size", "zero-size", "negative-min-size"],
    )
    def test_rejects_invalid_sizes(self, kwargs: dict[str, int], match: str) -> None:
        """A size or min size outside its range is rejected."""
        with pytest.raises(ValueError, match=match):
            Chunker(**kwargs)

    @pytest.mark.parametrize(
        ("min_size", "expected"), [(None, 25), (0, 0)], ids=["default", "zero"]
    )
    def test_min_size_defaults_to_a_quarter_of_the_size(
        self, min_size: int | None, expected: int
    ) -> None:
        """An unset min size is a quarter of the size, and an explicit zero stays."""
        chunker = Chunker(size=100, min_size=min_size)

        assert chunker.effective_min_size == expected
        assert chunker.settings()["min_size"] == expected

    def test_equal_settings_give_equal_fingerprints(self) -> None:
        """Equal settings give equal fingerprints."""
        assert Chunker(size=100).fingerprint == Chunker(size=100).fingerprint
        assert Chunker(size=100).fingerprint != Chunker(size=200).fingerprint


class TestFingerprintCoversTheSplitter:
    """A new splitter or table rendering gives new chunk fingerprints."""

    @pytest.mark.parametrize(
        ("attribute", "value"),
        [("SPLITTER_VERSION", "chonkie-99"), ("TABLE_RENDERING_VERSION", 99)],
        ids=["splitter", "table-rendering"],
    )
    def test_a_new_splitter_or_rendering_version_changes_the_fingerprint(
        self, monkeypatch: pytest.MonkeyPatch, attribute: str, value: object
    ) -> None:
        """A chonkie upgrade or a new table rendering makes old chunks stale."""
        before = Chunker().fingerprint
        monkeypatch.setattr(chunker_module, attribute, value)
        assert Chunker().fingerprint != before


class _SplitterThatReturns:
    """A stand-in for the chonkie splitter that returns fixed pieces."""

    def __init__(self, pieces: list[SimpleNamespace]) -> None:
        self._pieces = pieces

    def __call__(self, text: str) -> list[SimpleNamespace]:
        return self._pieces


class TestSplit:
    """Each piece is the slice of the text that it names."""

    def test_raises_when_a_piece_does_not_match_its_offsets(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A piece whose text differs from its slice raises, even if the pieces join."""
        wrong = SimpleNamespace(text="ab", start_index=0, end_index=0, token_count=1)
        monkeypatch.setattr(
            chunker_module,
            "_recursive_splitter",
            lambda *_: _SplitterThatReturns([wrong]),
        )
        chunker = _chunker(40, 10)

        with pytest.raises(ChunkingError, match="offsets"):
            chunker.split("ab")

    @pytest.mark.parametrize(
        "text",
        [
            "a\U0001f9ecb\U00013000" * 700,
            "\U0001f9d1\u200d\U0001f52c" * 1500,
            "word" * 400,
            "alpha, " * 300,
        ],
        ids=["multi-byte-run", "zwj-emoji", "unbroken-word", "comma-run"],
    )
    def test_text_without_breaks_is_cut_into_pieces_within_the_budget(
        self, text: str
    ) -> None:
        """Text with no usable break is cut into pieces that each fit the budget."""
        chunker = _chunker(400, 10)

        pieces = chunker.split(text, token_budget=40)

        assert len(pieces) > 1
        for piece in pieces:
            assert piece.text == text[piece.start_index : piece.end_index]
            assert chunker.count_tokens(piece.text) <= 40
        assert "".join(piece.text for piece in pieces) == text

    @pytest.mark.parametrize(
        ("text", "budget"),
        [
            ("he" + "\r\n" * 20, 3),
            ("\r\n" * 50, 2),
            ("\r\n" * 50, 8),
            (")" * 29 + "\n" * 32, 10),
        ],
        ids=["crlf-b3", "crlf-run-b2", "crlf-run-b8", "paren-then-newlines-b10"],
    )
    def test_every_piece_longer_than_one_character_fits_the_budget(
        self, text: str, budget: int
    ) -> None:
        """A piece of two or more characters never costs more than the budget."""
        chunker = _chunker(400, 10)

        pieces = chunker.split(text, token_budget=budget)

        for piece in pieces:
            if len(piece.text) > 1:
                assert chunker.count_tokens(piece.text) <= budget
        assert "".join(piece.text for piece in pieces) == text

    def test_words_fill_the_budget(self) -> None:
        """Words that fit in one piece together stay together."""
        chunker = _chunker(400, 10)

        pieces = chunker.split(_words(400, "word"), token_budget=40)

        assert [piece.token_count for piece in pieces] == [40] * 10

    @pytest.mark.parametrize("separator", [" ", "\t"], ids=["space", "tab"])
    def test_a_word_that_fits_the_budget_is_not_cut_in_the_middle(
        self, separator: str
    ) -> None:
        """Each boundary between pieces is at whitespace, so no word is split."""
        words = [
            "internationalization",
            "antidisestablishmentarianism",
            "electroencephalography",
        ]
        text = separator.join(words * 20)
        chunker = _chunker(400, 10)

        pieces = chunker.split(text, token_budget=8)

        assert len(pieces) > 1
        for piece in pieces:
            assert chunker.count_tokens(piece.text) <= 8
        for previous in pieces[:-1]:
            boundary = previous.end_index
            assert text[boundary - 1].isspace() or text[boundary].isspace()

    def test_one_character_over_the_budget_is_a_piece_on_its_own(self) -> None:
        """Each character that costs more than the budget is its own piece."""
        text = "\U0001f9ec\U0001f9ec"

        pieces = _chunker(1, 0).split(text)

        assert [piece.text for piece in pieces] == ["\U0001f9ec", "\U0001f9ec"]


class _FakeDownload:
    """A tokenizer whose first loads fail with the given message."""

    def __init__(self, failures: int, message: str) -> None:
        self._failures = failures
        self._message = message

    def count(self, text: str) -> int:
        if self._failures:
            self._failures -= 1
            raise ChonkieError(self._message)
        return len(text)


class TestTokenizerDownload:
    """The first use of a tokenizer downloads its file."""

    @pytest.fixture(autouse=True)
    def _no_cache_or_wait(self, monkeypatch: pytest.MonkeyPatch) -> None:
        chunker_module._load_tokenizer.cache_clear()
        monkeypatch.setattr(chunker_module.time, "sleep", lambda _: None)

    def _serve(self, monkeypatch: pytest.MonkeyPatch, download: _FakeDownload) -> None:
        tokenizers = SimpleNamespace(pretrained=lambda _: download)
        monkeypatch.setattr(chunker_module, "Tokenizer", tokenizers)

    def test_waits_while_another_process_downloads(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A download that another process holds is tried again."""
        self._serve(monkeypatch, _FakeDownload(3, "hub: Lock acquisition failed: /x"))

        assert Chunker(tokenizer="org/held").count_tokens("abc") == 3

    def test_a_name_with_no_tokenizer_fails_at_once(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Any other download error is raised, not tried again."""
        self._serve(monkeypatch, _FakeDownload(1, "hub: status code 404"))

        with pytest.raises(ChonkieError, match="404"):
            Chunker(tokenizer="o200k_base").count_tokens("abc")


class TestSplitterReuse:
    """Each splitter holds a tokenizer of its own, so a document needs only a few."""

    def test_headings_of_many_lengths_share_splitters(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Headings of any length that leads text need at most five splitters."""
        built = []
        splitter = chunker_module.RecursiveChunker

        def build(**kwargs):
            built.append(kwargs["chunk_size"])
            return splitter(**kwargs)

        monkeypatch.setattr(chunker_module, "RecursiveChunker", build)
        headings = [_words(count, "head") for count in range(1, 200, 5)]
        document = sectioned_document(
            [
                DocumentSection(
                    heading=heading, depth=1, units=[paragraph(_words(500))]
                )
                for heading in headings
            ]
        )
        # No other test uses this size, so none of its splitters is cached.
        chunker = Chunker(size=416)

        chunks = chunker.chunk(document).chunks

        assert len(built) <= 5
        assert all(chunker.count_tokens(chunk.text) <= 416 for chunk in chunks)
        for heading in headings:
            assert any(chunk.text.startswith(f"{heading}\n\n") for chunk in chunks)


class TestPacking:
    """Units of one section pack up to the size."""

    def test_paragraphs_that_fit_make_one_chunk_that_is_a_slice_of_the_text(
        self,
    ) -> None:
        """Paragraphs that fit make one chunk that is a slice of the text."""
        document = text_document([_words(10), _words(10)])

        chunks = _chunker().chunk(document).chunks

        assert len(chunks) == 1
        provenance = chunks[0].provenance
        assert isinstance(provenance, TextProvenance)
        assert (
            chunks[0].text == document.text[provenance.char_start : provenance.char_end]
        )
        assert chunks[0].text == document.text

    def test_a_unit_that_would_pass_the_size_starts_a_new_chunk(self) -> None:
        """A unit that would pass the size starts a new chunk."""
        document = text_document([_words(30), _words(30)])

        chunks = _chunker(size=40).chunk(document).chunks

        assert [c.text for c in chunks] == [_words(30), _words(30)]
        assert [c.index for c in chunks] == [0, 1]

    def test_a_unit_over_the_size_is_split_without_losing_text(self) -> None:
        """A unit over the size is split without losing text."""
        body = _words(300, "alpha")
        document = text_document([body])

        chunks = _chunker(size=40).chunk(document).chunks
        counter = _chunker(size=40).count_tokens

        assert len(chunks) > 1
        assert all(counter(c.text) <= 40 for c in chunks)
        assert "".join(c.text for c in chunks) == body
        for chunk in chunks:
            assert isinstance(chunk.provenance, TextProvenance)
            assert (
                document.text[chunk.provenance.char_start : chunk.provenance.char_end]
                == chunk.text
            )

    def test_blank_units_are_skipped(self) -> None:
        """Blank units are skipped."""
        section = DocumentSection(
            heading="", depth=0, units=[page_unit("   ", 1), page_unit("real text", 1)]
        )

        chunks = _chunker().chunk(sectioned_document([section])).chunks

        assert [c.text for c in chunks] == ["real text"]

    def test_a_heading_starts_a_text_chunk(self) -> None:
        """A heading starts a text chunk."""
        document = text_document(["hello world"])
        document.sections[0] = document.sections[0].model_copy(update={"heading": "Hi"})

        chunks = _chunker().chunk(document).chunks

        assert [c.text for c in chunks] == ["Hi\n\nhello world"]
        provenance = chunks[0].provenance
        assert isinstance(provenance, TextProvenance)
        assert (provenance.char_start, provenance.char_end) == (0, len("hello world"))

    def test_heading_joins_body_at_the_half_size_limit_and_not_above_it(self) -> None:
        """A heading joins a body at half a chunk, and stays metadata one token up."""
        chunker = _chunker(size=40, min_size=10)
        separator = chunker.count_tokens("\n\n")
        headroom = chunker.size // 2 - separator
        at_limit = " ".join(["keep"] * headroom)
        above_limit = " ".join(["keep"] * (headroom + 1))
        assert chunker.count_tokens(at_limit) + separator == chunker.size // 2
        assert chunker.count_tokens(above_limit) + separator == chunker.size // 2 + 1

        def document(heading: str) -> Document:
            section = DocumentSection(
                heading=heading, depth=1, units=[page_unit(_words(10), 1)]
            )
            return sectioned_document([section])

        at_limit_chunks = chunker.chunk(document(at_limit)).chunks
        above_limit_chunks = chunker.chunk(document(above_limit)).chunks

        assert len(at_limit_chunks) == len(above_limit_chunks) == 1
        assert at_limit_chunks[0].text == f"{at_limit}\n\n{_words(10)}"
        assert at_limit_chunks[0].body_text == _words(10)
        assert at_limit_chunks[0].heading_path == [at_limit]
        assert above_limit_chunks[0].text == _words(10)
        assert above_limit_chunks[0].heading_path == [above_limit]

    @pytest.mark.parametrize("omitted", [0, 1])
    def test_a_heading_left_out_of_the_text_stays_in_the_path(
        self, omitted: int
    ) -> None:
        """A merged chunk never drops the only record of a long heading."""
        chunker = _chunker(size=40, min_size=30)
        long_heading = _words(25, "long")
        headings = ["Short", "Other"]
        headings[omitted] = long_heading
        sections = [
            DocumentSection(
                heading=heading,
                depth=1,
                units=[page_unit(_words(5, f"body{index}"), 1)],
            )
            for index, heading in enumerate(headings)
        ]

        chunks = chunker.chunk(sectioned_document(sections)).chunks

        holding = [c for c in chunks if f"body{omitted}" in c.text]
        assert [c.heading_path for c in holding] == [[long_heading]]

    def test_joined_chunks_hold_to_the_size(self) -> None:
        """Joined chunks hold to the size."""
        section = DocumentSection(
            heading="",
            depth=0,
            units=[page_unit(_words(4), 1) for _ in range(3)],
        )
        chunker = _chunker(size=10, min_size=1)

        chunks = chunker.chunk(sectioned_document([section])).chunks

        assert len(chunks) == 2
        assert all(chunker.count_tokens(c.text) <= 10 for c in chunks)


class TestMerging:
    """A small chunk goes on into the next section."""

    def _two_sections(self, first: int) -> list[DocumentSection]:
        return [
            DocumentSection(heading="A", depth=1, units=[page_unit(_words(first), 1)]),
            DocumentSection(
                heading="B", depth=1, units=[page_unit(_words(20, "b"), 2)]
            ),
        ]

    def test_a_chunk_under_the_minimum_takes_the_next_section(self) -> None:
        """A chunk under the minimum takes the next section."""
        document = sectioned_document(self._two_sections(3))

        chunks = _chunker(size=50, min_size=10).chunk(document).chunks

        assert len(chunks) == 1
        assert chunks[0].text.startswith("A\n\nw w w\n\nB\n\nb b b")
        assert len(chunks[0].section_ids) == 2

    def test_a_chunk_at_the_minimum_ends_with_its_section(self) -> None:
        """A chunk at the minimum ends with its section."""
        document = sectioned_document(self._two_sections(12))
        chunker = _chunker(size=50, min_size=10)
        first_size = (
            chunker.count_tokens("A")
            + chunker.count_tokens("\n\n")
            + chunker.count_tokens(_words(12))
        )

        chunks = _chunker(size=50, min_size=first_size).chunk(document).chunks

        assert len(chunks) == 2
        assert [len(c.section_ids) for c in chunks] == [1, 1]

    def test_empty_sibling_heading_does_not_enter_next_section(self) -> None:
        """Only the current section and its ancestors contribute headings."""
        sections = [
            DocumentSection(heading="Parent", depth=1),
            DocumentSection(heading="Empty sibling", depth=2, parent=0),
            DocumentSection(
                heading="Current", depth=2, parent=0, units=[page_unit("body", 1)]
            ),
        ]

        chunks = _chunker().chunk(sectioned_document(sections)).chunks

        assert [chunk.text for chunk in chunks] == ["Parent\n\nCurrent\n\nbody"]
        assert chunks[0].heading_path == ["Parent", "Current"]

    def test_a_chunk_carries_the_node_of_the_lowest_section_that_holds_it(
        self,
    ) -> None:
        """The parent section node is the lowest section that holds the chunk."""
        sections = [
            DocumentSection(heading="Top", depth=1),
            DocumentSection(
                heading="One", depth=2, parent=0, units=[page_unit("a b", 1)]
            ),
            DocumentSection(
                heading="Two", depth=2, parent=0, units=[page_unit("c d", 2)]
            ),
        ]
        document = sectioned_document(sections)

        result = _chunker().chunk(document)

        top = node_id(section_keys(document)[0], version_id(document))
        assert len(result.chunks) == 1
        assert result.placements[0].parent_node_id == top
        assert result.chunks[0].heading_path == ["Top"]

    def test_a_chunk_over_top_level_sections_has_no_parent_section(self) -> None:
        """Top-level sections share no section, so the chunk has no parent section."""
        sections = [
            DocumentSection(heading="One", depth=1, units=[page_unit("a b", 1)]),
            DocumentSection(heading="Two", depth=1, units=[page_unit("c d", 2)]),
        ]

        result = _chunker().chunk(sectioned_document(sections))

        assert len(result.chunks) == 1
        assert result.placements[0].parent_node_id == result.chunks[0].document_node_id


class TestPageSources:
    """A source with page layout has no text offsets."""

    def test_units_are_joined_with_a_blank_line_and_keep_their_pages(self) -> None:
        """Units are joined with a blank line and keep their pages."""
        section = DocumentSection(
            heading="", depth=0, units=[page_unit("first", 2), page_unit("second", 1)]
        )

        chunks = _chunker().chunk(sectioned_document([section])).chunks

        assert chunks[0].text == "first\n\nsecond"
        provenance = chunks[0].provenance
        assert isinstance(provenance, PageProvenance)
        assert [span.page_no for span in provenance.page_spans] == [1, 2]

    def test_a_heading_is_kept_when_the_previous_section_fills_a_chunk(self) -> None:
        """The heading of each page-layout section starts a chunk after a flush."""
        sections = [
            DocumentSection(heading="Alpha", depth=1, units=[page_unit(_words(30), 1)]),
            DocumentSection(
                heading="Beta", depth=1, units=[page_unit(_words(30, "b"), 2)]
            ),
        ]

        chunks = (
            _chunker(size=50, min_size=10).chunk(sectioned_document(sections)).chunks
        )

        assert [c.text.partition("\n\n")[0] for c in chunks] == ["Alpha", "Beta"]

    def test_a_source_with_no_pages_gets_empty_page_provenance(self) -> None:
        """A text chunk in a page-layout source has no page spans."""
        section = DocumentSection(heading="H", depth=1, units=[paragraph("body")])

        chunks = _chunker().chunk(sectioned_document([section])).chunks

        assert chunks[0].text == "H\n\nbody"
        assert chunks[0].provenance == PageProvenance(page_spans=[])

    def test_a_heading_only_source_makes_a_chunk_of_its_headings(self) -> None:
        """A document with headings and no units stays searchable."""
        section = DocumentSection(heading="H", depth=1)

        chunks = _chunker().chunk(sectioned_document([section])).chunks

        assert [(chunk.text, chunk.body_text) for chunk in chunks] == [("H", "H")]


class TestLayout:
    """A document uses text offsets or page layout, never both."""

    def test_mixed_offsets_and_pages_raise(self) -> None:
        """Mixed offsets and pages raise."""
        document = text_document(["hello"])
        document.sections.append(
            DocumentSection(heading="P", depth=1, units=[page_unit("x", 1)])
        )

        with pytest.raises(ChunkingError, match="mixes"):
            _chunker().chunk(document)


class TestTables:
    """A table is never mixed with text."""

    def test_a_trailing_heading_with_no_text_makes_no_chunk(self) -> None:
        """A heading after the last text has no offsets and adds no chunk."""
        document = text_document([_words(20)])
        document.sections.append(DocumentSection(heading="End", depth=1, units=[]))

        chunks = _chunker().chunk(document).chunks

        assert [c.text for c in chunks] == [_words(20)]

    def test_a_table_is_its_own_chunk_and_flushes_the_text_before_it(self) -> None:
        """A table is its own chunk and flushes the text before it."""
        table = Unit(
            kind=UnitKind.TABLE,
            text="",
            rows=[["name", "qty"], ["a", "1"]],
            pages=[_span(1)],
        )
        section = DocumentSection(
            heading="S",
            depth=1,
            units=[page_unit("before", 1), table, page_unit("after", 2)],
        )

        chunks = _chunker().chunk(sectioned_document([section])).chunks

        assert [c.content_kind for c in chunks] == ["text", "table", "text"]
        assert chunks[1].text.startswith("| name | qty |")
        assert [c.index for c in chunks] == [0, 1, 2]
        assert [c.text for c in chunks if c.content_kind == "text"] == [
            "S\n\nbefore",
            "after",
        ]

    def test_a_table_chunk_points_at_its_table(self) -> None:
        """A table chunk points at its table."""
        table = Unit(
            kind=UnitKind.TABLE,
            text="",
            rows=[["name", "qty"], ["a", "1"]],
            pages=[_span(1)],
        )
        section = DocumentSection(heading="S", depth=1, units=[table])
        document = sectioned_document([section])

        result = _chunker().chunk(document)

        key = unit_keys(document, section_keys(document))[(0, 0)]
        table_id = node_id(key, version_id(document))
        assert [c.content_kind for c in result.chunks] == ["table"]
        assert result.placements[0].parent_node_id == table_id
        assert result.placements[0].order == result.placements[0].chunk_index == 0

    def test_a_whole_table_keeps_its_pages(self) -> None:
        """A whole table keeps its pages."""
        span = PageSpan(page_no=2, bbox=BoundingBox(x0=0, y0=0, x1=1, y1=1))
        table = Unit(
            kind=UnitKind.TABLE,
            text="",
            rows=[["h"], ["a"]],
            pages=[span],
        )
        section = DocumentSection(heading="", depth=0, units=[table])

        chunks = _chunker().chunk(sectioned_document([section])).chunks

        provenance = chunks[0].provenance
        assert isinstance(provenance, PageProvenance)
        assert provenance.page_spans == [span]

    def test_split_table_groups_claim_no_pages_or_lines(self) -> None:
        """Row groups do not claim the pages or the line range of the whole table."""
        span = PageSpan(page_no=2, bbox=BoundingBox(x0=0, y0=0, x1=1, y1=1))
        rows = [["k", "v"], *[[f"row{i}", "x"] for i in range(30)]]
        table = Unit(
            kind=UnitKind.TABLE,
            text="",
            rows=rows,
            pages=[span],
            line_start=1,
            line_end=31,
        )
        section = DocumentSection(heading="", depth=0, units=[table])

        result = _chunker(size=30).chunk(sectioned_document([section]))

        assert len(result.chunks) > 1
        for chunk in result.chunks:
            assert isinstance(chunk.provenance, PageProvenance)
            assert chunk.provenance.page_spans == []
            assert chunk.provenance.line_start is None
            assert chunk.provenance.line_end is None


class TestRecords:
    """A document with no sections is one unit of text."""

    def test_a_record_row_is_one_chunk_with_no_sections(self) -> None:
        """A record row is one chunk with no sections."""
        chunks = _chunker().chunk(record_document("name: ada | role: engineer")).chunks

        assert len(chunks) == 1
        assert chunks[0].text == "name: ada | role: engineer"
        assert chunks[0].section_ids == []
        assert chunks[0].heading_path == []

    def test_an_empty_record_gives_no_chunks(self) -> None:
        """An empty record gives no chunks."""
        assert _chunker().chunk(record_document("  ")).chunks == []


class TestIds:
    """Chunk ids are stable for one input and change with the version."""

    def test_same_input_gives_same_ids(self) -> None:
        """Same input gives same ids."""
        document = text_document([_words(20)])

        first = [c.id for c in _chunker().chunk(document).chunks]
        second = [c.id for c in _chunker().chunk(document).chunks]

        assert first == second

    def test_a_new_version_or_new_settings_give_new_ids(self) -> None:
        """A new version or new settings give new ids."""
        ids = {
            c.id
            for chunker, hash_ in [
                (_chunker(), hashlib.sha256(b"v1").hexdigest()),
                (_chunker(), hashlib.sha256(b"v2").hexdigest()),
                (_chunker(size=60), hashlib.sha256(b"v1").hexdigest()),
            ]
            for c in chunker.chunk(
                text_document([_words(20)], content_hash=hash_)
            ).chunks
        }

        assert len(ids) == 3

    def test_chunks_carry_the_fingerprints_of_their_document(self) -> None:
        """Each chunk copies the run fingerprints of its document."""
        document = text_document([_words(20)]).model_copy(
            update={"schema_fingerprint": "s" * 16, "extraction_fingerprint": "e" * 16}
        )

        chunks = _chunker().chunk(document).chunks

        assert chunks
        assert {c.schema_fingerprint for c in chunks} == {"s" * 16}
        assert {c.extraction_fingerprint for c in chunks} == {"e" * 16}

    def test_chunk_ids_change_with_the_schema_fingerprint(self) -> None:
        """A change of schema structure gives new chunk ids."""
        document = text_document([_words(20)])
        restructured = document.model_copy(update={"schema_fingerprint": "s" * 16})

        first = [c.id for c in _chunker().chunk(document).chunks]
        second = [c.id for c in _chunker().chunk(restructured).chunks]

        assert first
        assert set(first).isdisjoint(second)

    def test_chunk_ids_ignore_the_extraction_fingerprint(self) -> None:
        """A change of extraction setup keeps the chunk ids and updates the stamp."""
        document = text_document([_words(20)])
        re_extracted = document.model_copy(update={"extraction_fingerprint": "e" * 16})

        first = [c.id for c in _chunker().chunk(document).chunks]
        chunks = _chunker().chunk(re_extracted).chunks

        assert first == [c.id for c in chunks]
        assert {c.extraction_fingerprint for c in chunks} == {"e" * 16}


class TestLineRanges:
    """A chunk reports line bounds only when they describe its whole text."""

    def test_a_packed_heading_keeps_the_line_range_of_its_body(self) -> None:
        """A heading packed into a chunk does not remove its body's line range."""
        unit = Unit(
            kind=UnitKind.PARAGRAPH, text="beta gamma", line_start=4, line_end=4
        )
        section = DocumentSection(heading="Alpha", depth=1, units=[unit])

        [chunk] = _chunker().chunk(sectioned_document([section])).chunks

        assert chunk.text == "Alpha\n\nbeta gamma"
        assert (chunk.provenance.line_start, chunk.provenance.line_end) == (4, 4)

    @pytest.mark.parametrize(
        ("line_end", "expected"),
        [(3, (None, None)), (1, (1, 1))],
        ids=["several-lines-claim-none", "one-line-is-kept"],
    )
    def test_pieces_of_a_split_unit_claim_only_a_single_line(
        self, line_end: int, expected: tuple[int | None, int | None]
    ) -> None:
        """Pieces cannot claim a range of lines, only a line that holds them all."""
        unit = Unit(
            kind=UnitKind.PARAGRAPH,
            text=_words(60, "w"),
            line_start=1,
            line_end=line_end,
        )
        section = DocumentSection(heading="", depth=0, units=[unit])

        chunks = (
            _chunker(size=20, min_size=5).chunk(sectioned_document([section])).chunks
        )

        assert len(chunks) > 1
        for chunk in chunks:
            assert (chunk.provenance.line_start, chunk.provenance.line_end) == expected

    def test_a_chunk_with_a_unit_that_has_no_line_range_has_none(self) -> None:
        """A chunk that holds a unit without line bounds has no line range."""
        section = DocumentSection(
            heading="",
            depth=0,
            units=[
                Unit(
                    kind=UnitKind.PARAGRAPH,
                    text="alpha beta",
                    line_start=1,
                    line_end=1,
                ),
                paragraph("gamma delta"),
            ],
        )

        [chunk] = _chunker().chunk(sectioned_document([section])).chunks

        assert chunk.text == "alpha beta\n\ngamma delta"
        assert chunk.provenance.line_start is None
        assert chunk.provenance.line_end is None
