"""Integration tests for inspecting one record under a document scope."""

from collections.abc import AsyncGenerator
from typing import TypeVar
from uuid import uuid4

import pytest

from agrag.evidence import (
    fetch_evidence,
    find_relations,
    inspect_claim,
    inspect_entity,
    inspect_relationship,
)
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from tests.integration._backend import isolated_test_store
from tests.integration.retrieval.evidence._corpus import make_document
from tests.integration.retrieval.evidence._scripted import (
    CRACKED,
    HARBOUR,
    IRA_TRUSTS,
    LATER,
    LEDGER,
    NOTES,
    OPEN_SCOPE,
    open_mill,
)


_T = TypeVar("_T")


def read(value: _T | None) -> _T:
    """Return a part of a result that was asked for."""
    if value is None:
        raise AssertionError("the part was not read")
    return value


@pytest.fixture
async def mill() -> AsyncGenerator[tuple[GraphStore, Graph], None]:
    """Give a store that holds the mill documents, and the graph that wrote them."""
    async with isolated_test_store() as (real, _):
        yield real, await open_mill(real)


async def entity_ids(store: GraphStore, scope: frozenset[str]) -> dict[str, str]:
    """Return the shown id of every person in a relation of the scope, by name."""
    found = await find_relations(
        store, scope=scope, relation_types=["TRUSTS", "NEIGHBOUR_OF"]
    )
    return {
        end.name: end.entity_id
        for relation in found.relations
        for end in (relation.source, relation.target)
    }


class TestInspection:
    """A record is opened with what the graph holds about it, within the scope."""

    async def test_a_speaker_holds_a_claim_that_is_about_something_else(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """The holder and the subject differ, and the claim keeps its exact words."""
        store, _ = mill
        ada = (await entity_ids(store, OPEN_SCOPE))["Ada Brook"]

        speaker = await inspect_entity(store, ada, scope=OPEN_SCOPE)
        [claim] = read(speaker.claims_held).records
        opened = await inspect_claim(store, claim.claim_id, scope=OPEN_SCOPE)
        [wheel] = claim.entity_ids
        subject = await inspect_entity(store, wheel, scope=OPEN_SCOPE)

        assert read(speaker.claims_about).total == 0
        assert read(subject.claims_about).records == [claim]
        assert read(subject.claims_held).total == 0
        [sentence] = read(opened.record).sentences
        fetched = await fetch_evidence(store, [sentence.evidence_id], scope=OPEN_SCOPE)
        assert (sentence.text, sentence.exact) == (CRACKED, True)
        assert [item.text for item in fetched.outcomes] == [CRACKED]
        assert {p.name: p.roles for p in read(opened.participants).records} == {
            "Ada Brook": ["holder"],
            "mill wheel": ["about"],
        }
        assert claim.holder_id not in claim.entity_ids

    async def test_what_is_outside_the_scope_is_not_shown_or_counted(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """A hidden passage gives no text or count, and its records read as missing."""
        store, _ = mill
        full = frozenset({NOTES, LEDGER})
        ren = (await entity_ids(store, OPEN_SCOPE))["Ren Hale"]
        other = (await entity_ids(store, frozenset({LEDGER})))["Ren Hale"]
        namesake = await inspect_entity(store, other, scope=full)
        [owned] = read(namesake.claims_about).records

        opened = await inspect_entity(store, ren, scope=OPEN_SCOPE)
        hidden = await inspect_claim(store, owned.claim_id, scope=OPEN_SCOPE)
        missing = await inspect_claim(store, str(uuid4()), scope=OPEN_SCOPE)
        unseen = await inspect_entity(store, other, scope=OPEN_SCOPE)
        unknown = await inspect_entity(store, str(uuid4()), scope=OPEN_SCOPE)

        assert [item.document_key for item in read(opened.mentions).records] == [NOTES]
        assert read(opened.same_name).total == 0
        assert hidden == missing
        assert unseen == unknown

    async def test_namesakes_stay_apart_and_shared_words_join_a_claim(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """Two things of one name are two records, and a quote finds its claim."""
        store, graph = mill
        await graph.add(documents=[make_document(HARBOUR, LATER[HARBOUR].text)])
        scope = frozenset({NOTES, HARBOUR})
        ids = await entity_ids(store, frozenset({NOTES}))
        found = await find_relations(
            store, scope=scope, relation_types=["TRUSTS", "NEIGHBOUR_OF"]
        )
        [quoted] = [r for r in found.relations if r.source.name == "Ira Moss"]
        [kept] = [
            r
            for r in found.relations
            if r.relation_type == "TRUSTS" and r.source.name == "Ada Brook"
        ]

        person = await inspect_entity(store, ids["Ren Hale"], scope=scope)
        stated = await inspect_relationship(store, quoted.relation_id, scope=scope)
        between = await inspect_relationship(store, kept.relation_id, scope=scope)

        [boat] = read(person.same_name).records
        assert (boat.label, boat.name) == ("Thing", "Ren Hale")
        assert boat.entity_id != read(person.record).entity_id
        [shared] = read(stated.claims).records
        assert shared.claim.text == IRA_TRUSTS
        assert {r.relation_type for r in read(between.parallel).records} == {
            "TRUSTS",
            "NEIGHBOUR_OF",
        }
        assert read(between.parallel).total == 2

    async def test_each_category_is_read_on_with_any_page_size(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """Pages of one category give each of its records once, in one order."""
        store, _ = mill
        found = await find_relations(
            store, scope=OPEN_SCOPE, relation_types=["TRUSTS"], limit=1
        )
        [relation] = found.relations
        opened = relation.relation_id
        every = await inspect_relationship(store, opened, scope=OPEN_SCOPE)

        first = await inspect_relationship(store, opened, scope=OPEN_SCOPE, limit=1)
        rest = await inspect_relationship(
            store, opened, scope=OPEN_SCOPE, cursor=read(first.parallel).next_cursor
        )

        pages = read(first.parallel).records + read(rest.parallel).records
        assert len(pages) == 2
        assert pages == read(every.parallel).records
        assert rest.claims is None
