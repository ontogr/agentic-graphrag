"""Integration tests for one search that returns a group for each kind of record."""

import re
from typing import Any

import pytest

from agrag.common.data_models.discovery import DiscoveryRoute
from agrag.common.data_models.record_view import HandleKind, RecordGroup
from agrag.evidence import EvidenceView, open_view, search_records
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence._join import join_equal_names
from tests.integration.retrieval.evidence._scripted import (
    FULL_SCOPE,
    NOTES,
    SCHEMA,
)


_QUESTION = "Does Ada Brook trust Ren Hale about the cracked mill wheel?"


async def _search(view: EvidenceView, *args: Any, **kwargs: Any) -> list[RecordGroup]:
    """Search in the scope of a view."""
    return await search_records(
        view,
        BagOfWordsEmbedder(),
        *args,
        view_id=view.view_id,
        scope=view.scope,
        **kwargs,
    )


_NAMED_DOCUMENT = re.compile(r"\bD[1-9][0-9]{0,8}[a-z]{0,8}\b")


def _named_documents(view: EvidenceView, text: str) -> set[str]:
    """Return the keys of the documents that a text names by handle."""
    handles = _NAMED_DOCUMENT.findall(text)
    return {address.id for handle in handles if (address := view.address(handle))}


class TestGroupedSearch:
    """The groups are complete, and one document can be searched alone."""

    async def test_small_pages_give_every_row_of_each_group_once(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """A group can be continued after the others were, whatever its page size."""
        store, _ = mill
        view = await open_view(store, scope=FULL_SCOPE)
        whole = await _search(view, _QUESTION, rows=100)
        first = await _search(view, _QUESTION, rows=1)

        assert [group.route for group in whole] == list(DiscoveryRoute)
        assert not any(group.next_cursor for group in whole)
        for every, page in zip(whole, first, strict=True):
            read, cursor = list(page.items), page.next_cursor
            while cursor:
                [more] = await _search(view, cursor=cursor, rows=2)
                assert more.route is every.route
                read += more.items
                cursor = more.next_cursor
            assert len(read) > 1
            assert read == every.items

        for group in await _search(view, _QUESTION, rows=100, max_bytes=1200):
            listed = {key for item in group.items for key in item.documents}
            assert _named_documents(view, group.text) <= listed

    async def test_one_document_is_searched_alone_under_the_same_ids(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """Nothing that only another document states is found or counted."""
        store, _ = mill
        await join_equal_names(store, SCHEMA, ["Person"])
        view = await open_view(store, scope=FULL_SCOPE)
        whole = await _search(view, "Ren Hale", rows=100)
        document = view.handle(HandleKind.DOCUMENT, NOTES)
        groups = await _search(view, "Ren Hale", within=document, rows=100)
        text = "\n".join(group.text for group in groups)
        entities, relations, claims, passages = groups

        assert "Ira Moss" not in text
        assert "bought" not in text
        assert (entities.total, relations.total, claims.total) == (3, 3, 1)
        assert passages.total == 1
        [ren] = re.findall(r"(E\d+)  Ren Hale", entities.text)
        assert f"{ren}  Ren Hale" in whole[0].text
        assert "Ira Moss" in whole[1].text
        with pytest.raises(ValueError, match="not a document"):
            await _search(view, "Ren Hale", within=ren)
        with pytest.raises(ValueError, match="at least one kind"):
            await _search(view, "Ren Hale", routes=[])
