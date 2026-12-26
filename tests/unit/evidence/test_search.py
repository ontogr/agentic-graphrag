"""Unit tests for reciprocal rank fusion, the hybrid search step.

Fusion is pure arithmetic over ranked id lists, so these tests need no store.
"""

import pytest

from agrag.evidence.search import reciprocal_rank_fusion


class TestReciprocalRankFusion:
    """Fused scores reward ids that rank high in more than one list."""

    @pytest.mark.parametrize(
        ("rankings", "expected"),
        [
            ([["a", "b"], ["b"]], {"a": 1 / 11, "b": 1 / 12 + 1 / 11}),
            ([[], []], {}),
        ],
        ids=["two_lists", "no_hits"],
    )
    def test_scores_follow_the_standard_formula(
        self, rankings: list[list[str]], expected: dict[str, float]
    ) -> None:
        """Each list adds 1 / (constant + rank) with ranks starting at 1."""
        scores = reciprocal_rank_fusion(rankings, rrf_k=10)

        assert scores == pytest.approx(expected)
