"""Integration tests for expanding records by one step under a document scope."""

from collections.abc import AsyncGenerator
from typing import TypeVar

import pytest

from agrag.common.data_models.expansion import (
    Connection,
    ConnectionKind,
    Direction,
    EntityRef,
    PassageRef,
    RecordKey,
    RecordKind,
    RecordRef,
    RelationshipRef,
)
from agrag.evidence import expand, expand_many, find_relations, search_evidence
from agrag.evidence._shared import resolve_document_scope
from agrag.evidence.claims import read_visible_claims
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from tests.integration._backend import isolated_test_store, selected_backend
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    make_document,
)
from tests.integration.retrieval.evidence._scripted import (
    FULL_SCOPE,
    LATER,
    LOG,
    OPEN_SCOPE,
    open_mill,
)


_T = TypeVar("_T")
UNKNOWN = "00000000-0000-0000-0000-000000000000"


class QuoteStartRefusedError(Exception):
    """FalkorDB refused the query that reads relations without passage text."""


# Only the reads of relations without passage text. See register entry A25.
refused_on_falkordb = pytest.mark.xfail(
    selected_backend() == "falkordb",
    reason="FalkorDB refuses the quote_start expression (register A25)",
    raises=QuoteStartRefusedError,
    strict=True,
)


def raise_if_refused(caplog: pytest.LogCaptureFixture) -> None:
    """Raise when that refusal, and no other error, is why reads failed."""
    errors = [str(r.exc_info[1]) for r in caplog.records if r.exc_info]
    message = "Type mismatch: expected Boolean but was String"
    if errors and all(message in error for error in errors):
        raise QuoteStartRefusedError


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


async def person(store: GraphStore, name: str, scope: frozenset[str]) -> RecordKey:
    """Return the address of a person that a relation of the scope names."""
    found = await find_relations(
        store, scope=scope, relation_types=["TRUSTS", "NEIGHBOUR_OF"]
    )
    [entity_id] = {
        end.entity_id
        for relation in found.relations
        for end in (relation.source, relation.target)
        if end.name == name
    }
    return RecordKey(kind=RecordKind.ENTITY, id=entity_id)


def targets(links: list[Connection], kind: type[_T]) -> list[_T]:
    """Return the linked records of one model."""
    return [link.target for link in links if isinstance(link.target, kind)]


