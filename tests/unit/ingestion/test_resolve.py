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


# ── ExactMatch ─────────────────────────────────────────────────────────


class TestExactMatch:
    """ExactMatch returns MATCH on identical normalized text."""

    @pytest.mark.parametrize(
        ("left", "right"),
        [("ada lovelace", "Ada Lovelace"), ("  Ada  ", "Ada")],
        ids=["case", "padding"],
    )
    async def test_match_ignores_case_and_padding(self, left: str, right: str) -> None:
        """Case differences and surrounding whitespace are ignored."""
        matcher = ExactMatch()
        verdict = await matcher.compare(_entity(left), _entity(right))
        assert verdict is ComparisonVerdict.MATCH

    async def test_uncertain_on_different_text(self) -> None:
        """Different text returns UNCERTAIN, never NO_MATCH."""
        matcher = ExactMatch()
        a = _entity("Ada")
        b = _entity("Charles")
        assert await matcher.compare(a, b) is ComparisonVerdict.UNCERTAIN


# ── FuzzyMatch ─────────────────────────────────────────────────────────


class TestFuzzyMatch:
    """FuzzyMatch fast-path accepts near-identical names, never rejects."""

    async def test_match_above_threshold(self) -> None:
        """Near-identical names return MATCH."""
        matcher = FuzzyMatch()
        a = _entity("Ada Lovelace")
        b = _entity("Lovelace Ada")
        assert await matcher.compare(a, b) is ComparisonVerdict.MATCH

    async def test_uncertain_below_threshold(self) -> None:
        """Dissimilar names defer to later tiers instead of NO_MATCH."""
        matcher = FuzzyMatch()
        a = _entity("Apple")
        b = _entity("Banana")
        assert await matcher.compare(a, b) is ComparisonVerdict.UNCERTAIN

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
