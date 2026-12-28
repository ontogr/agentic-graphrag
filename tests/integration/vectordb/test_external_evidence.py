"""Integration coverage for evidence search over external vector hits."""

from collections.abc import Sequence
from uuid import UUID, uuid4

import pytest

from agrag.common.data_models.evidence import (
    EvidenceCoverage,
    EvidenceSearchLeg,
    EvidenceSearchMode,
    EvidenceSearchStatus,
)
from agrag.common.data_models.vector_record import (
    Distance,
    VectorHit,
    VectorKind,
    VectorRecord,
)
from agrag.evidence import search_evidence
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._fake_vector_store import FakeVectorStore
from tests.integration.retrieval.evidence._corpus import BagOfWordsEmbedder
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


class _FakeTiedStore(FakeVectorStore):
    """Give every hit one score, return each twice, and choose its own order."""

    flipped = False

    async def hybrid_search(
        self,
        kind: VectorKind,
        vector: Sequence[float],
        text: str,
        *,
        limit: int,
        alpha: float,
        labels: Sequence[str] | None = None,
    ) -> list[VectorHit]:
        hits = await super().hybrid_search(
            kind, vector, text, limit=limit, alpha=alpha, labels=labels
        )
        tied = [hit.model_copy(update={"score": 0.5}) for hit in hits]
        if self.flipped:
            tied.reverse()
        return [*tied, *tied][:limit]


async def _populate_chunks(env: EvidenceEnv, vector_store: FakeVectorStore) -> None:
    """Copy this fixture's chunks into the external test collection."""
    await vector_store.ensure_collection(
        VectorKind.CHUNK,
        dimensions=FAKE_EMBEDDING_DIMENSIONS,
        distance=Distance.COSINE,
    )
    rows = await env.store.execute_read(
        "MATCH (document:Document)-[:HAS_PART]->(chunk:Chunk) "
        "WHERE document.document_key STARTS WITH $prefix "
        "AND chunk.embedding IS NOT NULL "
        "RETURN chunk.id AS id, chunk.embedding AS vector, chunk.text AS text",
        {"prefix": env.key("")},
    )
    await vector_store.upsert(
        VectorKind.CHUNK,
        [
            VectorRecord(
                id=UUID(str(row["id"])),
                vector=list(row["vector"]),
                labels=["Chunk"],
                text=row["text"],
            )
            for row in rows
        ],
    )


class TestExternalEvidence:
    """External semantic and hybrid hits retain graph visibility rules."""

    async def test_hybrid_reports_fused_store_as_semantic_leg(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """The graph join keeps scoped current passages and identifies the fused leg."""
        vector_store = FakeVectorStore(collection_prefix=uuid4().hex[:8])
        embedder = BagOfWordsEmbedder()
        try:
            await _populate_chunks(evidence_env, vector_store)
            result = await search_evidence(
                evidence_env.store,
                embedder,
                "keep upload activity database",
                mode=EvidenceSearchMode.HYBRID,
                limit=5,
                scope=frozenset({evidence_env.keep}),
                vector_store=vector_store,
            )

            assert result.status is EvidenceSearchStatus.OK
            assert result.hits
            assert all(hit.document_key == evidence_env.keep for hit in result.hits)
            assert all(hit.legs == [EvidenceSearchLeg.SEMANTIC] for hit in result.hits)
        finally:
            await vector_store.close()

    async def test_tied_and_repeated_store_hits_give_each_passage_one_stable_place(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Tied store hits keep the store's order, and repeats are dropped."""
        vector_store = _FakeTiedStore(collection_prefix=uuid4().hex[:8])
        scope = frozenset({evidence_env.keep, evidence_env.harbor})

        async def search(
            limit: int, cursor: str | None = None
        ) -> tuple[list[str], str | None]:
            result = await search_evidence(
                evidence_env.store,
                BagOfWordsEmbedder(),
                "keep upload activity database",
                limit=limit,
                cursor=cursor,
                scope=scope,
                vector_store=vector_store,
            )
            return [hit.evidence_id for hit in result.hits], result.next_cursor

        try:
            await _populate_chunks(evidence_env, vector_store)
            whole, _ = await search(50)
            paged, cursor = await search(3)
            assert paged == whole[:3]
            while cursor is not None:
                page, cursor = await search(2, cursor)
                assert page
                paged += page
                assert len(paged) <= len(whole)
            vector_store.flipped = True
            flipped, _ = await search(50)
        finally:
            await vector_store.close()

        assert len(whole) > 3
        assert len(whole) == len(set(whole))
        assert paged == whole
        assert flipped == whole[::-1]

    @pytest.mark.parametrize(
        ("limit", "expected_hits", "has_more", "truncated"),
        [(2, 2, True, False), (4, 4, False, False), (50, 4, False, True)],
    )
    async def test_a_filled_store_read_reports_a_candidate_ceiling(
        self,
        evidence_env: EvidenceEnv,
        limit: int,
        expected_hits: int,
        has_more: bool,
        truncated: bool,
    ) -> None:
        """A store that returns all it may be asked for can hold more matches."""
        vector_store = FakeVectorStore(collection_prefix=uuid4().hex[:8])
        vector_store.max_results = 4
        try:
            await _populate_chunks(evidence_env, vector_store)
            result = await search_evidence(
                evidence_env.store,
                BagOfWordsEmbedder(),
                "keep upload activity database",
                limit=limit,
                scope=frozenset({evidence_env.key("")}),
                vector_store=vector_store,
            )
        finally:
            await vector_store.close()

        assert result.status is EvidenceSearchStatus.OK
        assert len(result.hits) == expected_hits
        assert result.has_more is has_more
        assert (result.next_cursor is not None) is has_more
        assert result.truncated is truncated
        assert result.coverage is EvidenceCoverage.CEILING
