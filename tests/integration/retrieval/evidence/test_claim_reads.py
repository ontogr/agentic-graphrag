"""Integration tests for reading claims with their participants and source text."""

from collections.abc import AsyncGenerator

import pytest

from agrag.evidence import fetch_evidence
from agrag.evidence._shared import resolve_document_scope
from agrag.evidence.claims import (
    read_claim_sentences,
    read_linked_claims,
    read_visible_claims,
)
from agrag.graphdb.base import GraphStore
from tests.integration._backend import isolated_test_store
from tests.integration.retrieval.evidence._scripted import (
    CRACKED,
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
    """A claim is read with who it is about, who says it and where it stands."""

    async def test_a_claim_cites_its_words_and_names_a_speaker_apart(
        self, store: GraphStore
    ) -> None:
        """The source gives the exact sentence, and the speaker is not a subject."""
        scope = await resolve_document_scope(store, OPEN_SCOPE)
        [(claim, _)] = await read_visible_claims(store, scope)
        roles = {item.name: item.roles for item in claim.participants}
        [source] = claim.sources
        fetched = await fetch_evidence(store, [source.evidence_id], scope=OPEN_SCOPE)

        assert roles == {"Ada Brook": ["holder"], "mill wheel": ["about"]}
        assert claim.holder_id not in claim.entity_ids
        assert source.exact
        assert [item.text for item in fetched.outcomes] == [CRACKED]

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
