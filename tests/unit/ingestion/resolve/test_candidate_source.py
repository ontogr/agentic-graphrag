"""Tests for GraphCandidateSource.

Covers same-label in-batch blocking with exact index sets and both
global_candidates_for routing branches.

Also covers how a native vector hit becomes a persisted Entity.
"""

from unittest.mock import AsyncMock, MagicMock, patch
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


def _source() -> tuple[GraphCandidateSource, AsyncMock]:
    """Build a source with mocked stores for in-batch tests."""
    graph_store = AsyncMock()
    graph_store.vector_search = AsyncMock()
    source = GraphCandidateSource(
        graph_store=graph_store,
        embedder=MagicMock(),
    )
    return source, graph_store


class TestGraphCandidateSourceInBatch:
    """candidates_for blocks by label within the batch."""

    async def test_never_proposes_cross_label(self) -> None:
        """Only the same-label mention is proposed."""
        source, _ = _source()
        entities = [
            _mention("Ada", label="Person"),
            _mention("Apple", label="Organization"),
            _mention("Charles", label="Person"),
        ]
        assert await source.candidates_for(0, entities) == [2]

    async def test_proposes_all_same_label(self) -> None:
        """Every other same-label mention is proposed in order."""
        source, _ = _source()
        entities = [
            _mention("Ada", label="Person"),
            _mention("Charles", label="Person"),
            _mention("Grace", label="Person"),
        ]
        assert await source.candidates_for(0, entities) == [1, 2]
        assert await source.candidates_for(1, entities) == [0, 2]


class TestGraphCandidateSourceGlobalCandidatesFor:
    """global_candidates_for resolves vector hits into persisted entities."""

    async def test_discards_hits_for_entities_deleted_before_reload(self) -> None:
        """A vector hit deleted before reload cannot remain a resolution candidate."""
        entity_id = uuid4()
        graph_store = AsyncMock()
        graph_store.execute_read.return_value = []
        source = GraphCandidateSource(
            graph_store=graph_store, embedder=FixedVectorEmbedder()
        )

        with patch(
            "agrag.ingestion.resolve.candidate_source.vector_search",
            new_callable=AsyncMock,
            return_value=[
                VectorHit(
                    id=entity_id,
                    score=0.9,
                    payload={"name": "stale vector payload"},
                )
            ],
        ):
            candidates = await source.global_candidates_for(
                _mention("Star Trek: Voyager")
            )

        assert candidates == []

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
