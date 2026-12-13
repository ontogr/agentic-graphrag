"""Integration tests for the entity resolution pipeline.

The full Resolver flow chains ExactMatch and FuzzyMatch over real comparator
instances. Similar names that are not near-identical are asked about after the
commit, not during resolution.
"""

import hashlib
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.provenance import TextProvenance
from agrag.ingestion.resolve import (
    ComparisonVerdict,
    ExactMatch,
    FuzzyMatch,
    GraphCandidateSource,
    Resolver,
)


def _candidate_source() -> GraphCandidateSource:
    """Build a GraphCandidateSource for in-batch blocking tests.

    candidates_for never touches a store, so both dependencies are mocks.
    """
    return GraphCandidateSource(graph_store=AsyncMock(), embedder=MagicMock())


_DOC_ID = uuid4()


def _chunk(text: str = "context") -> Chunk:
    """Build a minimal Chunk."""
    return Chunk(
        id=uuid4(),
        document_node_id=_DOC_ID,
        text=text,
        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        provenance=TextProvenance(char_start=0, char_end=len(text)),
    )


def _entity(
    text: str,
    label: str = "Person",
    chunk_id: UUID | None = None,
) -> ExtractedEntity:
    """Build a minimal ExtractedEntity."""
    if chunk_id is None:
        chunk_id = uuid4()
    return ExtractedEntity(
        chunk_id=chunk_id,
        label=label,
        text=text,
        char_start=0,
        char_end=len(text),
    )


class TestFuzzyMatchIntegration:
    """FuzzyMatch compares entity pairs using rapidfuzz similarity."""

    async def test_uncertain_for_distinct_entities(self) -> None:
        """FuzzyMatch returns UNCERTAIN when entities are too dissimilar."""
        a = _entity("Ada Lovelace")
        b = _entity("Quantum Physics")
        comparator = FuzzyMatch()

        verdict = await comparator.compare(a, b)

        assert verdict == ComparisonVerdict.UNCERTAIN

    async def test_match_for_renamed_entities(self) -> None:
        """FuzzyMatch returns MATCH when reordered names are very similar."""
        a = _entity("Ada Lovelace")
        b = _entity("Lovelace Ada")
        comparator = FuzzyMatch()

        verdict = await comparator.compare(a, b)

        assert verdict == ComparisonVerdict.MATCH


# ── Full Resolver Flow ─────────────────────────────────────────────────


class TestResolverIntegration:
    """End-to-end resolution with real comparators."""

    async def test_full_pipeline_groups_exact_duplicates(self) -> None:
        """Exact duplicates are grouped; distinct entities stay separate."""
        chunk = _chunk(
            "Ada Lovelace worked at the Analytical Engine Company. "
            "Ada Lovelace was a pioneer. "
            "Charles Babbage designed the engine."
        )
        chunk_id = chunk.id
        entities = [
            _entity("Ada Lovelace", chunk_id=chunk_id),
            _entity("Ada Lovelace", chunk_id=chunk_id),
            _entity("Charles Babbage", chunk_id=chunk_id),
        ]

        resolver = Resolver(
            comparators=[
                ExactMatch(),
                FuzzyMatch(),
            ],
            candidate_source=_candidate_source(),
        )
        result = await resolver.resolve(entities)

        # Ada Lovelace pair should be grouped; Charles alone
        grouped_indices = [g.entity_indices for g in result.groups]
        ada_group = next(g for g in grouped_indices if 0 in g)
        assert set(ada_group) == {0, 1}
        charles_group = next(g for g in grouped_indices if 2 in g)
        assert charles_group == [2]
