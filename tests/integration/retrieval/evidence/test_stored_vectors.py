"""Integration tests for graph searches that read stored vectors.

With an external vector store, the graph holds no entity or claim vectors. The
searches must read them from the store, embed only what the store does not hold,
and fail the lists by meaning when the store cannot be read.

In the default setup the graph stores the entity, claim and relation vectors. A
search over such a graph embeds only the question. When an add cannot embed the
relation texts, the search embeds them until a later write stores them.
"""

import asyncio
from array import array
from collections.abc import AsyncGenerator, Sequence
from uuid import UUID, uuid4

import pytest

from agrag.common.data_models.discovery import (
    DiscoveryResult,
    DiscoveryRoute,
    DiscoveryStatus,
)
from agrag.common.data_models.vector_record import VectorKind, VectorRecord
from agrag.evidence import discover
from agrag.graphdb.base import GraphStore
from tests.integration._backend import isolated_test_store
from tests.integration._fake_vector_store import FakeVectorStore
from tests.integration._matching import (
    configure_server_model,
    join_first_two,
    join_marked,
)
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence._scripted import (
    DOCUMENTS,
    FULL_SCOPE,
    IRA_TRUSTS,
    LATER,
    LEDGER,
    NEIGHBOURS,
    NOTES,
    OPEN_SCOPE,
    SHORT_NAME,
    Facts,
    open_mill,
)


_QUESTION = "Does Ada Brook trust Ren Hale about the cracked mill wheel?"
_ALL_DOCUMENTS = frozenset({"*"})
_EXTRA = "mill://extra"
_GRAPH_ROUTES = [
    DiscoveryRoute.ENTITIES,
    DiscoveryRoute.RELATIONS,
    DiscoveryRoute.CLAIMS,
]


async def _search(store: GraphStore) -> tuple[DiscoveryResult, list[str]]:
    """Search with a fresh embedder, and return the result and the texts it embedded."""
    embedder = _ExactRecordingEmbedder()
    result = await discover(
        store, embedder, _QUESTION, scope=_ALL_DOCUMENTS, routes=_GRAPH_ROUTES
    )
    return result, embedder.texts