class TestExpand:
    """The immediate connections of a record, and nothing that the scope hides."""

    async def test_a_batch_gives_what_each_record_gives_alone(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """Records of several kinds read together as they read one by one."""
        store, _ = mill
        ada = await person(store, "Ada Brook", OPEN_SCOPE)
        wanted = {
            RecordKind.ENTITY: [
                ConnectionKind.HOLDER,
                ConnectionKind.MENTION,
                ConnectionKind.MEMBER,
            ],
            RecordKind.CLAIM: [ConnectionKind.HOLDER, ConnectionKind.CLAIM],
            RecordKind.PASSAGE: [ConnectionKind.MENTION, ConnectionKind.CLAIM],
        }
        opened = await expand(
            store, ada, scope=OPEN_SCOPE, connections=wanted[RecordKind.ENTITY]
        )
        records: list[RecordKey | RecordRef] = [
            ada,
            read(opened.holder).records[0].target,
            read(opened.mention).records[0].target,
        ]

        together = await expand_many(
            store, records, scope=OPEN_SCOPE, connections=wanted
        )
        alone = [
            await expand(store, item, scope=OPEN_SCOPE, connections=wanted[item.kind])
            for item in records
        ]

        assert together == alone
        assert [reply.status for reply in together] == ["ok"] * 3
        assert [read(reply.record).kind for reply in together] == [
            item.kind for item in records
        ]

    async def test_what_is_outside_the_scope_is_not_connected(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """A hidden claim reads as missing and a hidden passage is not listed."""
        store, _ = mill
        full = await resolve_document_scope(store, FULL_SCOPE)
        [hidden] = [
            claim
            for claim, _ in await read_visible_claims(store, full)
            if claim.document_key not in OPEN_SCOPE
        ]
        ren = await person(store, "Ren Hale", OPEN_SCOPE)

        gone, missing, opened = await expand_many(
            store,
            [
                RecordKey(kind=RecordKind.CLAIM, id=hidden.claim_id),
                RecordKey(kind=RecordKind.CLAIM, id=UNKNOWN),
                ren,
            ],
            scope=OPEN_SCOPE,
            connections={
                RecordKind.CLAIM: [ConnectionKind.PARTICIPANT],
                RecordKind.ENTITY: [ConnectionKind.MENTION],
            },
        )

        assert gone == missing
        assert gone.status == "unavailable"
        assert {
            p.document_key for p in targets(read(opened.mention).records, PassageRef)
        } == set(OPEN_SCOPE)

    async def test_a_passage_links_to_its_records_and_neighbours(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """A passage gives what it names and claims, and the passages beside it."""
        store, graph = mill
        await graph.add(documents=[make_document(LOG, LATER[LOG].text)])
        found = await find_relations(store, scope=OPEN_SCOPE, relation_types=["TRUSTS"])
        stated = found.relations[0].support[0].evidence_id
        key = RecordKey(kind=RecordKind.PASSAGE, id=stated)
        log = frozenset({LOG})
        searched = await search_evidence(
            store, BagOfWordsEmbedder(), "records rain", scope=log
        )
        keys = [
            RecordKey(kind=RecordKind.PASSAGE, id=hit.evidence_id)
            for hit in searched.hits
        ]

        only = await expand(
            store,
            key,
            scope=OPEN_SCOPE,
            connections=[
                ConnectionKind.MENTION,
                ConnectionKind.CLAIM,
                ConnectionKind.PREVIOUS,
                ConnectionKind.NEXT,
            ],
        )
        pieces = await expand_many(store, keys, scope=log)

        assert read(only.previous).total == read(only.next).total == 0
        assert read(only.claim).total == 1
        assert read(only.mention).total == 3
        by_id = {read(piece.record).id: piece for piece in pieces}
        assert len(pieces) > 1
        assert sum(not read(piece.previous).total for piece in pieces) == 1
        for piece in pieces:
            for link in read(piece.next).records:
                back = read(by_id[link.target.id].previous).records
                assert [item.target for item in back] == [piece.record]

    @refused_on_falkordb
    async def test_relations_keep_their_stored_direction(
        self, mill: tuple[GraphStore, Graph], caplog: pytest.LogCaptureFixture
    ) -> None:
        """A direction filters what is asserted, and a symmetric relation stays."""
        store, _ = mill
        ada = await person(store, "Ada Brook", OPEN_SCOPE)
        asked = [ConnectionKind.ASSERTION]

        out, into = [
            await expand(store, ada, scope=OPEN_SCOPE, direction=way, connections=asked)
            for way in (Direction.OUTGOING, Direction.INCOMING)
        ]
        raise_if_refused(caplog)
        [trusts] = [
            link for link in read(out.assertion).records if link.stored_edge == "TRUSTS"
        ]
        ends = await expand(
            store,
            read(trusts.backing),
            scope=OPEN_SCOPE,
            connections=[ConnectionKind.ENDPOINT],
        )
        raise_if_refused(caplog)

        assert sorted(a.orientation for a in read(out.assertion).records) == [
            "outgoing",
            "symmetric",
        ]
        assert sorted(a.orientation for a in read(into.assertion).records) == [
            "incoming",
            "symmetric",
        ]
        assert [
            (e.role, e.target.name)
            for e in read(ends.endpoint).records
            if isinstance(e.target, EntityRef)
        ] == [("source", "Ada Brook"), ("target", "Ren Hale")]
        assert ends.support is None

    @refused_on_falkordb
    async def test_a_hidden_relation_is_missing_and_a_passage_gives_its_own(
        self, mill: tuple[GraphStore, Graph], caplog: pytest.LogCaptureFixture
    ) -> None:
        """A hidden relation reads as missing and no hidden entity is named."""
        store, _ = mill
        full = await find_relations(store, scope=FULL_SCOPE, relation_types=["TRUSTS"])
        [hidden] = [r for r in full.relations if r.target.name == "Ira Moss"]
        ren = await person(store, "Ren Hale", OPEN_SCOPE)
        shown = await find_relations(store, scope=OPEN_SCOPE, relation_types=["TRUSTS"])
        passage = shown.relations[0].support[0].evidence_id

        gone, missing, opened, stated = await expand_many(
            store,
            [
                RecordKey(kind=RecordKind.RELATIONSHIP, id=hidden.relation_id),
                RecordKey(kind=RecordKind.RELATIONSHIP, id=UNKNOWN),
                ren,
                RecordKey(kind=RecordKind.PASSAGE, id=passage),
            ],
            scope=OPEN_SCOPE,
            connections={
                RecordKind.RELATIONSHIP: [ConnectionKind.SUPPORT],
                RecordKind.ENTITY: [ConnectionKind.ASSERTION],
                RecordKind.PASSAGE: [ConnectionKind.SUPPORT],
            },
        )
        raise_if_refused(caplog)

        assert gone == missing
        assert gone.status == "unavailable"
        assert {
            end.name for end in targets(read(opened.assertion).records, EntityRef)
        } == {"Ada Brook"}
        assert len(targets(read(stated.support).records, RelationshipRef)) == 3
