"""Search reports an unavailable index instead of a false empty result."""

from unittest.mock import AsyncMock

import pytest

from agrag.common.data_models.evidence import (
    EvidenceSearchMode,
    EvidenceSearchStatus,
    IndexState,
)
from agrag.common.data_models.index_record import IndexInfo, SearchCall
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
            scope=frozenset({"*"}),
        )

        assert result.status is EvidenceSearchStatus.INDEX_NOT_READY
        assert result.index_state is IndexState.NOT_READY
        assert result.hits == []


def _fulltext(*properties: str) -> IndexInfo:
    return IndexInfo(
        name="named",
        state="ONLINE",
        population_percent=100.0,
        type="FULLTEXT",
        labels=["Chunk"],
        properties=list(properties),
    )


class TestMultiPropertyReadiness:
    """A leg whose index covers two properties needs both of them."""

    @pytest.mark.parametrize(
        ("index_name", "indexes", "expected"),
        [
            ("named", [_fulltext("text", "heading_text")], IndexState.READY),
            ("named", [_fulltext("text")], IndexState.NOT_READY),
            (
                None,
                [_fulltext("text"), _fulltext("heading_text")],
                IndexState.READY,
            ),
            (None, [_fulltext("text")], IndexState.NOT_READY),
        ],
        ids=["named_both", "named_body_only", "per_property", "one_property"],
    )
    async def test_lexical_search_needs_both_properties_indexed(
        self,
        index_name: str | None,
        indexes: list[IndexInfo],
        expected: IndexState,
    ) -> None:
        """A store may cover the two properties by one named index or one each."""
        store = AsyncMock(spec=GraphStore)
        store.execute_read.return_value = []
        params = {} if index_name is None else {"index": index_name}
        store.fulltext_search_call.return_value = SearchCall("call", params)
        store.list_indexes.return_value = indexes

        result = await search_evidence(
            store,
            AsyncMock(),
            "search phrase",
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({"*"}),
        )

        assert result.index_state is expected
