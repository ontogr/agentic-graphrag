"""Integration tests for discovering graph records without a passage hit."""

from collections.abc import AsyncGenerator
from typing import Any

import pytest

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.discovery import DiscoveryRoute, DiscoveryStatus
from agrag.evidence import discover
from agrag.graphdb.base import GraphStore
from tests.integration._backend import isolated_test_store
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence._scripted import OPEN_SCOPE, open_mill


_QUESTION = "Does Ada Brook trust Ren Hale about the cracked mill wheel?"


class _NoPassageIndex:
    """A store whose passage indexes cannot be searched."""

    def __init__(self, store: Any) -> None:
        self._store = store

    def __getattr__(self, name: str) -> Any:
        """Return everything else from the real store."""
        return getattr(self._store, name)

    async def fulltext_search_call(self, *, label: str, **kwargs: Any) -> Any:
        """Fail for passages only."""
        if label == CHUNK_LABEL:
            raise RuntimeError("connection lost")
        return await self._store.fulltext_search_call(label=label, **kwargs)

    async def vector_search_call(self, *, label: str, **kwargs: Any) -> Any:
        """Fail for passages only."""
        if label == CHUNK_LABEL:
            raise RuntimeError("connection lost")
        return await self._store.vector_search_call(label=label, **kwargs)


@pytest.fixture
async def store() -> AsyncGenerator[GraphStore, None]:
    """Give a store that holds the mill documents."""
    async with isolated_test_store() as (real, _):
        await open_mill(real)
        yield real


class TestDiscover:
    """The graph routes stand on their own and page like any other list."""

    async def test_graph_results_stay_when_the_passages_fail(
        self, store: GraphStore
    ) -> None:
        """The passages are reported as failed, and the graph lists keep to scope."""
        result = await discover(
            _NoPassageIndex(store),
            BagOfWordsEmbedder(),
            _QUESTION,
            scope=OPEN_SCOPE,
        )
        assert result.entities and result.relations and result.claims
        assert result.passages
        named = {
            hit.record.name for items in result.entities.lists for hit in items.hits
        }

        assert result.passages.status is DiscoveryStatus.FAILED
        assert {"Ada Brook", "Ren Hale"} <= named
        assert "Ira Moss" not in named
        assert result.relations.eligible == 3
        assert result.claims.eligible == 1

    async def test_pages_of_changing_size_give_each_ranked_list_once(
        self, store: GraphStore
    ) -> None:
        """A cursor continues its own list and no other."""

        async def search(**kwargs: Any) -> Any:
            result = await discover(
                store,
                BagOfWordsEmbedder(),
                _QUESTION,
                scope=OPEN_SCOPE,
                routes=[DiscoveryRoute.RELATIONS],
                **kwargs,
            )
            assert result.relations
            return result.relations.lists

        whole = await search(limit=None)
        first = await search(limit=1)

        assert any(item.next_cursor for item in first)
        for every, page in zip(whole, first, strict=True):
            read, cursor = list(page.hits), page.next_cursor
            while cursor:
                [rest] = await search(limit=2, cursor=cursor)
                read += rest.hits
                cursor = rest.next_cursor
            assert read == every.hits
            assert len(read) == every.matched
