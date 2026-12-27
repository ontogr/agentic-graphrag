"""Integration tests for opening records by the handles of one view of the graph."""

import re
from typing import Any

import pytest

from agrag.common.data_models.evidence import EvidenceCoverage, EvidenceSearchMode
from agrag.common.data_models.record_view import HandleKind, SourceScope
from agrag.evidence import (
    EvidenceView,
    ViewChangedError,
    find_relations,
    inspect_entity,
    list_connections,
    open_records,
    open_view,
    search_evidence,
)
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    make_document,
)
from tests.integration.retrieval.evidence._scripted import (
    CRACKED,
    HARBOUR,
    IRA_TRUSTS,
    LATER,
    LEDGER,
    LOG,
    NEIGHBOURS,
    NOTES,
    OPEN_SCOPE,
)


async def stored(store: GraphStore, view: EvidenceView) -> dict[str, str]:
    """Give a handle to a relation, a claim, its cited words and the document."""
    found = await find_relations(
        store, scope=OPEN_SCOPE, relation_types=["NEIGHBOUR_OF"]
    )
    trusts = await find_relations(store, scope=OPEN_SCOPE, relation_types=["TRUSTS"])
    [ada] = [
        r.source.entity_id for r in trusts.relations if r.source.name == "Ada Brook"
    ]
    speaker = await inspect_entity(store, ada, scope=OPEN_SCOPE)
    assert speaker.claims_held
    [claim] = speaker.claims_held.records
    return {
        "relation": view.handle(
            HandleKind.RELATIONSHIP, found.relations[0].relation_id
        ),
        "claim": view.handle(HandleKind.CLAIM, claim.claim_id),
        "span": view.handle(
            HandleKind.SPAN, claim.sources[0].evidence_id, claim.chunk_evidence_id
        ),
        "document": view.handle(HandleKind.DOCUMENT, NOTES),
        "evidence": claim.sources[0].evidence_id,
    }


async def entity(store: GraphStore, view: EvidenceView, name: str) -> str:
    """Give a handle to a person that a relation of the notes names."""
    found = await find_relations(store, scope=OPEN_SCOPE, relation_types=["TRUSTS"])
    [entity_id] = [r.source.entity_id for r in found.relations if r.source.name == name]
    return view.handle(HandleKind.ENTITY, entity_id)


# A stored arrow as a row draws it.
TRUSTS = "\u2500\u2500TRUSTS\u2500\u2500\u2192"


class FlakyStore:
    """A store whose reads fail while a word of the query is set."""

    def __init__(self, store: GraphStore) -> None:
        """Wrap a store that reads as usual until a word is set."""
        self._store = store
        self.failing: str | None = None

    def __getattr__(self, name: str) -> Any:
        """Return everything else from the real store."""
        return getattr(self._store, name)

    async def execute_read(self, statement: str, *args: Any, **kwargs: Any) -> Any:
        """Raise as a lost connection does, or read."""
        if self.failing and self.failing in statement:
            raise RuntimeError("connection lost")
        return await self._store.execute_read(statement, *args, **kwargs)


