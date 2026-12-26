"""Candidate generation for in-batch and persisted graph entities."""

from abc import ABC, abstractmethod
from collections.abc import Sequence

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import ExtractedEntity
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.retrieval.filters import SearchFilters
from agrag.retrieval.methods.vector import vector_search
from agrag.vectordb.base import VectorStore


class CandidateSource(ABC):
    """Narrows which in-batch entity pairs resolution compares."""

    @abstractmethod
    async def candidates_for(
        self, index: int, entities: list[ExtractedEntity]
    ) -> list[int]:
        """Return indices worth comparing against ``entities[index]``."""


class GraphCandidateSource(CandidateSource):
    """Block by label in-batch. Search persisted entities globally with ANN."""

    def __init__(
        self,
        *,
        graph_store: GraphStore,
        embedder: Embedder,
        entity_labels: Sequence[str] = (),
        limit: int = 50,
        vector_store: VectorStore | None = None,
    ) -> None:
        """Create a candidate source backed by the configured graph indexes."""
        self.graph_store = graph_store
        self.embedder = embedder
        self.vector_store = vector_store
        self.entity_labels = tuple(entity_labels)
        self.limit = limit

    async def candidates_for(
        self, index: int, entities: list[ExtractedEntity]
    ) -> list[int]:
        """Return every other mention sharing the indexed mention's label."""
        label = entities[index].label
        return [
            other_index
            for other_index, entity in enumerate(entities)
            if other_index != index and entity.label == label
        ]

    async def global_candidates_for(
        self, mention: ExtractedEntity
    ) -> list[tuple[Entity, float]]:
        """Return persisted entities found by the native vector search.

        Each candidate is paired with the cosine similarity of the
        ``VectorHit`` it came from. The association is keyed by hit id, never
        by position: either branch can drop an entity (malformed payload,
        label mismatch, failed load) without dropping the corresponding
        score, so zipping the two lists positionally would silently shift
        scores onto the wrong entities.

        Returns:
            ``(Entity, score)`` pairs in hit order. ``score`` is ``0.0`` for
            an entity whose id is absent from the hit map, which should not
            happen since candidate ids come from those same hits.

        Raises:
            Exception: The embedding, the vector search, or the graph read
                failed. An empty list means the search ran and found no
                candidate.
        """
        hits = await vector_search(
            mention.text,
            embedder=self.embedder,
            graph_store=self.graph_store,
            labels=(mention.label,),
            limit=self.limit,
            filters=SearchFilters(labels=[mention.label]),
            vector_store=self.vector_store,
            hybrid=False,
        )
        if not hits:
            return []
        hit_scores = {hit.id: hit.score for hit in hits}
        live_entities = await load_entities(self.graph_store, [hit.id for hit in hits])
        entities = [
            entity
            for hit in hits
            if (entity := live_entities.get(hit.id)) is not None
            and entity.label == mention.label
        ]
        return [(entity, hit_scores.get(entity.id, 0.0)) for entity in entities]
