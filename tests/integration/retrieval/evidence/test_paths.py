"""Integration tests for the shortest chains of stated relations.

One note says who trusts whom. A second note states a shorter way between two of the
people, which the scope leaves out.
"""

import re
from collections.abc import AsyncGenerator

import pytest

from agrag.common.data_models.evidence import EvidenceCoverage
from agrag.common.data_models.record_view import HandleKind
from agrag.evidence import EvidenceView, ViewChangedError, find_paths, open_view
from tests.integration._backend import isolated_test_store
from tests.integration.retrieval.evidence._corpus import make_document
from tests.integration.retrieval.evidence._join import join_equal_names
from tests.integration.retrieval.evidence._scripted import (
    LATER,
    PUPILS,
    SCHEMA,
    SECRET,
    open_mill,
)


@pytest.fixture
async def people() -> AsyncGenerator[tuple[EvidenceView, dict[str, str]], None]:
    """Give a view of the open note with the handle of each person."""
    async with isolated_test_store() as (store, _):
        graph = await open_mill(store)
        await graph.add(
            documents=[make_document(k, LATER[k].text) for k in (PUPILS, SECRET)]
        )
        rows = await store.execute_read(
            "MATCH (:Document {document_key: $key})-[:HAS_PART]->(:Chunk)"
            "-[:MENTIONED_IN]->(person:Person) "
            "RETURN DISTINCT person.name AS name, person.id AS id",
            {"key": PUPILS},
        )
        await join_equal_names(store, SCHEMA, ["Person"])
        view = await open_view(store, scope=frozenset({PUPILS}))
        yield (
            view,
            {
                str(r["name"]): view.handle(HandleKind.ENTITY, str(r["id"]))
                for r in rows
            },
        )


def _plain(text: str) -> str:
    """Return a text without its handles."""
    return re.sub(r" \[[A-Z]\d+\]|\b[A-Z]\d+(?:  |, )", "", text)


# Writes to the people. A visible relation is one that a passage of the scope states.
ADD_ANA_TRUSTS_ELI = """
MATCH (:Document {document_key: $key})-[:HAS_PART]->(c:Chunk)
    -[:MENTIONED_IN]->(a:_Node {name: 'Ana'}),
    (c)-[:MENTIONED_IN]->(e:_Node {name: 'Eli'})
WITH c, a, e LIMIT 1
CREATE (a)-[:TRUSTS {id: 'ana-trusts-eli',
    source_chunk_ids: [c.id], quotes: [c.id + ' Ana trusts Eli.']}]->(e)
"""
REMOVE_HIDDEN_ANA_TRUSTS_FAY = """
MATCH (:_Node {name: 'Ana'})-[r:TRUSTS]->(:_Node {name: 'Fay'})
DELETE r
"""

_NAMED_DOCUMENT = re.compile(r"\bD[1-9][0-9]{0,8}[a-z]{0,8}\b")


def _named_documents(view: EvidenceView, text: str) -> set[str]:
    """Return the keys of the documents that a text names by handle."""
    handles = _NAMED_DOCUMENT.findall(text)
    return {address.id for handle in handles if (address := view.address(handle))}


class TestPaths:
    """Every shortest chain is found, and nothing that is no stated relation."""

    async def test_every_shortest_chain_keeps_the_stored_arrows(
        self,
        people: tuple[EvidenceView, dict[str, str]],
    ) -> None:
        """Two chains are equally short, and one of them has two links in a step."""
        view, handle = people
        access = {"view_id": view.view_id, "scope": view.scope}

        found = await find_paths(view, handle["Ana"], handle["Dov"], **access)

        text = _plain(found.text)
        assert found.total == len(found.items) == 2
        assert found.next_cursor is None
        assert "Ana; Ben; Dov" in text
        assert "Ana; Cem; Dov" in text
        assert "Step 2: Dov \u2500\u2500TRUSTS\u2500\u2500\u2192 Ben." in text
        assert "Step 2: Cem \u2500\u2500TRUSTS\u2500\u2500\u2192 Dov." in text
        assert text.count("NEIGHBOUR_OF") == 1
        assert text.count("Stated in") == 5

    async def test_a_hidden_note_and_a_shared_passage_join_nobody(
        self,
        people: tuple[EvidenceView, dict[str, str]],
    ) -> None:
        """The hidden short way does not show, and a meeting is not a relation."""
        view, handle = people
        access = {"view_id": view.view_id, "scope": view.scope}

        same = await find_paths(view, handle["Ana"], handle["Ana"], **access)
        assert "the same entity" in same.text
        longer = await find_paths(view, handle["Ana"], handle["Fay"], **access)
        nobody = await find_paths(view, handle["Ana"], handle["Eli"], **access)

        assert longer.total == 2
        assert "Every chain has 3 steps" in longer.text
        assert "secret" not in longer.text
        assert nobody.total == 0
        assert nobody.coverage is EvidenceCoverage.EXHAUSTED

    async def test_a_stopped_search_goes_on_and_gives_each_chain_once(
        self,
        people: tuple[EvidenceView, dict[str, str]],
    ) -> None:
        """An unfinished search never reads as an answer, and small pages add up."""
        view, handle = people
        access = {"view_id": view.view_id, "scope": view.scope}
        ends = (handle["Ana"], handle["Fay"])
        whole = await find_paths(view, *ends, **access)

        page = await find_paths(view, *ends, seconds=0, **access)
        stops = 0
        while page.coverage is EvidenceCoverage.INTERRUPTED:
            assert not page.items
            stops += 1
            page = await find_paths(view, cursor=page.next_cursor, seconds=0, **access)
        pages = [await find_paths(view, *ends, max_bytes=600, **access)]
        while cursor := pages[-1].next_cursor:
            pages.append(await find_paths(view, cursor=cursor, max_bytes=600, **access))

        assert stops > 1
        assert page.text == whole.text
        assert len(pages) > 1
        assert [item for part in pages for item in part.items] == whole.items
        for part in [whole, *pages]:
            listed = {key for item in part.items for key in item.documents}
            assert _named_documents(view, part.text) <= listed

    async def test_a_visible_change_while_paused_ends_the_search(
        self,
        people: tuple[EvidenceView, dict[str, str]],
    ) -> None:
        """A paused search is refused, and never reports that no chain exists."""
        view, handle = people
        access = {"view_id": view.view_id, "scope": view.scope}
        paused = await find_paths(
            view, handle["Ana"], handle["Eli"], seconds=0, **access
        )
        assert paused.coverage is EvidenceCoverage.INTERRUPTED

        await view.store.execute_write(ADD_ANA_TRUSTS_ELI, {"key": PUPILS})

        with pytest.raises(ViewChangedError):
            await find_paths(view, cursor=paused.next_cursor, **access)

    async def test_a_hidden_change_lets_a_paused_search_go_on(
        self,
        people: tuple[EvidenceView, dict[str, str]],
    ) -> None:
        """Passages and relationships outside the scope do not end a search."""
        view, handle = people
        access = {"view_id": view.view_id, "scope": view.scope}
        ends = (handle["Ana"], handle["Fay"])
        whole = await find_paths(view, *ends, **access)
        page = await find_paths(view, *ends, seconds=0, **access)

        await view.store.execute_write(REMOVE_HIDDEN_ANA_TRUSTS_FAY, {})
        while page.coverage is EvidenceCoverage.INTERRUPTED:
            page = await find_paths(view, cursor=page.next_cursor, seconds=0, **access)

        assert page.text == whole.text
