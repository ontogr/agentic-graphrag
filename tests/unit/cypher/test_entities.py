"""Tests for the node-focused Cypher query builders in agrag.cypher.entities.

Covers identifier validation, parametrized over injection-shaped inputs
(spaces, backticks, semicolons, leading digits, dots, hyphens). Verifies that
upsert_node_query and upsert_survivor_query reject unsafe or empty labels, and
that filter_clause rejects an unsafe field name and upsert_relation_query an
unsafe relationship type.
"""

import pytest

from agrag.cypher.entities import (
    fetch_all_by_label_query,
    filter_clause,
    upsert_node_query,
    upsert_survivor_query,
    validate_identifier,
)
from agrag.cypher.relations import upsert_relation_query


class TestValidateIdentifier:
    """validate_identifier rejects unsafe identifiers."""

    @pytest.mark.parametrize(
        "bad",
        [
            "",
            " ",
            "Person Node",
            "Person`x",
            "Person;DROP",
            "1Node",
            "Person.Node",
            "Person\n",
        ],
    )
    def test_rejects_injection(self, bad: str) -> None:
        """Spaces, punctuation, leading digits, and trailing newlines fail."""
        with pytest.raises(ValueError):
            validate_identifier(bad)


class TestUpsertNodeQuery:
    """upsert_node_query validates its labels."""

    def test_rejects_unsafe_label(self) -> None:
        """An unsafe label raises before the query is built."""
        with pytest.raises(ValueError):
            upsert_node_query(["Bad Label"])

    def test_validates_every_label_in_a_compound_set(self) -> None:
        """An unsafe label anywhere in the set raises."""
        with pytest.raises(ValueError):
            upsert_node_query(["Chunk", "Bad Label"])

    def test_rejects_empty_labels(self) -> None:
        """An empty label set raises rather than building a labelless MERGE."""
        with pytest.raises(ValueError):
            upsert_node_query([])


class TestUpsertSurvivorQuery:
    """upsert_survivor_query sets the leaf and ancestor labels."""

    def test_rejects_unsafe_label(self) -> None:
        """An unsafe label in the list raises before the query is built."""
        with pytest.raises(ValueError):
            upsert_survivor_query(["Vendor", "Bad Label"])

    def test_rejects_empty_labels(self) -> None:
        """An empty label list raises rather than building a labelless SET."""
        with pytest.raises(ValueError):
            upsert_survivor_query([])


class TestFetchAllByLabelQuery:
    """fetch_all_by_label_query returns only nodes whose leaf label matches."""

    def test_rejects_unsafe_label(self) -> None:
        """An unsafe label raises before the query is built."""
        with pytest.raises(ValueError):
            fetch_all_by_label_query("Bad Label")


class TestFilterClause:
    """filter_clause turns a flat-dict filter into a WHERE clause."""

    @pytest.mark.parametrize("bad_field", ["bad field", "status\n"])
    def test_rejects_bad_field(self, bad_field: str) -> None:
        """A non-identifier field name raises."""
        with pytest.raises(ValueError):
            filter_clause({bad_field: 1})

    def test_builds_node_where_clause(self) -> None:
        """Non-empty filters emit parameterized predicates on ``node``."""
        where, params = filter_clause({"status": "active", "tag": ["a", "b"]})
        assert where == "WHERE node.status = $filter_status AND node.tag IN $filter_tag"
        assert params == {"filter_status": "active", "filter_tag": ["a", "b"]}

    def test_empty_filters_return_empty_clause(self) -> None:
        """Empty filters return an empty WHERE clause and parameter dict."""
        where, params = filter_clause({})
        assert where == ""
        assert params == {}


@pytest.mark.parametrize("bad", ["Bad Type", "TREATS]-() MATCH (x) DETACH DELETE x //"])
def test_unsafe_relation_type_raises(bad: str) -> None:
    """An injection attempt in a relationship type is rejected."""
    with pytest.raises(ValueError):
        upsert_relation_query(bad)
