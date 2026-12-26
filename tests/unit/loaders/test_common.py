"""Tests for the Document id of record rows with identical text."""

import pytest

from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat


def _document(**fields: object) -> Document:
    values = {
        "text": "same text",
        "title": "t",
        "uri": "u",
        "source_format": SourceFormat.CSV,
        "family": DocumentFamily.RECORD,
        "content_hash": "dup",
        "loader_name": "csv",
        "char_count": 9,
        "line_count": 1,
        "record_index": 0,
    }
    return Document(**{**values, **fields})


class TestDocumentId:
    """Documents that differ only in where they came from get distinct ids."""

    @pytest.mark.parametrize(
        ("first", "second"),
        [
            ({}, {"record_id": "R1"}),
            ({"source_hash": "s"}, {"source_hash": "s", "record_index": 1}),
            ({"uri": "a.csv"}, {"uri": "b.csv"}),
        ],
        ids=["record-id", "row-position", "source-uri"],
    )
    def test_identical_text_gets_distinct_ids(
        self, first: dict[str, object], second: dict[str, object]
    ) -> None:
        """Rows with the same text must not overwrite each other."""
        assert _document(**first).id != _document(**second).id
