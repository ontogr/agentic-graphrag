"""Tests for SearchFilters in agrag.retrieval.filters."""

from agrag.retrieval.filters import SearchFilters


def test_property_filter_holds_the_properties_and_never_the_labels() -> None:
    """Labels are node labels, so only properties reach the property filter."""
    filters = SearchFilters(labels=["Person"], properties={"status": "active"})

    assert SearchFilters().to_property_filter() == {}
    assert filters.to_property_filter() == {"status": "active"}
