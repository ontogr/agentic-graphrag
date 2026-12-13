"""Tests for ranking ambiguous candidate pairs for LLM review.

The ranking tests check the similarity cap and index tie-break.
"""

from agrag.ingestion.resolve.zone_classifier import select_llm_pairs


class TestSelectLlmPairs:
    """select_llm_pairs ranks ambiguous pairs most-similar-first, capped."""

    def test_ranks_by_similarity_descending(self) -> None:
        """Output order follows similarity, not input order."""
        candidates = [(0, 1, 0.82), (2, 3, 0.90), (4, 5, 0.85)]

        assert select_llm_pairs(candidates) == [(2, 3), (4, 5), (0, 1)]

    def test_caps_at_max_pairs(self) -> None:
        """Only the most similar max_pairs pairs are returned."""
        candidates = [(0, 1, 0.82), (2, 3, 0.90), (4, 5, 0.85)]

        assert select_llm_pairs(candidates, max_pairs=2) == [(2, 3), (4, 5)]

    def test_equal_similarity_breaks_ties_by_index(self) -> None:
        """Equal scores keep lower index pairs first, whatever the input order."""
        candidates = [(4, 5, 0.85), (0, 1, 0.85), (2, 3, 0.85)]

        assert select_llm_pairs(candidates, max_pairs=2) == [(0, 1), (2, 3)]

    def test_non_positive_cap_returns_no_pairs(self) -> None:
        """A non-positive cap cannot bypass the LLM review limit."""
        candidates = [(0, 1, 0.82), (2, 3, 0.90)]

        assert select_llm_pairs(candidates, max_pairs=-1) == []
