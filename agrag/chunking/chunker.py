"""The section chunker: one packer that serves every source format."""

from bisect import bisect_right
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from importlib.metadata import version
from typing import Any, Literal
from uuid import UUID

from chonkie import RecursiveChunker, RecursiveRules
from chonkie.tokenizer import AutoTokenizer

from agrag.chunking._edge_orders import EdgeOrders
from agrag.chunking._tables import table_texts, would_exceed
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.document import (
    Document,
    DocumentSection,
    Unit,
    UnitKind,
)
from agrag.common.data_models.provenance import (
    PageProvenance,
    PageSpan,
    TextProvenance,
)
from agrag.common.data_models.structure import (
    ancestors,
    chunk_id,
    common_ancestor,
    heading_paths,
    node_id,
    reading_positions,
    section_keys,
    unit_keys,
    version_id,
)
from agrag.common.fingerprint import fingerprint_of


DEFAULT_SIZE = 600
DEFAULT_TOKENIZER = "o200k_base"
# The splitter is chonkie's, so its package version names its behavior.
SPLITTER_VERSION = f"chonkie-{version('chonkie')}"
# Bump this number by hand whenever _tables.py renders a table differently. A
# hash of the module source would catch every edit, but it would also change
# for edits that leave the output alone.
TABLE_RENDERING_VERSION = 1
# Bump this number by hand whenever the packing rules change.
PACKING_VERSION = 3
CHUNKER_NAME = "section"
_SEPARATOR = "\n\n"
_MIN_CHARACTERS_PER_PIECE = 24


class ChunkingError(Exception):
    """A chunker could not split a document without changing its text."""


def _by_page(spans: list[PageSpan]) -> list[PageSpan]:
    return sorted(spans, key=lambda span: span.page_no)


def _cut_to_budget(text: str, size: int, count: Callable[[str], int]) -> Iterator[str]:
    """Yield the pieces of a text that each fit ``size`` tokens.

    Each piece is the longest prefix that fits. When that prefix holds whitespace,
    the cut moves back to just before the last of it, if the shorter prefix still
    fits. A single character that is over ``size`` is yielded alone.

    Args:
        text: The text to cut. The yielded pieces join back into it.
        size: The most tokens in a piece.
        count: Counts the tokens in a string.

    Yields:
        The pieces in reading order.
    """
    while text:
        # Grow a window first so a long text is not counted whole for every piece.
        window = size * 4
        while window < len(text) and count(text[:window]) <= size:
            window *= 2
        ends = range(1, min(window, len(text)) + 1)
        fit = bisect_right(ends, size, key=lambda end: count(text[:end]))
        if fit < len(text):
            # The cut goes before the whitespace, so the next piece starts with it.
            space = max(text.rfind(mark, 1, fit + 1) for mark in " \n\t")
            if space > 0 and count(text[:space]) <= size:
                fit = space
        fit = max(fit, 1)
        yield text[:fit]
        text = text[fit:]


def _table_page_spans(unit: Unit, chunk_count: int) -> list[PageSpan]:
    """Return the pages that the chunks of a table claim.

    A table that became one chunk claims all of its pages. A row group holds
    only part of the table, so each row group claims none.
    """
    return _by_page(unit.pages) if chunk_count == 1 else []


@dataclass(frozen=True, slots=True)
class TextPiece:
    """A piece of text that ``Chunker.split`` made.

    Attributes:
        text: The text of the piece. It equals the slice of the source text from
            ``start_index`` to ``end_index``.
        start_index: The offset of the first character in the source text.
        end_index: The offset just past the last character in the source text.
        token_count: The number of tokens in the piece.
    """

    text: str
    start_index: int
    end_index: int
    token_count: int


@dataclass(slots=True)
class _Piece:
    text: str
    start: int | None
    end: int | None
    pages: list[PageSpan]
    line_start: int | None
    line_end: int | None
    section: int
    position: int
    tokens: int
    is_heading: bool = False


@lru_cache(maxsize=64)
def _recursive_splitter(tokenizer: str, size: int) -> Callable[[str], list[Any]]:
    """Return a cached splitter for one tokenizer and token budget."""
    # The whitespace level can return a whole run of short words as one segment,
    # and the token level cuts inside words and multi-byte characters, so
    # _cut_to_budget cuts what the delimiter levels leave over.
    return RecursiveChunker(
        tokenizer=tokenizer,
        chunk_size=size,
        rules=RecursiveRules(
            levels=[
                level for level in RecursiveRules().levels or [] if level.delimiters
            ]
        ),
        min_characters_per_chunk=_MIN_CHARACTERS_PER_PIECE,
    )


