"""Integration tests for claim reads that keep to a document scope."""

from collections.abc import AsyncGenerator

import pytest

from agrag.evidence._shared import resolve_document_scope
from agrag.evidence.claims import (
    read_claim_sentences,
    read_linked_claims,
    read_visible_claims,
)
from agrag.graphdb.base import GraphStore
from tests.integration._backend import isolated_test_store
from tests.integration.retrieval.evidence._scripted import (
    FULL_SCOPE,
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