class TestOpenRecords:
    """Records of every kind open by handle, within one view and its scope."""

    async def test_mixed_handles_each_give_their_own_answer(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """A bad or hidden handle gives its reason and does not stop the others."""
        store, _ = mill
        view = await open_view(store, scope=OPEN_SCOPE, tag="a")
        handles = await stored(store, view)
        ledger = await search_evidence(
            store, BagOfWordsEmbedder(), "mill wheel", scope=frozenset({LEDGER})
        )
        hidden = ledger.hits[0].evidence_id
        asked = [
            *handles.values(),
            hidden,
            "E99a",
            "not-an-id",
            "E1b",
            handles["claim"],
        ]

        reply = await open_records(view, asked, view_id=view.view_id, scope=OPEN_SCOPE)

        assert [item.status for item in reply.items] == [
            *["ok"] * 4,
            "repeated",
            "unavailable",
            "unavailable",
            "malformed",
            "stale",
            "repeated",
        ]
        assert NEIGHBOURS in reply.text
        assert f'"{CRACKED}"' in reply.text
        assert reply.next_cursor is None
        assert "Ira Moss" not in reply.text

    async def test_small_pages_join_to_the_unlimited_reply(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """An item larger than a page comes in pieces, also after other calls."""
        store, _ = mill
        view = await open_view(store, scope=OPEN_SCOPE)
        handles = await stored(store, view)
        asked = [handles["relation"], handles["claim"], handles["span"]]
        here = {"view_id": view.view_id, "scope": OPEN_SCOPE}
        whole = await open_records(view, asked, **here)

        reply = await open_records(view, asked, max_bytes=250, **here)
        replies = [reply]
        while reply.next_cursor:
            await open_records(view, [handles["document"]], **here)
            reply = await open_records(
                view, cursor=reply.next_cursor, max_bytes=250, **here
            )
            replies.append(reply)

        joined = ""
        for part in replies:
            head, body = part.text.split("\n", 1)
            joined += body
            piece = re.search(r"Characters \d+ to (\d+) of (\d+)\.", head)
            if piece is None or piece[1] == piece[2]:
                joined += "\n"
        assert any(not item.whole for part in replies for item in part.items)
        assert joined.rstrip("\n") == whole.text.split("\n", 1)[1]

    async def test_a_change_in_scope_ends_the_view_and_a_hidden_one_does_not(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """Handles of an ended view are stale in the view that follows it."""
        store, graph = mill
        view = await open_view(store, scope=OPEN_SCOPE)
        other = await open_view(store, scope=OPEN_SCOPE, tag="z")
        claim = (await stored(store, view))["claim"]
        here = {"view_id": view.view_id, "scope": OPEN_SCOPE}

        await graph.add(documents=[make_document(LEDGER, "Nothing to report.")])
        kept = await open_records(view, [claim], **here)
        with pytest.raises(ViewChangedError):
            await open_records(view, [claim], view_id=other.view_id, scope=OPEN_SCOPE)
        await graph.add(documents=[make_document(NOTES, "The wheel was repaired.")])
        with pytest.raises(ViewChangedError):
            await open_records(view, [claim], **here)
        after = await open_view(store, scope=OPEN_SCOPE, after=view)
        reply = await open_records(
            after, [claim], view_id=after.view_id, scope=OPEN_SCOPE
        )

        assert [item.status for item in kept.items] == ["ok"]
        assert [item.status for item in reply.items] == ["stale"]

    async def test_a_source_opens_as_words_a_window_or_the_next_passage(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """One cited place gives more or less of the original text on request."""
        store, graph = mill
        await graph.add(documents=[make_document(LOG, LATER[LOG].text)])
        scope = OPEN_SCOPE | {LOG}
        view = await open_view(store, scope=scope)
        span = (await stored(store, view))["span"]
        here = {"view_id": view.view_id, "scope": scope}
        searched = await search_evidence(
            store, BagOfWordsEmbedder(), "records rain", scope=frozenset({LOG})
        )

        exact, window = [
            await open_records(view, [span], source_scope=wanted, **here)
            for wanted in (SourceScope.EXACT, SourceScope.WINDOW)
        ]
        pieces = [hit.evidence_id for hit in searched.hits]
        following = await open_records(
            view, pieces, source_scope=SourceScope.NEXT, **here
        )

        assert NEIGHBOURS not in exact.text
        assert NEIGHBOURS in window.text
        assert "The next passage is P" in following.text
        assert "There is no next passage" in following.text

    async def test_an_entity_opens_with_its_links_and_namesakes(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """What is stored about an entity is counted, and a namesake stays apart."""
        store, graph = mill
        await graph.add(documents=[make_document(HARBOUR, LATER[HARBOUR].text)])
        scope = frozenset({NOTES, HARBOUR})
        found = await find_relations(store, scope=OPEN_SCOPE, relation_types=["TRUSTS"])
        [ren] = [
            r.target.entity_id for r in found.relations if r.target.name == "Ren Hale"
        ]
        view = await open_view(store, scope=scope)
        handle = view.handle(HandleKind.ENTITY, ren)

        reply = await open_records(view, [handle], view_id=view.view_id, scope=scope)

        assert "Ren Hale. Graph entity." in reply.text
        assert "Type: Person" in reply.text
        assert "Separate entities with one of its names: E" in reply.text
        assert [item.status for item in reply.items] == ["ok"]
        assert "3 relationships" in reply.text


class TestListConnections:
    """The records linked to a record come as rows, for what the caller may see."""

    async def test_rows_keep_direction_and_how_a_claim_is_presented(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """Opposite facts stay apart, and a mirrored one is shown once."""
        store, _ = mill
        view = await open_view(store, scope=OPEN_SCOPE)
        ada = await entity(store, view, "Ada Brook")

        reply = await list_connections(
            view, [ada], view_id=view.view_id, scope=OPEN_SCOPE
        )

        rows = re.sub(r" \[[A-Z]\d+\]", "", reply.text)
        assert "reported: The mill wheel is cracked." in rows
        assert "Held by Ada Brook." in rows
        assert (
            rows.count("Ada Brook \u2500\u2500TRUSTS\u2500\u2500\u2192 Ren Hale") == 1
        )
        assert (
            rows.count("Ren Hale \u2500\u2500TRUSTS\u2500\u2500\u2192 Ada Brook") == 1
        )
        [neighbours] = [row for row in rows.split("\n") if "NEIGHBOUR_OF" in row]
        assert "Stored in both directions." in neighbours

    async def test_pages_of_changing_size_give_every_link_once(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """The size of a page changes neither the order nor the rows."""
        store, _ = mill
        view = await open_view(store, scope=OPEN_SCOPE)
        handles = await stored(store, view)
        asked = [handles["claim"], handles["document"]]
        here = {"view_id": view.view_id, "scope": OPEN_SCOPE}
        whole = await list_connections(view, asked, **here)

        page = await list_connections(view, asked, limit=1, **here)
        read = list(page.items)
        while cursor := page.next_cursor:
            page = await list_connections(view, cursor=cursor, limit=2, **here)
            read += page.items

        assert len(whole.items) == whole.total > 3
        assert read == whole.items

    async def test_a_relation_shows_every_open_source_and_no_hidden_one(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """One relation is stated by two open documents and a hidden one."""
        store, graph = mill
        await graph.add(documents=[make_document(HARBOUR, LATER[HARBOUR].text)])
        for key, quote in (
            (HARBOUR, IRA_TRUSTS),
            (LEDGER, "Ren Hale bought the mill wheel."),
        ):
            await store.execute_write(
                "MATCH (:Document {document_key: $key})-[:HAS_PART]->(c:Chunk), "
                "(:Document {document_key: $notes})-[:HAS_PART]->(:Chunk)"
                "-[:MENTIONED_IN]->(a:_Node {name: 'Ada Brook'})"
                "-[r:TRUSTS]->(b:_Node {name: 'Ren Hale'}) "
                "CREATE (c)-[:MENTIONED_IN]->(a) CREATE (c)-[:MENTIONED_IN]->(b) "
                "SET r.source_chunk_ids = r.source_chunk_ids + [c.id], "
                "r.quotes = r.quotes + [c.id + ' ' + $quote] RETURN r.id AS id",
                {"key": key, "notes": NOTES, "quote": quote},
            )
        scope = frozenset({NOTES, HARBOUR})
        view = await open_view(store, scope=scope)
        found = await find_relations(store, scope=scope, relation_types=["TRUSTS"])
        [relation] = [
            r
            for r in found.relations
            if (r.source.name, r.target.name) == ("Ada Brook", "Ren Hale")
        ]
        handle = view.handle(HandleKind.RELATIONSHIP, relation.relation_id)

        reply = await list_connections(
            view,
            [handle],
            view_id=view.view_id,
            scope=scope,
            kinds=[HandleKind.SPAN],
        )

        assert "bought" not in reply.text
        assert len(re.findall(r"^S\d+", reply.text, re.MULTILINE)) == 2
        assert "Ada Brook trusts Ren Hale." in reply.text
        assert IRA_TRUSTS in reply.text

    async def test_a_failed_read_is_not_a_zero(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """The part that failed is named, and the rest is given."""
        real, _ = mill
        store = FlakyStore(real)
        view = await open_view(store, scope=OPEN_SCOPE)
        ada = await entity(store, view, "Ada Brook")
        store.failing = "CLAIM_ABOUT"

        reply = await list_connections(
            view, [ada], view_id=view.view_id, scope=OPEN_SCOPE
        )

        assert "The read of its claims failed. This is not a zero." in reply.text
        assert "Passage of notes" in reply.text
        assert reply.coverage is EvidenceCoverage.INTERRUPTED

    async def test_an_earlier_passage_opened_by_id_says_why_its_links_are_unread(
        self, mill: tuple[GraphStore, Graph]
    ) -> None:
        """An evidence id of an earlier version lists its reason, not zero links."""
        store, graph = mill
        found = await search_evidence(
            store,
            BagOfWordsEmbedder(),
            "cracked",
            mode=EvidenceSearchMode.LEXICAL,
            scope=OPEN_SCOPE,
        )
        [hit, *_] = found.hits
        await graph.add(
            documents=[make_document(NOTES, "Ada Brook repaired the mill wheel.")]
        )
        view = await open_view(store, scope=OPEN_SCOPE)
        here = {"view_id": view.view_id, "scope": OPEN_SCOPE}
        opened = await open_records(view, [hit.evidence_id], **here)
        [item] = opened.items

        reply = await list_connections(view, [item.handle], **here)

        assert reply.coverage is EvidenceCoverage.INTERRUPTED
        assert (
            "Its entities, relationships and claims are not read: "
            "the passage is not current. This is not a zero." in reply.text
        )