@dataclass(frozen=True, slots=True)
class ChunkPlacement:
    """Where one chunk hangs in the structure of its document.

    Attributes:
        chunk_index: The index of the chunk in ``ChunkedDocument.chunks``.
        parent_node_id: The id of the table node the chunk came from, or of the
            lowest section that holds its text, or of the document node when no
            section does.
        order: The edge order under the parent: the reading position of the first
            unit in a text chunk, or the chunk index for a table chunk.
    """

    chunk_index: int
    parent_node_id: UUID
    order: int


@dataclass(frozen=True, slots=True)
class ChunkedDocument:
    """The chunks of one document with where each chunk hangs.

    Attributes:
        chunks: The chunks in reading order. Their indexes run from 0.
        placements: One placement per chunk, in the same order as ``chunks``.
    """

    chunks: list[Chunk]
    placements: list[ChunkPlacement]


@dataclass(frozen=True)
class Chunker:
    """Packs the sections of a Document into chunks.

    The chunker walks the sections in reading order. It packs the units of a
    section into a chunk until the next unit would pass ``size`` tokens. It splits a
    unit that is over ``size`` on its own, at paragraph, sentence or clause breaks.
    Text with none of those is cut before whitespace, and a run with no whitespace
    is cut between characters. A heading waits for the first text of its section
    and joins that text when the headings above it take no more than half of
    ``size`` tokens. A longer heading stays out of the body and reaches search
    through its heading path. When a section ends and the open chunk holds fewer
    than ``min_size`` tokens, the chunk goes on into the next section. A table
    never mixes with text: it becomes one chunk, or row groups that each repeat
    the header row.

    A document that holds only headings has no text to join them to, so its
    headings are its chunk text.

    A chunk joins the text of its pieces with a blank line. Size counts that joined
    text: every piece plus every blank line between pieces. A document whose units
    all carry text offsets gives text provenance over the span of its units. A
    document whose units carry no offsets gives page provenance.

    Attributes:
        size: The most tokens in a chunk.
        min_size: A chunk with fewer tokens than this goes on into the next section.
            ``None``, the default, means a quarter of ``size``.
        tokenizer: The tokenizer that counts tokens. A name that chonkie accepts.
    """

    size: int = DEFAULT_SIZE
    min_size: int | None = None
    tokenizer: str = DEFAULT_TOKENIZER

    def __post_init__(self) -> None:
        """Check the settings."""
        if self.size <= 0:
            raise ValueError("size must be a positive integer")
        if self.effective_min_size < 0:
            raise ValueError("min_size must not be negative")
        if self.effective_min_size >= self.size:
            raise ValueError("min_size must be smaller than size")

    @cached_property
    def _count(self) -> Callable[[str], int]:
        return AutoTokenizer(self.tokenizer).count_tokens

    @property
    def effective_min_size(self) -> int:
        """Return the merge threshold: ``min_size``, or a quarter of ``size``."""
        return self.size // 4 if self.min_size is None else self.min_size

    def settings(self) -> dict[str, Any]:
        """Return the settings as plain data.

        The splitter and table rendering versions are included, so an upgrade
        that changes the chunks also changes the fingerprint.
        """
        return {
            "size": self.size,
            "min_size": self.effective_min_size,
            "tokenizer": self.tokenizer,
            "splitter": SPLITTER_VERSION,
            "tables": TABLE_RENDERING_VERSION,
            "packing": PACKING_VERSION,
        }

    @cached_property
    def fingerprint(self) -> str:
        """Return the hash of the settings. Equal settings give equal hashes."""
        return fingerprint_of(self.settings())

    def count_tokens(self, text: str) -> int:
        """Return the number of tokens in a text, counted with ``tokenizer``."""
        return self._count(text)

    def split(self, text: str, *, token_budget: int | None = None) -> list[TextPiece]:
        """Split a text into pieces of at most ``token_budget`` tokens.

        Text with no paragraph, sentence or clause break is cut before whitespace.
        A run with no whitespace is cut between characters. A single character
        that is over the budget is a piece on its own.

        Args:
            text: The text to split.
            token_budget: The token budget for this split. None uses ``self.size``.

        Returns:
            The pieces in order. Each piece's text is a slice of the input text.

        Raises:
            ChunkingError: A piece does not match its slice, or the pieces do not
                join back into the text.
        """
        budget = self.size if token_budget is None else token_budget
        parts = [
            TextPiece(
                text=part.text,
                start_index=part.start_index,
                end_index=part.end_index,
                token_count=part.token_count,
            )
            for part in _recursive_splitter(self.tokenizer, budget)(text)
        ]
        if any(part.text != text[part.start_index : part.end_index] for part in parts):
            raise ChunkingError("the splitter moved text away from its offsets")
        pieces: list[TextPiece] = []
        for part in parts:
            tokens = self.count_tokens(part.text)
            if tokens <= budget:
                # chonkie's sum can run low, so keep the higher count. A lower one
                # would let the packer rejoin pieces that chonkie kept apart.
                count = max(part.token_count, tokens)
                pieces.append(replace(part, token_count=count))
                continue
            offset = part.start_index
            for piece_text in _cut_to_budget(part.text, budget, self.count_tokens):
                end = offset + len(piece_text)
                pieces.append(
                    TextPiece(
                        text=piece_text,
                        start_index=offset,
                        end_index=end,
                        token_count=self.count_tokens(piece_text),
                    )
                )
                offset = end
        if "".join(piece.text for piece in pieces) != text:
            raise ChunkingError("the splitter changed or dropped text")
        return pieces

    def chunk(self, document: Document) -> ChunkedDocument:
        """Split a document into chunks with their placements.

        Args:
            document: The document to split.

        Returns:
            The chunks in reading order with one placement per chunk.

        Raises:
            ChunkingError: The document mixes units that carry text offsets with
                units that carry none, or the splitter changed or dropped text.
        """
        return _Run(self, document).run()


