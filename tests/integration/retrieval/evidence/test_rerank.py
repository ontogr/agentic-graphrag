"""Integration tests for the rerank stage inside hybrid evidence search.

Rerank is not a tool: it reorders the fused hits of one hybrid search when a
reranker is injected. The rerankers here are deterministic fakes, so no model
downloads and the fused baseline is comparable across runs.
"""

import asyncio
import re
from collections.abc import Sequence

from agrag.common.data_models.evidence import (
    EvidenceSearchLeg,
    EvidenceSearchMode,
    EvidenceSearchResult,
    EvidenceSearchStatus,
    LegFailure,
)
from agrag.evidence import search_evidence
from agrag.retrieval.settings import RetrievalSettings
from tests.integration.retrieval.evidence._corpus import (
    GOLD_SENTENCE,
    BagOfWordsEmbedder,
    make_document,
    make_table_document,
)
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_QUERY = "do you keep and upload my activity to your database"


def _full_scope(env: EvidenceEnv) -> frozenset[str]:
    """Return the scope of all three authored documents."""
    return frozenset({env.keep, env.viber, env.harbor})


class _WordOverlapReranker:
    """Reranker that scores a passage by its word overlap with a phrase."""

    def __init__(self, phrase: str) -> None:
        self._words = frozenset(re.findall(r"[a-z]+", phrase.lower()))

    async def __call__(self, query: str, texts: Sequence[str]) -> list[float]:
        """Return one overlap count per text, higher for closer passages."""
        return [
            float(len(self._words & set(re.findall(r"[a-z]+", text.lower()))))
            for text in texts
        ]


class _ExplodingReranker:
    """Reranker whose backend crashes on every call."""

    async def __call__(self, query: str, texts: Sequence[str]) -> list[float]:
        """Raise with an error that carries backend details."""
        raise RuntimeError("cross-encoder endpoint crashed at 10.0.0.7")


class _SlowReranker:
    """Reranker that takes longer than any test timeout."""

    async def __call__(self, query: str, texts: Sequence[str]) -> list[float]:
        """Sleep, then return uniform scores that are never used."""
        await asyncio.sleep(2)
        return [1.0 for _ in texts]


def _evidence_ids(result_hits: list) -> list[str]:
    """Return the evidence ids of hits, best first."""
    return [hit.evidence_id for hit in result_hits]


