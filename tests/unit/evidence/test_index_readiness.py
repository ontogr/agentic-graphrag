"""Search reports an unavailable index instead of a false empty result."""

from unittest.mock import AsyncMock

from agrag.common.data_models.evidence import (
    EvidenceSearchMode,
    EvidenceSearchStatus,
    IndexState,
)
from agrag.common.data_models.index_record import IndexInfo, SearchCall
from agrag.evidence._shared import IndexSpec, indexes_ready
from agrag.evidence.search import search_evidence
from agrag.graphdb.base import GraphStore


class TestIndexReadiness:
    """Index state gates evidence search."""

    async def test_semantic_search_reports_missing_index(self) -> None:
        """A missing vector index does not appear as a no-match result."""
        store = AsyncMock(spec=GraphStore)
        store.execute_read.return_value = []
        store.vector_search_call.return_value = SearchCall("", {})

        result = await search_evidence(
            store,
            AsyncMock(),
            "search phrase",
            mode=EvidenceSearchMode.SEMANTIC,
            limit=5,
            scope=frozenset({"doc://one"}),
        )

        assert result.status is EvidenceSearchStatus.INDEX_NOT_READY
        assert result.index_state is IndexState.NOT_READY
        assert result.hits == []


class TestMultiPropertyReadiness:
    """A leg whose index covers two properties needs both of them."""

    @staticmethod
    def _store(index_name: str | None, properties: list[str]) -> AsyncMock:
        store = AsyncMock(spec=GraphStore)
        params = {} if index_name is None else {"index": index_name}
        store.fulltext_search_call.return_value = SearchCall("call", params)
        store.list_indexes.return_value = [
            IndexInfo(
                name=index_name or "index",
                state="ONLINE",
                population_percent=100.0,
                type="FULLTEXT",
                labels=["Chunk"],
                properties=properties,
            )
        ]
        return store

    async def test_named_index_with_both_properties_is_ready(self) -> None:
        """An exact two-property index satisfies a two-property spec."""
        store = self._store("named", ["text", "heading_text"])

        state = await indexes_ready(
            store, [IndexSpec("FULLTEXT", "Chunk", ("text", "heading_text"))]
        )

        assert state is IndexState.READY

    async def test_body_only_index_is_not_ready(self) -> None:
        """An index on text alone cannot serve a two-property full-text leg."""
        store = self._store("named", ["text"])

        state = await indexes_ready(
            store, [IndexSpec("FULLTEXT", "Chunk", ("text", "heading_text"))]
        )

        assert state is IndexState.NOT_READY

    async def test_unnamed_indexes_cover_each_property(self) -> None:
        """A store that indexes by property needs one ONLINE index per property."""
        store = self._store(None, ["text", "heading_text"])

        state = await indexes_ready(
            store, [IndexSpec("FULLTEXT", "Chunk", ("text", "heading_text"))]
        )

        assert state is IndexState.READY