async def _stored_texts(vector_store: FakeVectorStore) -> list[str]:
    """Return the text of every record that the external store holds."""
    texts: list[str] = []
    for kind in VectorKind:
        ids = await vector_store.list_ids(kind)
        records = await vector_store.fetch(kind, ids)
        texts.extend(record.text for record in records.values())
    return texts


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
    """A fake store whose reads of the ``down`` collection fail."""

    down: VectorKind | None = None

    async def fetch(
        self, kind: VectorKind, ids: Sequence[UUID]
    ) -> dict[UUID, VectorRecord]:
        """Fail a read of the collection that is down."""
        if kind is self.down:
            # A real read takes a while to fail, so the other lists run meanwhile.
            await asyncio.sleep(0.5)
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

    async def test_only_the_question_is_embedded(
        self, stored_mill: tuple[GraphStore, _ReadFailingStore]
    ) -> None:
        """Entity, claim and relation vectors come from the store."""
        store, vector_store = stored_mill
        live = _RecordingEmbedder()
        expected = await discover(
            store, live, _QUESTION, scope=FULL_SCOPE, routes=_GRAPH_ROUTES
        )
        stored = _RecordingEmbedder()
        found = await discover(
            store,
            stored,
            _QUESTION,
            scope=FULL_SCOPE,
            routes=_GRAPH_ROUTES,
            vector_store=vector_store,
        )

        assert expected.entities and expected.claims and expected.relations
        assert set(live.texts) > {_QUESTION}
        assert set(stored.texts) == {_QUESTION}
        assert found == expected

    async def test_every_relation_of_separate_adds_has_its_texts_stored(
        self,
    ) -> None:
        """Every relation of two separate adds has its texts stored."""
        vector_store = _ReadFailingStore(collection_prefix=uuid4().hex[:8])
        try:
            async with isolated_test_store() as (store, _):
                await open_mill(
                    store,
                    vector_store=vector_store,
                    embedder=_ExactRecordingEmbedder(),
                    documents={NOTES: DOCUMENTS[NOTES]},
                )
                await open_mill(
                    store,
                    vector_store=vector_store,
                    embedder=_ExactRecordingEmbedder(),
                    documents={LEDGER: DOCUMENTS[LEDGER]},
                )
                stored = _RecordingEmbedder()
                await discover(
                    store,
                    stored,
                    _QUESTION,
                    scope=FULL_SCOPE,
                    routes=_GRAPH_ROUTES,
                    vector_store=vector_store,
                )
        finally:
            await vector_store.close()

        assert set(stored.texts) == {_QUESTION}

    async def test_unreadable_store_fails_the_relation_lists_by_meaning(
        self, stored_mill: tuple[GraphStore, _ReadFailingStore]
    ) -> None:
        """The relation lists by meaning fail; the lists by words answer."""
        store, vector_store = stored_mill
        vector_store.down = VectorKind.RELATION
        result = await discover(
            store,
            _RecordingEmbedder(),
            _QUESTION,
            scope=OPEN_SCOPE,
            routes=[DiscoveryRoute.RELATIONS],
            vector_store=vector_store,
        )

        assert result.relations
        lists = {(item.view, item.method): item for item in result.relations.lists}
        for view in ("endpoints", "typed endpoints", "ontology meaning", "quote"):
            assert lists[view, "semantic"].status is DiscoveryStatus.FAILED
        assert lists["endpoints", "lexical"].hits

    @pytest.mark.parametrize("embedder_fails", [False, True])
    async def test_purge_leaves_no_text_of_the_document_in_the_store(
        self, monkeypatch: pytest.MonkeyPatch, embedder_fails: bool
    ) -> None:
        """A purged name leaves the store, also when the embedder fails in the purge."""
        async with isolated_test_store() as (store, _):
            vector_store = _ReadFailingStore(collection_prefix=uuid4().hex[:8])
            try:
                graph = await open_mill(
                    store,
                    vector_store=vector_store,
                    embedder=_ExactRecordingEmbedder(),
                    documents=DOCUMENTS | SHORT_NAME,
                )
                configure_server_model(monkeypatch, join_marked("Brook"))
                await graph.consolidate(apply=True)
                assert any(match.active for match in await graph.list_matches())
                await graph.close()

                purger = (
                    _RelationTextsFail()
                    if embedder_fails
                    else _ExactRecordingEmbedder()
                )
                graph = await open_mill(
                    store, vector_store=vector_store, embedder=purger, documents={}
                )
                await graph.purge_document(NOTES)
                texts = await _stored_texts(vector_store)
            finally:
                await vector_store.close()

        assert not any("Ada Brook" in text for text in texts)
        assert any("A. Brook" in text for text in texts)

    @pytest.mark.parametrize(
        ("down", "failed", "answering"),
        [
            (VectorKind.ENTITY, "name and description", "claim text"),
            (VectorKind.CLAIM, "claim text", "name and description"),
        ],
    )
    async def test_unreadable_store_fails_the_lists_by_meaning(
        self,
        stored_mill: tuple[GraphStore, _ReadFailingStore],
        down: VectorKind,
        failed: str,
        answering: str,
    ) -> None:
        """Only the list by meaning that could not read fails; the others answer."""
        store, vector_store = stored_mill
        vector_store.down = down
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
        assert lists[failed, "semantic"].status is DiscoveryStatus.FAILED
        assert lists[answering, "semantic"].hits
        assert lists["name and description", "lexical"].hits
        assert lists["claim text", "lexical"].hits


class _ExactRecordingEmbedder(_RecordingEmbedder):
    """A recording embedder whose values are float32 numbers.

    Real models return float32 values, which the graph stores exactly. The
    values are rounded here so a stored vector scores like a live one.
    """

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Record the texts and return their vectors rounded to float32."""
        vectors = await super().embed(texts)
        return [array("f", vector).tolist() for vector in vectors]


class _RelationTextsFail(_ExactRecordingEmbedder):
    """An embedder that fails for the relation texts and embeds the rest."""

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Fail when a text is the meaning of a relation, as the schema gives it."""
        if any(text.startswith("Source: ") for text in texts):
            raise ConnectionError("the embedding service is unreachable")
        return await super().embed(texts)


