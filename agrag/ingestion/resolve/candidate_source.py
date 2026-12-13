"""Candidate generation for in-batch and persisted graph entities."""

from abc import ABC, abstractmethod
from collections.abc import Sequence

from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import ExtractedEntity
from agrag.common.data_models.stage_failure import StageFailure
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.loaders.types import ErrorPolicy
from agrag.observability import record_stage_failure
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


async def read_candidates(
    source: GraphCandidateSource,
    mention: ExtractedEntity,
    *,
    error_policy: ErrorPolicy,
) -> tuple[list[tuple[Entity, float]], StageFailure | None]:
    """Read the persisted candidates for one mention, or report the failure.

    A failed read is not an empty result: a mention with no candidates would
    become a new entity, so the caller must skip a mention whose read failed.

    Args:
        source: The candidate source to read.
        mention: The mention to find persisted candidates for.
        error_policy: RAISE propagates the failure; any other policy
            returns it as a StageFailure.

    Returns:
        The ``(Entity, score)`` pairs and None when the read succeeded, or
        an empty list and the StageFailure when it failed.

    Raises:
        Exception: The read failed and ``error_policy`` is RAISE.
    """
    try:
        return await source.global_candidates_for(mention), None
    except Exception as exc:  # noqa: BLE001
        if error_policy is ErrorPolicy.RAISE:
            raise
        trace_id, span_id = record_stage_failure(exc)
        return [], StageFailure(
            item_id=str(mention.text),
            error_type=type(exc).__name__,
            error_message=str(exc),
            trace_id=trace_id,
            span_id=span_id,
        )


class PersistedCandidateSource(CandidateSource):
    """Supplies only candidate pairs between new mentions and raw graph entities."""

    def __init__(self, candidates_by_index: dict[int, list[int]]) -> None:
        """Create a source from mention-indexed persisted candidate indices."""
        self.candidates_by_index = candidates_by_index

    async def candidates_for(
        self, index: int, entities: list[ExtractedEntity]
    ) -> list[int]:
        """Return persisted candidates for a newly extracted mention."""
        return self.candidates_by_index.get(index, [])
