"""Tests for bfs_expand_query and relationship type validation in cypher.relations.

Covers rejecting an unsafe relationship type in every builder that takes one, an
unsupported traversal direction, and clamping depth and limit.
"""

from collections.abc import Callable

import pytest

from agrag.cypher.relations import (
    bfs_expand_query,
    relationship_types_from_query,
    upsert_relation_query,
)


class TestBfsExpandQuery:
    """bfs_expand_query builds a bounded BFS expansion."""

    @pytest.mark.parametrize(
        ("argument", "outside", "bound", "inside"),
        [
            ("depth", 999, 10, 9),
            ("depth", 0, 1, 2),
            ("limit", 99999, 1000, 999),
            ("limit", 0, 1, 2),
        ],
        ids=["depth_above", "depth_below", "limit_above", "limit_below"],
    )
    def test_clamps_depth_and_limit_to_safe_range(
        self, argument: str, outside: int, bound: int, inside: int
    ) -> None:
        """A value outside the range builds the same query as the nearest bound."""
        assert bfs_expand_query(**{argument: outside}) == bfs_expand_query(
            **{argument: bound}
        )
        assert bfs_expand_query(**{argument: bound}) != bfs_expand_query(
            **{argument: inside}
        )

    @pytest.mark.parametrize("direction", ["OUTGOING", "outgoing ", "sideways"])
    def test_invalid_direction_raises_value_error(self, direction: str) -> None:
        """Unsupported directions fail before query construction."""
        with pytest.raises(ValueError, match="expected one of"):
            bfs_expand_query(direction=direction)


class TestRelationTypeValidation:
    """Every builder that interpolates a relationship type validates it."""

    @pytest.mark.parametrize(
        "build",
        [
            lambda bad: bfs_expand_query(relation_types=[bad]),
            lambda bad: relationship_types_from_query(relation_types=[bad]),
            upsert_relation_query,
        ],
        ids=["bfs_expand", "relationship_types_from", "upsert_relation"],
    )
    @pytest.mark.parametrize(
        "bad", ["Bad Type", "TREATS]-() MATCH (x) DETACH DELETE x //"]
    )
    def test_unsafe_relation_type_raises(
        self, build: Callable[[str], object], bad: str
    ) -> None:
        """An injection attempt in a relationship type is rejected."""
        with pytest.raises(ValueError):
            build(bad)
