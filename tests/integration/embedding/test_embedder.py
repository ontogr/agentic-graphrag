"""Integration tests for the dense embedders.

These tests download a real model from the network on first use. The FastEmbed
tests need only the base install. The sentence-transformers tests, and the parity
check between the two embedders, need the ``embed-local`` extra (installed by
``make sync``) and skip when sentence-transformers is not installed.
"""

import asyncio
import importlib.util
import math

import numpy as np
import pytest
from fastembed import TextEmbedding

from agrag.embedding import build_embedder
from agrag.embedding.fastembed_dense import FastEmbedEmbedder
from agrag.embedding.sentence_transformers import SentenceTransformerEmbedder
from agrag.embedding.settings import EmbeddingSettings
from agrag.vectordb.placement import PROBE_TEXT


embed_local_missing = importlib.util.find_spec("sentence_transformers") is None


@pytest.mark.skipif(embed_local_missing, reason="embed-local extra not installed")
class TestSentenceTransformerEmbedderIntegration:
    """A real embedder produces dimension-matched, normalized vectors."""

    def test_embed_returns_dimension_matched_vectors(self) -> None:
        """Every vector has the length the embedder reports as its dimension."""
        embedder = SentenceTransformerEmbedder()
        texts = ["first passage", "second passage", "third passage"]
        vectors = asyncio.run(embedder.embed(texts))
        dimensions = asyncio.run(embedder.dimensions())
        assert len(vectors) == len(texts)
        assert dimensions > 0
        for vector in vectors:
            assert len(vector) == dimensions

    def test_embed_is_deterministic(self) -> None:
        """The same text always yields the same vector."""
        embedder = SentenceTransformerEmbedder()
        first = asyncio.run(embedder.embed(["a stable sentence"]))[0]
        second = asyncio.run(embedder.embed(["a stable sentence"]))[0]
        assert first == second

    def test_embed_one_returns_single_vector(self) -> None:
        """embed_one returns one vector of the embedder's dimension."""
        embedder = SentenceTransformerEmbedder()
        vector = asyncio.run(embedder.embed_one("a single passage"))
        assert len(vector) == asyncio.run(embedder.dimensions())

    def test_normalize_setting_changes_magnitude(self) -> None:
        """normalize=True yields near-unit vectors and differs from False."""
        normalized = SentenceTransformerEmbedder()
        raw = SentenceTransformerEmbedder(settings=EmbeddingSettings(normalize=False))
        normalized_vector = asyncio.run(normalized.embed(["a passage"]))[0]
        raw_vector = asyncio.run(raw.embed(["a passage"]))[0]
        normalized_norm = math.sqrt(
            sum(component * component for component in normalized_vector)
        )
        raw_norm = math.sqrt(sum(component * component for component in raw_vector))
        # sentence-transformers' normalize_embeddings yields vectors whose norm
        # is very close to 1.0; cosine search is scale-invariant, so the exact
        # scale is not load-bearing.
        assert abs(normalized_norm - 1.0) < 0.05
        assert raw_norm > 5 * normalized_norm


class TestFastEmbedEmbedderIntegration:
    """The default embedder produces normalized vectors from the granite model."""

    def test_build_embedder_from_name_gives_a_working_embedder(self) -> None:
        """build_embedder builds a FastEmbed embedder from a model name."""
        embedder = build_embedder("ibm-granite/granite-embedding-small-english-r2")
        vector = asyncio.run(embedder.embed_one("configured by name"))
        assert isinstance(embedder, FastEmbedEmbedder)
        assert len(vector) == asyncio.run(embedder.dimensions()) == 384
        assert abs(float(np.linalg.norm(vector)) - 1.0) < 1e-4

    @pytest.mark.skipif(embed_local_missing, reason="embed-local extra not installed")
    def test_vectors_match_sentence_transformers(self) -> None:
        """FastEmbed and sentence-transformers give the same vectors for one model.

        The long text has more than 600 tokens, which a 512-token limit would cut.
        """
        texts = [
            "Metformin is a first-line treatment for type 2 diabetes.",
            "What drug treats diabetes?",
            "Knowledge graphs link entities through typed relations. " * 80,
        ]
        fast = np.array(asyncio.run(FastEmbedEmbedder().embed(texts)))
        reference = np.array(asyncio.run(SentenceTransformerEmbedder().embed(texts)))
        cosine = (fast * reference).sum(axis=1)
        assert cosine.min() > 0.999

    def test_default_probe_matches_fp32_granite(self) -> None:
        """The fp16 default preserves the identity of an fp32-built graph."""
        fp32 = TextEmbedding(
            model_name="ibm-granite/granite-embedding-small-english-r2"
        )
        fp32_vector = np.asarray(list(fp32.embed([PROBE_TEXT]))[0])
        embedder = FastEmbedEmbedder()
        fp16_vector = np.asarray(asyncio.run(embedder.embed_one(PROBE_TEXT)))
        cosine = np.dot(fp32_vector, fp16_vector) / (
            np.linalg.norm(fp32_vector) * np.linalg.norm(fp16_vector)
        )
        assert embedder.model == "ibm-granite/granite-embedding-small-english-r2"
        assert cosine >= 0.995