class TestRelationTextsInTheGraph:
    """Searches over a graph in the default setup embed only the question."""

    async def test_search_embeds_only_the_question_once_texts_are_stored(
        self,
    ) -> None:
        """Stored relation texts give the hits and scores of a live search."""
        async with isolated_test_store() as (store, _):
            failed = await open_mill(store, embedder=_RelationTextsFail())
            live = _ExactRecordingEmbedder()
            expected = await discover(
                store, live, _QUESTION, scope=_ALL_DOCUMENTS, routes=_GRAPH_ROUTES
            )
            await failed.close()
            graph = await open_mill(
                store, embedder=_ExactRecordingEmbedder(), documents={}
            )
            # Consolidation with nothing to match changes no record and refreshes the
            # texts of every relation.
            await graph.consolidate(apply=True)
            stored = _ExactRecordingEmbedder()
            found = await discover(
                store, stored, _QUESTION, scope=_ALL_DOCUMENTS, routes=_GRAPH_ROUTES
            )

        assert set(live.texts) > {_QUESTION}
        assert found == expected
        assert stored.texts == [_QUESTION]

    async def test_failed_relation_texts_are_stored_by_the_next_add(self) -> None:
        """Relation texts that a failed add did not store are stored by the next add.

        The search is right after the failed add, and it embeds only the question
        after the next one.
        """
        async with isolated_test_store() as (store, _):
            failed = await open_mill(store, embedder=_RelationTextsFail())
            before = await discover(
                store,
                _ExactRecordingEmbedder(),
                _QUESTION,
                scope=_ALL_DOCUMENTS,
                routes=_GRAPH_ROUTES,
            )
            await failed.close()
            await open_mill(store, embedder=_ExactRecordingEmbedder(), documents=LATER)
            stored = _ExactRecordingEmbedder()
            after = await discover(
                store, stored, _QUESTION, scope=_ALL_DOCUMENTS, routes=_GRAPH_ROUTES
            )

        assert before.relations and before.relations.lists
        assert after.relations
        assert stored.texts == [_QUESTION]

    async def test_matches_and_documents_keep_only_the_question_embedded(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Keep the stored texts current through matches and document changes.

        After each match, undo, document add and document delete, the search embeds
        only the question.
        """
        async with isolated_test_store() as (store, _):
            writer = _ExactRecordingEmbedder()
            graph = await open_mill(store, embedder=writer)
            configure_server_model(monkeypatch, join_first_two)
            await graph.consolidate(apply=True)
            matched, texts = await _search(store)
            assert texts == [_QUESTION]
            assert any(match.active for match in await graph.list_matches())

            matches = await graph.list_matches()
            matched_ids = list(
                dict.fromkeys(
                    entity_id
                    for match in matches
                    for entity_id in (match.entity_a_id, match.entity_b_id)
                )
            )
            for match in matches:
                await graph.deactivate_match(match.match_id)
                await graph.lift_keep_apart(match.entity_a_id, match.entity_b_id)
            undone, texts = await _search(store)
            assert texts == [_QUESTION]
            assert not any(match.active for match in await graph.list_matches())

            writer.texts.clear()
            await graph.reevaluate(matched_ids)
            # The new match changes names, and the quotes keep their vectors.
            assert any(text.startswith("Source: ") for text in writer.texts)
            assert not {NEIGHBOURS, IRA_TRUSTS} & set(writer.texts)
            rematched, texts = await _search(store)
            assert texts == [_QUESTION]
            assert any(match.active for match in await graph.list_matches())

            await graph.close()
            extra = {
                _EXTRA: Facts(
                    text="Ada Brook trusts Ren Hale.",
                    entities={"Ada Brook": "Person", "Ren Hale": "Person"},
                    relations=(
                        (
                            "TRUSTS",
                            "Ada Brook",
                            "Ren Hale",
                            "Ada Brook trusts Ren Hale.",
                        ),
                    ),
                )
            }
            graph = await open_mill(
                store, embedder=_ExactRecordingEmbedder(), documents=extra
            )
            added, texts = await _search(store)
            assert texts == [_QUESTION]
            assert added.relations

            await graph.delete_document(_EXTRA)
            deleted, texts = await _search(store)
            assert texts == [_QUESTION]
            assert deleted.relations