def _as_single_section(document: Document) -> Document:
    """Wrap the text of a document that has no sections in one section.

    Record rows carry their text at document level. The packer works on
    sections, so the text becomes one unnamed section. The section never
    becomes a graph node; chunks of such a document attach to the document.
    """
    body = Unit(
        kind=UnitKind.PARAGRAPH,
        text=document.text,
        char_start=0,
        char_end=len(document.text),
    )
    section = DocumentSection(heading="", depth=0, units=[body])
    return document.model_copy(update={"sections": [section]})


class _Run:
    def __init__(self, chunker: Chunker, document: Document) -> None:
        self._chunker = chunker
        self._sections_in_graph = bool(document.sections)
        if not document.sections and document.text.strip():
            document = _as_single_section(document)
        units = [unit for section in document.sections for unit in section.units]
        offsets = [unit.char_start is not None for unit in units]
        if any(offsets) and not all(offsets):
            raise ChunkingError(
                "the document mixes units with text offsets and units with none"
            )
        self._is_text = bool(units) and all(offsets)
        self._text = document.text
        self._sections = document.sections
        self._version = version_id(document)
        self._content_hash = document.content_hash
        self._schema_fingerprint = document.schema_fingerprint
        self._extraction_fingerprint = document.extraction_fingerprint
        keys = section_keys(document)
        self._section_ids = [node_id(key, self._version) for key in keys]
        self._unit_ids = {
            at: node_id(key, self._version)
            for at, key in unit_keys(document, keys).items()
        }
        self._paths = heading_paths(self._sections)
        self._heading_positions, self._unit_positions = reading_positions(document)
        self._document_id = Document.node_id_for(
            document_key=document.resolved_document_key
        )
        self._separator_cost = chunker.count_tokens(_SEPARATOR)
        self._chunks: list[Chunk] = []
        self._placements: list[ChunkPlacement] = []
        self._open: list[_Piece] = []
        self._pending: list[_Piece] = []
        self._omitted: set[int] = set()
        self._used = 0
        self._orders = EdgeOrders()

    def run(self) -> ChunkedDocument:
        chunker = self._chunker
        for i, section in enumerate(self._sections):
            if self._pending:
                ancestor_sections = set(ancestors(self._sections, i))
                self._pending = [
                    piece
                    for piece in self._pending
                    if piece.section in ancestor_sections
                ]
            if self._open and self._used >= chunker.effective_min_size:
                self._flush()
            if section.heading:
                self._add_heading(section.heading, i, self._heading_positions[i])
            # A heading left out of the text is kept only in the heading path of
            # a chunk that stays inside its section, so such chunks never join
            # text from outside it.
            if self._open and any(
                self._omitted_headings(piece.section) != self._omitted_headings(i)
                for piece in self._open
            ):
                self._flush()
            for j, unit in enumerate(section.units):
                position = self._unit_positions[i][j]
                if unit.kind == UnitKind.TABLE:
                    self._flush()
                    self._pending.clear()
                    self._table(unit, i, j, position)
                elif unit.text.strip():
                    self._add_text_unit(unit, i, position)
        self._flush()
        self._pending.clear()
        if not self._chunks and not self._is_text:
            # Without this, an outline with no body text could not be searched.
            for i, section in enumerate(self._sections):
                if not section.heading:
                    continue
                for piece in self._split_text(
                    section.heading,
                    i,
                    self._heading_positions[i],
                    size=chunker.size,
                ):
                    self._add(piece)
            self._flush()
        return ChunkedDocument(chunks=self._chunks, placements=self._placements)

    def _split_text(
        self,
        text: str,
        section: int,
        position: int,
        *,
        size: int,
        base: int | None = None,
        pages: list[PageSpan] | None = None,
        line_start: int | None = None,
        line_end: int | None = None,
    ) -> list[_Piece]:
        tokens = self._chunker.count_tokens(text)
        if tokens <= size:
            parts = [TextPiece(text, 0, len(text), tokens)]
        else:
            parts = self._chunker.split(text, token_budget=size)
        # A split piece keeps the unit's lines only when the unit sits on one source
        # line. The lines of a multi-line unit do not map to its text one to one.
        keeps_lines = len(parts) == 1 or line_start == line_end
        return [
            _Piece(
                text=part.text,
                start=None if base is None else base + part.start_index,
                end=None if base is None else base + part.end_index,
                pages=pages or [],
                line_start=line_start if keeps_lines else None,
                line_end=line_end if keeps_lines else None,
                section=section,
                position=position,
                tokens=part.token_count,
            )
            for part in parts
        ]

    def _add_heading(self, heading: str, section: int, position: int) -> None:
        """Hold a heading in pending when its lead fits in half a chunk.

        A longer heading is recorded as left out of the chunk text.
        """
        tokens = self._chunker.count_tokens(heading)
        lead = self._lead()
        if lead + tokens + self._separator_cost > self._chunker.size // 2:
            self._omitted.add(section)
        else:
            self._pending.append(
                _Piece(
                    text=heading,
                    start=None,
                    end=None,
                    pages=[],
                    line_start=None,
                    line_end=None,
                    section=section,
                    position=position,
                    tokens=tokens,
                    is_heading=True,
                )
            )

    def _omitted_headings(self, section: int) -> set[int]:
        """Return the sections at or above ``section`` whose heading is left out."""
        return self._omitted & {section, *ancestors(self._sections, section)}

    def _lead(self) -> int:
        """Return the token cost of the pending headings before the next text."""
        return sum(piece.tokens + self._separator_cost for piece in self._pending)

    def _release_pending(self) -> None:
        """Add held headings to the open chunk, in reading order."""
        for piece in self._pending:
            self._add(piece)
        self._pending.clear()

    def _add_text_unit(self, unit: Unit, section: int, position: int) -> None:
        """Pack one text unit beside the headings that lead it."""
        chunker = self._chunker
        size = chunker.size
        lead = self._lead()
        tokens = chunker.count_tokens(unit.text)
        if self._open and not would_exceed(
            self._used, lead + tokens + self._separator_cost, size
        ):
            self._release_pending()
            pieces = self._split_text(
                unit.text,
                section,
                position,
                size=size,
                base=unit.char_start,
                pages=unit.pages,
                line_start=unit.line_start,
                line_end=unit.line_end,
            )
        else:
            if self._open:
                self._flush()
            if lead + tokens <= size:
                self._release_pending()
                pieces = self._split_text(
                    unit.text,
                    section,
                    position,
                    size=size,
                    base=unit.char_start,
                    pages=unit.pages,
                    line_start=unit.line_start,
                    line_end=unit.line_end,
                )
            else:
                pieces = self._split_text(
                    unit.text,
                    section,
                    position,
                    size=size - lead,
                    base=unit.char_start,
                    pages=unit.pages,
                    line_start=unit.line_start,
                    line_end=unit.line_end,
                )
                if pieces[0].tokens <= size - lead:
                    self._release_pending()
                else:
                    self._pending.clear()
                    pieces = self._split_text(
                        unit.text,
                        section,
                        position,
                        size=size,
                        base=unit.char_start,
                        pages=unit.pages,
                        line_start=unit.line_start,
                        line_end=unit.line_end,
                    )
        for piece in pieces:
            self._add(piece)

    def _add(self, piece: _Piece) -> None:
        cost = piece.tokens + (self._separator_cost if self._open else 0)
        if self._open and would_exceed(self._used, cost, self._chunker.size):
            self._flush()
            cost = piece.tokens
        self._open.append(piece)
        self._used += cost

    def _table(self, unit: Unit, section: int, unit_index: int, position: int) -> None:
        texts = table_texts(unit, self._chunker.size, self._chunker.count_tokens)
        table_id = self._unit_ids[section, unit_index]
        spans = _table_page_spans(unit, len(texts))
        whole = len(texts) == 1
        for text in texts:
            self._emit(
                text,
                PageProvenance(
                    page_spans=spans,
                    line_start=unit.line_start if whole else None,
                    line_end=unit.line_end if whole else None,
                ),
                [section],
                position,
                kind="table",
                table=table_id,
            )

    def _flush(self) -> None:
        pieces = self._open
        if not pieces:
            return
        text = _SEPARATOR.join(piece.text for piece in pieces)
        # A packed heading has no bounds and lies outside the body, so only body
        # pieces decide the range. A body piece without bounds would leave part of
        # the chunk's body unlocated.
        body_pieces = [piece for piece in pieces if not piece.is_heading]
        line_starts = [
            piece.line_start for piece in body_pieces if piece.line_start is not None
        ]
        line_ends = [
            piece.line_end for piece in body_pieces if piece.line_end is not None
        ]
        bounded = len(line_starts) == len(line_ends) == len(body_pieces)
        lines_known = bool(body_pieces) and bounded
        provenance: TextProvenance | PageProvenance
        if self._is_text:
            starts = [piece.start for piece in pieces if piece.start is not None]
            ends = [piece.end for piece in pieces if piece.end is not None]
            if not starts or not ends:
                raise ChunkingError("a text chunk holds no text offsets")
            provenance = TextProvenance(
                char_start=min(starts),
                char_end=max(ends),
                line_start=min(line_starts) if lines_known else None,
                line_end=max(line_ends) if lines_known else None,
            )
            # The source slice keeps any heading that sits between two pieces, so
            # the body length matches the offsets and fetch can slice it.
            body_text = self._text[provenance.char_start : provenance.char_end]
        else:
            provenance = PageProvenance(
                page_spans=_by_page([span for piece in pieces for span in piece.pages]),
                line_start=min(line_starts) if lines_known else None,
                line_end=max(line_ends) if lines_known else None,
            )
            body_text = _SEPARATOR.join(
                piece.text for piece in pieces if not piece.is_heading
            )
        covered = sorted({piece.section for piece in pieces if not piece.is_heading})
        self._emit(text, provenance, covered, pieces[0].position, body_text=body_text)
        self._open, self._used = [], 0

    def _covered_section_ids(self, covered: list[int]) -> list[UUID]:
        if not self._sections_in_graph:
            return []
        return [self._section_ids[i] for i in covered]

    def _parent_and_order(
        self,
        table: UUID | None,
        ancestor: int | None,
        position: int,
        index: int,
    ) -> tuple[UUID, int]:
        if table is not None:
            return table, index
        if ancestor is None or not self._sections_in_graph:
            return self._document_id, position
        return self._section_ids[ancestor], position

    def _emit(
        self,
        text: str,
        provenance: TextProvenance | PageProvenance,
        covered: list[int],
        position: int,
        kind: Literal["text", "table"] = "text",
        *,
        table: UUID | None = None,
        body_text: str | None = None,
    ) -> None:
        ancestor = None if not covered else common_ancestor(self._sections, covered)
        index = len(self._chunks)
        fingerprint = self._chunker.fingerprint
        section_ids = self._covered_section_ids(covered)
        parent, order = self._parent_and_order(table, ancestor, position, index)
        order = self._orders.take(parent, order)
        self._chunks.append(
            Chunk(
                id=chunk_id(self._document_id, self._version, fingerprint, index),
                document_node_id=self._document_id,
                content_hash=self._content_hash,
                index=index,
                text=text,
                body_text=text if body_text is None else body_text,
                provenance=provenance,
                heading_path=[] if ancestor is None else self._paths[ancestor],
                content_kind=kind,
                chunker=CHUNKER_NAME,
                chunker_hash=fingerprint,
                schema_fingerprint=self._schema_fingerprint,
                extraction_fingerprint=self._extraction_fingerprint,
                section_ids=section_ids,
            )
        )
        self._placements.append(
            ChunkPlacement(chunk_index=index, parent_node_id=parent, order=order)
        )
