"""Integration tests for graph searches that read vectors from an external store.

With an external vector store, the graph holds no entity or claim vectors. The
searches must read them from the store, embed only what the store does not hold,
and fail the lists by meaning when the store cannot be read.
"""

from collections.abc import AsyncGenerator, Sequence
from uuid import UUID, uuid4

import pytest

from agrag.common.data_models.discovery import DiscoveryRoute, DiscoveryStatus
from agrag.common.data_models.vector_record import VectorKind, VectorRecord
from agrag.evidence import discover
from agrag.graphdb.base import GraphStore
from tests.integration._backend import isolated_test_store
from tests.integration._fake_vector_store import FakeVectorStore
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence._scripted import OPEN_SCOPE, open_mill


_QUESTION = "Does Ada Brook trust Ren Hale about the cracked mill wheel?"
_GRAPH_ROUTES = [
    DiscoveryRoute.ENTITIES,
    DiscoveryRoute.RELATIONS,
    DiscoveryRoute.CLAIMS,
]


class _RecordingEmbedder(BagOfWordsEmbedder):
    """A bag-of-words embedder that keeps every text it is asked to embed."""

    def __init__(self) -> None:
        """Start with no texts embedded."""
        self.texts: list[str] = []

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Record the texts, then embed them as the bag-of-words embedder does."""
        self.texts.extend(texts)
        return await super().embed(texts)


class _ReadFailingStore(FakeVectorStore):
    """A fake store whose reads fail while ``down`` is set."""

    down = False

    async def fetch(
        self, kind: VectorKind, ids: Sequence[UUID]
    ) -> dict[UUID, VectorRecord]:
        """Fail every read while the store is down."""
        if self.down:
            raise ConnectionError("the vector store is unreachable")
        return await super().fetch(kind, ids)


@pytest.fixture
async def stored_mill() -> AsyncGenerator[tuple[GraphStore, _ReadFailingStore], None]:
    """Write the mill documents with an external store, and return both stores."""
    vector_store = _ReadFailingStore(collection_prefix=uuid4().hex[:8])
    try:
        async with isolated_test_store() as (store, _):
            await open_mill(store, vector_store=vector_store)
            yield store, vector_store
    finally:
        await vector_store.close()


class TestStoredVectors:
    """Graph searches answer from the external store as they do when embedding live."""

    async def test_entity_and_claim_texts_are_not_embedded(
        self, stored_mill: tuple[GraphStore, _ReadFailingStore]
    ) -> None:
        """Only the question and the relation texts reach the embedder."""
        store, vector_store = stored_mill
        live = _RecordingEmbedder()
        expected = await discover(
            store, live, _QUESTION, scope=OPEN_SCOPE, routes=_GRAPH_ROUTES
        )
        stored = _RecordingEmbedder()
        found = await discover(
            store,
            stored,
            _QUESTION,
            scope=OPEN_SCOPE,
            routes=_GRAPH_ROUTES,
            vector_store=vector_store,
        )

        assert expected.entities and expected.claims
        meaning = [
            item
            for item in [*expected.entities.lists, *expected.claims.lists]
            if item.method == "semantic"
        ]
        owned = {hit.matched_text for item in meaning for hit in item.hits}
        assert owned and owned <= set(live.texts)
        assert set(stored.texts) == set(live.texts) - owned
        assert found == expected

    async def test_unreadable_store_fails_the_lists_by_meaning(
        self, stored_mill: tuple[GraphStore, _ReadFailingStore]
    ) -> None:
        """The lists by meaning report failure, and the lists by words still answer."""
        store, vector_store = stored_mill
        vector_store.down = True
        result = await discover(
            store,
            _RecordingEmbedder(),
            _QUESTION,
            scope=OPEN_SCOPE,
            routes=[DiscoveryRoute.ENTITIES, DiscoveryRoute.CLAIMS],
            vector_store=vector_store,
        )

        assert result.entities and result.claims
        lists = {
            (item.view, item.method): item
            for item in [*result.entities.lists, *result.claims.lists]
        }
        assert lists["name and description", "semantic"].status is (
            DiscoveryStatus.FAILED
        )
        assert lists["claim text", "semantic"].status is DiscoveryStatus.FAILED
        assert lists["name and description", "lexical"].hits
        assert lists["claim text", "lexical"].hits
