"""Integration checks for the default reranker."""

import pytest

from agrag.evidence.rerank import reranker_from_settings
from agrag.retrieval.settings import RetrievalSettings


async def test_ettin_ranks_relevant_passage_first() -> None:
    """The enabled reranker scores a relevant passage above an unrelated one."""
    settings = RetrievalSettings(rerank_enabled=True, _env_file=None)
    reranker = reranker_from_settings(settings)
    assert reranker is not None
    scores = await reranker(
        "What is the capital of France?",
        ["Paris is the capital of France.", "Bananas are yellow fruit."],
    )
    assert len(scores) == 2
    assert scores[0] > scores[1]


def test_reranking_is_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hybrid search does not load a reranker by default."""
    monkeypatch.delenv("RETRIEVAL_RERANK_ENABLED", raising=False)
    settings = RetrievalSettings(_env_file=None)
    assert settings.rerank_enabled is False
    assert reranker_from_settings(settings) is None


async def test_unknown_reranker_model_reports_error() -> None:
    """An unsupported model fails instead of disabling reranking."""
    settings = RetrievalSettings(
        rerank_enabled=True, cross_encoder_model="missing/model", _env_file=None
    )
    reranker = reranker_from_settings(settings)
    assert reranker is not None
    with pytest.raises(ValueError, match="missing/model"):
        await reranker.warm_up()
