"""Span attribute helpers for retrieval spans."""

from agrag.retrieval.filters import SearchFilters


def filters_json(filters: SearchFilters | None) -> str:
    """Return the scope as JSON, an empty scope when ``filters`` is None.

    Args:
        filters: The scope a search or retriever ran with, or None.

    Returns:
        The scope as JSON, never None, so a span always records it.
    """
    return (filters or SearchFilters()).model_dump_json()
