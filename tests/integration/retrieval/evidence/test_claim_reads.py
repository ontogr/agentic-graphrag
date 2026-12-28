"""Integration tests for claim reads that keep to a document scope."""

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from uuid import uuid4

import pytest

from agrag.common.data_models.claim import ClaimRecord
from agrag.common.data_models.vector_record import VectorKind
from agrag.evidence._shared import ResolvedScope, resolve_document_scope
from agrag.evidence.claims import (
    read_claim_sentences,
    read_linked_claims,
    read_visible_claims,
)
from agrag.graphdb.base import GraphStore
from tests.integration._backend import isolated_test_store
from tests.integration._fake_vector_store import FakeVectorStore
from tests.integration.retrieval.evidence._corpus import make_document
from tests.integration.retrieval.evidence._scripted import (
    DOCUMENTS,
    FULL_SCOPE,
    LEDGER,
    NOTES,
    OPEN_SCOPE,
    open_mill,
)


@pytest.fixture
async def store() -> AsyncGenerator[GraphStore, None]:
    """Give a store that holds the mill documents."""
    async with isolated_test_store() as (real, _):
        await open_mill(real)
        yield real


class TestClaimReads:
    """A claim read gives nothing from a passage outside the scope."""

    async def test_a_claim_outside_the_scope_is_not_shown_or_counted(
        self, store: GraphStore
    ) -> None:
        """Asking about every entity, or for the claim by id, gives nothing hidden."""
        every = await resolve_document_scope(store, FULL_SCOPE)
        claims = [claim for claim, _ in await read_visible_claims(store, every)]
        [hidden] = [claim for claim in claims if claim.document_key != min(OPEN_SCOPE)]
        entity_ids = [i for claim in claims for i in claim.entity_ids]
        scope = await resolve_document_scope(store, OPEN_SCOPE)

        linked = await read_linked_claims(store, entity_ids, scope)

        assert len(claims) == 2
        assert [claim.text for claim in linked] == ["The mill wheel is cracked."]
        assert await read_claim_sentences(store, hidden.claim_id, scope) is None


async def test_replaced_then_restored_text_shows_only_the_current_claims() -> None:
    """Re-saving, then going A to B and back to A, keeps the claims of A as before."""
    vectors = FakeVectorStore(collection_prefix=uuid4().hex[:8])
    async with isolated_test_store() as (real, _):
        graph = await open_mill(real, vector_store=vectors)
        every = await resolve_document_scope(real, FULL_SCOPE)
        before = await _stored(real, vectors, every)

        await graph.update(NOTES, text=DOCUMENTS[NOTES].text)
        resaved = await _stored(real, vectors, every)
        edges, passages = await _open_part_edges(real)

        await graph.update(NOTES, text="Ren Hale trusts Ada Brook.")
        during = await _stored(real, vectors, every)
        await graph.update(NOTES, text=DOCUMENTS[NOTES].text)
        after = await _stored(real, vectors, every)
        after_edges, after_passages = await _open_part_edges(real)

        assert _contents(resaved.claims) == _contents(before.claims)
        assert resaved.nodes == before.nodes
        assert resaved.vector_ids == before.vector_ids
        assert edges == passages
        assert [claim.document_key for claim in during.claims] == [LEDGER]
        assert during.nodes == 1
        assert during.vector_ids == sorted(claim.claim_id for claim in during.claims)
        assert _contents(after.claims) == _contents(before.claims)
        assert after.nodes == len(after.claims) == 2
        assert after.vector_ids == sorted(claim.claim_id for claim in after.claims)
        assert after.relations == before.relations
        assert after_edges == after_passages

        await graph.delete_document(NOTES)
        removed = await _stored(real, vectors, every)
        assert [claim.document_key for claim in removed.claims] == [LEDGER]
        assert removed.vector_ids == sorted(claim.claim_id for claim in removed.claims)

        await graph.add(documents=[make_document(NOTES, DOCUMENTS[NOTES].text)])
        readded = await _stored(real, vectors, every)
        readded_edges, readded_passages = await _open_part_edges(real)

        assert _contents(readded.claims) == _contents(before.claims)
        assert readded.nodes == len(readded.claims) == 2
        assert readded.vector_ids == sorted(
            str(claim.claim_id) for claim in readded.claims
        )
        assert readded.relations == before.relations
        assert readded_edges == readded_passages


@dataclass(frozen=True)
class _Stored:
    """The claims, stored claim nodes, vectors and relations after one step."""

    claims: list[ClaimRecord]
    nodes: int
    vector_ids: list[str]
    relations: list[tuple[str, int]]


async def _stored(
    store: GraphStore, vectors: FakeVectorStore, scope: ResolvedScope
) -> _Stored:
    """Read the visible claims beside what the store keeps for claims and relations."""
    claims = [claim for claim, _ in await read_visible_claims(store, scope)]
    [counted] = await store.execute_read("MATCH (c:Claim) RETURN count(c) AS n", {})
    relations = await store.execute_read(
        "MATCH ()-[r]->() WHERE type(r) IN ['TRUSTS', 'NEIGHBOUR_OF'] "
        "RETURN type(r) AS relation, count(r) AS n ORDER BY relation",
        {},
    )
    vector_ids = sorted(str(i) for i in await vectors.list_ids(VectorKind.CLAIM))
    return _Stored(
        claims=claims,
        nodes=counted["n"],
        vector_ids=vector_ids,
        relations=[(row["relation"], row["n"]) for row in relations],
    )


async def _open_part_edges(store: GraphStore) -> tuple[int, int]:
    """Return the open document edges and the distinct passages they reach."""
    [counted] = await store.execute_read(
        "MATCH (:Document)-[r:HAS_PART]->(c) WHERE r.invalid_at IS NULL "
        "RETURN count(r) AS edges, count(DISTINCT c) AS passages",
        {},
    )
    return counted["edges"], counted["passages"]


def _contents(claims: list[ClaimRecord]) -> list[dict[str, object]]:
    """Return the content of each claim in document and text order."""
    contents = [_content(claim) for claim in claims]
    return sorted(
        contents, key=lambda content: (content["document_key"], content["text"])
    )


def _content(claim: ClaimRecord) -> dict[str, object]:
    """Return a claim without the ids that a re-extraction may regenerate.

    Participants are sorted by name, since their order follows the regenerated ids.
    The version id is left out too. The add path stores the text without sections
    and the update path adds them, so the same text gets different version ids.
    """
    dumped = claim.model_dump(
        exclude={"claim_id", "entity_ids", "holder_id", "version_id"}
    )
    dumped["participants"] = sorted(
        (participant.name, participant.label, participant.roles)
        for participant in claim.participants
    )
    return dumped
