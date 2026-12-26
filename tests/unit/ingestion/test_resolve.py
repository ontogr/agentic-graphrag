"""Tests for the comparator, candidate source, and Resolver in ingestion.resolve.

Covers ExactMatch (case/whitespace-insensitive match, otherwise UNCERTAIN,
never NO_MATCH) and FuzzyMatch's fast-path accept (MATCH at or above
threshold, otherwise UNCERTAIN, never NO_MATCH). The Resolver
groups exact identity without evidence.
"""

from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest

from agrag.common.data_models.extraction import ExtractedEntity
from agrag.ingestion.resolve import (
    ComparisonVerdict,
    ExactMatch,
    FuzzyMatch,
    GraphCandidateSource,
    Resolver,
)


def _candidate_source() -> GraphCandidateSource:
    """Build a GraphCandidateSource for pure in-batch blocking tests.

    candidates_for never touches a store, so both dependencies are mocks.
    """
    return GraphCandidateSource(graph_store=AsyncMock(), embedder=MagicMock())


def _entity(
    text: str, label: str = "Person", chunk_id: UUID | None = None
) -> ExtractedEntity:  # noqa: B008
    """Build a minimal ExtractedEntity."""
    if chunk_id is None:
        chunk_id = uuid4()
    return ExtractedEntity(
        chunk_id=chunk_id,
        label=label,
        text=text,
        char_start=0,
        char_end=max(len(text), 1),
    )


# ── Comparators ────────────────────────────────────────────────────────


class TestNameComparators:
    """Name comparators accept a near-identical pair and otherwise defer."""

    @pytest.mark.parametrize(
        ("matcher", "left", "right", "verdict"),
        [
            (ExactMatch(), "ada lovelace", "Ada Lovelace", ComparisonVerdict.MATCH),
            (ExactMatch(), "  Ada  ", "Ada", ComparisonVerdict.MATCH),
            (ExactMatch(), "Ada", "Charles", ComparisonVerdict.UNCERTAIN),
            (FuzzyMatch(), "Ada Lovelace", "Lovelace Ada", ComparisonVerdict.MATCH),
            (FuzzyMatch(), "Apple", "Banana", ComparisonVerdict.UNCERTAIN),
        ],
        ids=["case", "padding", "different-text", "reordered", "dissimilar"],
    )
    async def test_name_comparison_verdict(
        self,
        matcher: ExactMatch | FuzzyMatch,
        left: str,
        right: str,
        verdict: ComparisonVerdict,
    ) -> None:
        """A name comparator matches or defers, and never returns NO_MATCH."""
        assert await matcher.compare(_entity(left), _entity(right)) is verdict


# ── FuzzyMatch ─────────────────────────────────────────────────────────


class TestFuzzyMatch:
    """A fuzzy match records the evidence behind it."""

    async def test_retains_similarity_score_as_match_evidence(self) -> None:
        """The resolver persists the score that produced a fuzzy match."""
        resolver = Resolver(
            comparators=[FuzzyMatch(match_above=0.80)],
            candidate_source=_candidate_source(),
        )

        result = await resolver.resolve(
            [_entity("Ada Lovelace"), _entity("Lovelace Ada")],
            similarity_by_pair={(0, 1): 0.87},
        )

        assert len(result.matches) == 1
        assert result.matches[0].score == 1.0
        assert result.matches[0].similarity == 0.87


# ── Resolver ───────────────────────────────────────────────────────────


class TestResolver:
    """Resolver groups exact-match entities together."""

    @pytest.mark.parametrize(
        "comparators",
        [[ExactMatch()], [ExactMatch(), FuzzyMatch()]],
        ids=["exact", "exact-and-fuzzy"],
    )
    async def test_groups_exact_match(
        self, comparators: list[ExactMatch | FuzzyMatch]
    ) -> None:
        """Two entities with the same text are grouped."""
        resolver = Resolver(
            comparators=comparators,
            candidate_source=_candidate_source(),
        )
        entities = [
            _entity("Ada Lovelace", label="Person"),
            _entity("Ada Lovelace", label="Person"),
            _entity("Charles Babbage", label="Person"),
        ]
        result = await resolver.resolve(entities)
        # Ada Lovelace pair should be in one group, Charles alone
        all_indices = [g.entity_indices for g in result.groups]
        pair_group = next(g for g in all_indices if 0 in g)
        assert set(pair_group) == {0, 1}
        charles_group = next(g for g in all_indices if 2 in g)
        assert charles_group == [2]
