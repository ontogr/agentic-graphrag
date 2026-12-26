"""Tests for chunk node parsing in agrag.retrieval.chunking.

A property dict of a stored Chunk node parses to a Chunk. A malformed Chunk
node is skipped with a warning that names its id, and never raises.
"""

import hashlib
import json
import logging
from uuid import UUID

import pytest

from agrag.retrieval.chunking import parse_chunk_node


CHUNK_ID = "7d1c1f5e-8f0a-4b7e-9c5a-2d3e4f5a6b7c"
DOCUMENT_ID = "3c2b1a09-8e7d-4c6b-a5f4-e3d2c1b0a998"
TEXT_PROVENANCE = json.dumps({"kind": "text", "char_start": 0, "char_end": 5})


def _chunk_properties(**overrides: object) -> dict[str, object]:
    properties: dict[str, object] = {
        "id": CHUNK_ID,
        "document_node_id": DOCUMENT_ID,
        "index": 0,
        "text": "hello",
        "content_hash": hashlib.sha256("hello".encode("utf-8")).hexdigest(),
        "provenance": TEXT_PROVENANCE,
        "heading_path": [],
        "content_kind": "text",
        "created_at": "2026-01-01T00:00:00+00:00",
    }
    properties.update(overrides)
    return properties


class TestParseChunkNode:
    """A well-formed node parses to a Chunk. A malformed one is skipped."""

    @pytest.mark.parametrize(
        "value",
        [
            _chunk_properties(),
            {"id": CHUNK_ID, "properties": _chunk_properties()},
        ],
        ids=["flat", "nested_under_properties"],
    )
    def test_well_formed_node_parses_to_chunk(self, value: object) -> None:
        """A valid property dict yields its Chunk."""
        chunk = parse_chunk_node(value)

        assert chunk is not None
        assert chunk.id == UUID(CHUNK_ID)
        assert chunk.text == "hello"

    @pytest.mark.parametrize(
        "value",
        [
            pytest.param(None, id="none"),
            pytest.param("chunk", id="string"),
            pytest.param(5, id="int"),
            pytest.param([1, 2], id="list"),
            pytest.param({}, id="empty_dict"),
        ],
    )
    def test_value_without_properties_returns_none(self, value: object) -> None:
        """A value that holds no properties is not a chunk."""
        assert parse_chunk_node(value) is None

    @pytest.mark.parametrize(
        "overrides",
        [
            pytest.param({"section_ids": 5}, id="wrong_type"),
            pytest.param(
                {"section_ids": [CHUNK_ID, CHUNK_ID]}, id="section_ids_repeated"
            ),
            pytest.param({"heading_path": ["   "]}, id="heading_path_blank"),
            pytest.param({"provenance": "{not json"}, id="provenance_bad_json"),
            pytest.param({"provenance": "[1, 2]"}, id="provenance_json_list"),
            pytest.param(
                {"provenance": json.dumps({"kind": ["text"]})},
                id="provenance_unhashable_kind",
            ),
            pytest.param(
                {"provenance": "[" * 100_000 + "]" * 100_000},
                id="provenance_deep_nesting",
            ),
        ],
    )
    def test_malformed_chunk_returns_none_and_warns_with_chunk_id(
        self, overrides: dict[str, object], caplog: pytest.LogCaptureFixture
    ) -> None:
        """A chunk whose field has the wrong shape is skipped with its id logged."""
        caplog.set_level(logging.WARNING, logger="agrag.retrieval.chunking")

        assert parse_chunk_node(_chunk_properties(**overrides)) is None

        warnings = [
            record for record in caplog.records if record.levelno == logging.WARNING
        ]
        assert len(warnings) == 1
        assert CHUNK_ID in warnings[0].getMessage()
