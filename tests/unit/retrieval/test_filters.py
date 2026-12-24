"""Tests for SearchFilters in agrag.retrieval.filters.

Covers the empty case and label routing: labels never appear in the
property-only filter, since they are node labels rather than node properties.
"""

import pytest

from agrag.retrieval.filters import SearchFilters


class TestSearchFilters:
    """SearchFilters builds property filters and Cypher WHERE."""

    def test_empty_filters_produce_no_property_filter_or_where(self) -> None:
        """Empty filters produce no property filter or WHERE."""
        filters = SearchFilters()
        assert filters.to_property_filter() == {}
        where, params = filters.to_cypher_where()
        assert where == ""
        assert params == {}

    def test_empty_filters_ignore_unused_node_var(self) -> None:
        """Empty SearchFilters returns no WHERE clause without validating node_var."""
        where, params = SearchFilters().to_cypher_where(node_var="n) RETURN n //")
        assert where == ""
        assert params == {}

    def test_labels_absent_from_property_filter(self) -> None:
        """Labels are node labels, never a node property."""
        filters = SearchFilters(labels=["Person"], properties={"status": "active"})
        assert filters.to_property_filter() == {"status": "active"}

    @pytest.mark.parametrize("bad_node_var", ["n) RETURN n //", "node\n"])
    def test_to_cypher_where_rejects_invalid_node_var(self, bad_node_var: str) -> None:
        """Invalid Cypher variable names are rejected before interpolation."""
        for filters in (
            SearchFilters(labels=["Person"]),
            SearchFilters(properties={"status": "active"}),
        ):
            with pytest.raises(ValueError, match="valid Cypher identifier"):
                filters.to_cypher_where(node_var=bad_node_var)
