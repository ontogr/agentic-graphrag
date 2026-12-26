"""Tests for the vector_search helper in agrag.retrieval.methods.vector.

Uses an AsyncMock graph store and a minimal FixedVectorEmbedder. Covers native
per-label search and score-merged results, plus the error for an empty label
list. The graph-store path runs against Neo4j in the integration suite.
"""

from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from agrag.common.data_models.vector_record import VectorHit
from agrag.retrieval.methods.vector import vector_search


class FixedVectorEmbedder:
    """Embedder that returns one fixed vector for every text."""

    async def embed_one(self, text: str) -> list[float]:
        """Method under test."""
        return [0.1, 0.2, 0.3]


class TestVectorSearch:
    """vector_search runs native per-label search on the graph store."""

    async def test_searches_every_label_index_natively(self) -> None:
        """Native search keeps the best hits across labels, by score."""
        person_hit = VectorHit(id=uuid4(), score=0.4, payload={})
        drug_hit = VectorHit(id=uuid4(), score=0.9, payload={})
        weak_hit = VectorHit(id=uuid4(), score=0.1, payload={})
        gs = AsyncMock()

        async def search_by_label(*, label: str, **kwargs: object) -> list[VectorHit]:
            return {"Person": [person_hit, weak_hit], "Drug": [drug_hit]}[label]

        gs.vector_search.side_effect = search_by_label

        hits = await vector_search(
            "q",
            embedder=FixedVectorEmbedder(),
            graph_store=gs,
            labels=["Person", "Drug"],
            limit=2,
            filters=None,
        )

        assert [hit.id for hit in hits] == [drug_hit.id, person_hit.id]

    async def test_native_search_without_labels_raises(self) -> None:
        """Native search with no label to search is a configuration error."""
        gs = AsyncMock()

        with pytest.raises(ValueError, match="at least one label"):
            await vector_search(
                "q",
                embedder=FixedVectorEmbedder(),
                graph_store=gs,
                labels=[],
                limit=10,
                filters=None,
            )
