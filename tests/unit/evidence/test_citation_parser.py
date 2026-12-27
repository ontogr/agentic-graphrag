"""Tests for extracting evidence citations from answer text."""

import pytest

from agrag.evidence.citation import parse_citations, resolve_citation_handles


class TestParseCitations:
    """Citation parsing distinguishes malformed references from normal links."""

    def test_extracts_grouped_ids_and_reports_malformed_citation_tokens(self) -> None:
        """Grouped ids parse; citation-like invalid syntax is retained separately."""
        text = (
            "[ev1:s:12345678-1234-1234-1234-123456789abc:0123456789abcdef:1-2, "
            "ev1:c:12345678-1234-1234-1234-123456789abc:0123456789abcdef:"
            "abcdefab-cdef-abcd-efab-cdefabcdefab]; "
            "[ev2:s:bad], [E1], [1], [ev1:s:unfinished and [ordinary](https://x)"
        )

        parsed = parse_citations(text)

        assert parsed.ids == (
            "ev1:s:12345678-1234-1234-1234-123456789abc:0123456789abcdef:1-2",
            "ev1:c:12345678-1234-1234-1234-123456789abc:0123456789abcdef:"
            "abcdefab-cdef-abcd-efab-cdefabcdefab",
        )
        assert parsed.malformed_tokens == (
            "[ev2:s:bad]",
            "[E1]",
            "[1]",
            "[ev1:s:unfinished and",
        )

    def test_ordinary_markdown_links_are_not_citations(self) -> None:
        """A numeric label in a Markdown link is not treated as a citation."""
        parsed = parse_citations("[1](https://example.test) and [guide](./guide.md)")

        assert parsed.ids == ()
        assert parsed.malformed_tokens == ()

    @pytest.mark.parametrize(
        "text",
        ["[S1bcdf P2bcdf]", "[S1bcdf and P2bcdf]", "[source S1bcdf]", "[S1bcdf.]"],
    )
    def test_unresolved_full_handles_in_brackets_are_reported(self, text: str) -> None:
        """A full handle in brackets is a citation even among other words."""
        parsed = parse_citations(text)

        assert parsed.ids == ()
        assert parsed.malformed_tokens == (text,)

    def test_resolved_handles_in_brackets_parse_as_evidence_ids(self) -> None:
        """Resolved handles in brackets parse, and a short id in prose does not."""
        source = "ev1:s:12345678-1234-1234-1234-123456789abc:0123456789abcdef:1-2"
        passage = (
            "ev1:c:12345678-1234-1234-1234-123456789abc:0123456789abcdef:"
            "abcdefab-cdef-abcd-efab-cdefabcdefab"
        )
        handles = {"S1bcdf": source, "P2bcdf": passage}
        answer = resolve_citation_handles(
            "[S1bcdf and P2bcdf] [source S1bcdf] [see C4 of it]", handles.get
        )

        parsed = parse_citations(answer)

        assert parsed.ids == (source, passage)
        assert parsed.malformed_tokens == ()
