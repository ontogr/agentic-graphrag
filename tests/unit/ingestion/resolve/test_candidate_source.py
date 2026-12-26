"""Tests for GraphCandidateSource.

Covers how a native vector hit becomes a persisted Entity.
"""

from unittest.mock import AsyncMock, patch
from uuid import uuid4

from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.vector_record import VectorHit
from agrag.ingestion.resolve.candidate_source import GraphCandidateSource


class FixedVectorEmbedder:
    """Embedder that returns one fixed vector for every text."""

    async def embed_one(self, text: str) -> list[float]:
        """Method under test."""
        return [0.1, 0.2]

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Method under test."""
        return [[0.1, 0.2] for _ in texts]


def _mention(text: str, label: str = "Show") -> ExtractedEntity:
    """Build a mention for candidate-source tests."""
    return ExtractedEntity(
        chunk_id=uuid4(),
        label=label,
        text=text,
        char_start=0,
        char_end=len(text),
    )


class TestGraphCandidateSourceGlobalCandidatesFor:
    """global_candidates_for resolves vector hits into persisted entities."""

    async def test_reloaded_entities_keep_their_hit_scores(
        self,
    ) -> None:
        """Filtered reloaded entities retain scores from their own vector hits."""
        graph_store = AsyncMock()
        kept_id = uuid4()
        missing_id = uuid4()
        graph_store.execute_read.return_value = [
            {
                "n": {
                    "id": str(kept_id),
                    "merge_key": "Show:Voyager",
                    "name": "Voyager",
                }
            },
            {
                "n": {
                    "id": str(uuid4()),
                    "merge_key": "Place:Paris",
                    "name": "Paris",
                }
            },
        ]
        source = GraphCandidateSource(
            graph_store=graph_store, embedder=FixedVectorEmbedder()
        )

        with patch(
            "agrag.ingestion.resolve.candidate_source.vector_search",
            new_callable=AsyncMock,
            return_value=[
                VectorHit(
                    id=missing_id,
                    score=0.1,
                    payload={},
                ),
                VectorHit(
                    id=kept_id,
                    score=0.88,
                    payload={},
                ),
            ],
        ):
            candidates = await source.global_candidates_for(_mention("Voyager"))

        assert [entity.id for entity, _ in candidates] == [kept_id]
        assert [score for _, score in candidates] == [0.88]