class TestRerankInHybrid:
    """A reranker reorders fused hybrid hits and reports itself."""

    async def test_reranker_puts_the_gold_passage_first(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """The passage matching the reranker phrase ranks first and reranked is set."""
        result = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=5,
            scope=_full_scope(evidence_env),
            reranker=_WordOverlapReranker(GOLD_SENTENCE),
        )

        assert result.status is EvidenceSearchStatus.OK
        assert result.reranked is True
        assert result.hits[0].document_key == evidence_env.keep
        location = result.hits[0].location
        assert location.char_start is not None and location.char_end is not None
        assert result.hits[0].legs == [
            EvidenceSearchLeg.LEXICAL,
            EvidenceSearchLeg.SEMANTIC,
        ]

    async def test_reranked_scores_come_from_the_reranker(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Each hit's score is the reranker score of its own text."""
        reranker = _WordOverlapReranker(GOLD_SENTENCE)
        result = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=5,
            scope=_full_scope(evidence_env),
            reranker=reranker,
        )

        assert result.reranked is True
        scores = [hit.score for hit in result.hits]
        assert scores == sorted(scores, reverse=True)
        assert result.hits[0].score > 0

    async def test_reranker_scores_passages_with_their_heading_path(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Heading words raise the reranker score of a passage above the table."""
        table_key = evidence_env.key("pricing")
        notes_key = evidence_env.key("notes")
        await evidence_env.graph.add(
            documents=[
                make_table_document(
                    table_key, "Bravo Pricing", [["item", "price"], ["lamp", "12"]]
                ),
                make_document(notes_key, "Pricing notes. Lamp stock."),
            ]
        )

        result = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            "lamp",
            mode=EvidenceSearchMode.HYBRID,
            limit=5,
            scope=frozenset({table_key, notes_key}),
            reranker=_WordOverlapReranker("Bravo Pricing"),
        )

        assert result.status is EvidenceSearchStatus.OK
        assert result.reranked is True
        assert result.hits[0].document_key == table_key
        assert result.hits[0].score == 2

    async def test_lexical_mode_ignores_the_reranker(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Lexical search returns the same order with and without a reranker."""
        without = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=_full_scope(evidence_env),
        )
        with_reranker = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=_full_scope(evidence_env),
            reranker=_WordOverlapReranker(GOLD_SENTENCE),
        )

        assert with_reranker.reranked is False
        assert _evidence_ids(with_reranker.hits) == _evidence_ids(without.hits)

    async def test_semantic_mode_ignores_the_reranker(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Semantic search returns the same order with and without a reranker."""
        without = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.SEMANTIC,
            limit=5,
            scope=_full_scope(evidence_env),
        )
        with_reranker = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.SEMANTIC,
            limit=5,
            scope=_full_scope(evidence_env),
            reranker=_WordOverlapReranker(GOLD_SENTENCE),
        )

        assert with_reranker.reranked is False
        assert _evidence_ids(with_reranker.hits) == _evidence_ids(without.hits)


class TestRerankFailure:
    """A failed or slow reranker keeps the fused result and reports one failure."""

    async def test_crashing_reranker_keeps_the_fused_order(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """The fused order stands, the status stays ok, and the stage is recorded."""
        baseline = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=5,
            scope=_full_scope(evidence_env),
        )
        failed = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=5,
            scope=_full_scope(evidence_env),
            reranker=_ExplodingReranker(),
            settings=RetrievalSettings(rerank_candidates=5),
        )

        assert failed.status is EvidenceSearchStatus.OK
        assert failed.reranked is False
        assert failed.failures == [
            LegFailure(leg=EvidenceSearchLeg.RERANK, message="rerank failed")
        ]
        assert _evidence_ids(failed.hits) == _evidence_ids(baseline.hits)
        assert "10.0.0.7" not in failed.model_dump_json()

        # A failure that leaves the ranking as it was does not refuse the cursor.
        first = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=2,
            scope=_full_scope(evidence_env),
        )
        later = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=2,
            cursor=first.next_cursor,
            scope=_full_scope(evidence_env),
            reranker=_ExplodingReranker(),
        )

        assert first.next_cursor is not None
        assert _evidence_ids(later.hits) == _evidence_ids(baseline.hits)[2:4]
        assert later.failures == failed.failures

    async def test_slow_reranker_times_out_and_keeps_the_fused_order(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A rerank past its timeout is dropped, not waited for."""
        baseline = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=5,
            scope=_full_scope(evidence_env),
        )
        settings = RetrievalSettings(rerank_candidates=5, rerank_timeout_seconds=0.05)
        slow = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=5,
            scope=_full_scope(evidence_env),
            reranker=_SlowReranker(),
            settings=settings,
        )

        assert slow.status is EvidenceSearchStatus.OK
        assert slow.reranked is False
        assert slow.failures == [
            LegFailure(leg=EvidenceSearchLeg.RERANK, message="rerank failed")
        ]
        assert _evidence_ids(slow.hits) == _evidence_ids(baseline.hits)

    async def test_one_candidate_is_scored_at_every_limit(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """One candidate is rescored whatever the page size, but one hit is not."""

        async def search(limit: int, scope: frozenset[str]) -> EvidenceSearchResult:
            return await search_evidence(
                evidence_env.store,
                BagOfWordsEmbedder(),
                _QUERY,
                mode=EvidenceSearchMode.HYBRID,
                limit=limit,
                scope=scope,
                reranker=_WordOverlapReranker(GOLD_SENTENCE),
                settings=RetrievalSettings(rerank_candidates=1),
            )

        lone_key = evidence_env.key("lone")
        await evidence_env.graph.add(
            documents=[make_document(lone_key, "My activity database.")]
        )

        one = await search(1, _full_scope(evidence_env))
        five = await search(5, _full_scope(evidence_env))
        lone = await search(5, frozenset({lone_key}))

        assert one.reranked is True
        assert five.reranked is True
        assert one.hits == five.hits[:1]
        # A reranker score counts shared words. A fused score is far below one.
        assert one.hits[0].score >= 1
        assert len(lone.hits) == 1
        assert lone.reranked is False
        assert lone.failures == []
