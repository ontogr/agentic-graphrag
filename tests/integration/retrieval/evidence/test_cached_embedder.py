"""Integration tests for the cached embedder wrapper.

The inner embedder is the deterministic bag-of-words fake, wrapped so that its
calls are counted.
"""

import asyncio
from collections.abc import Sequence

import pytest

from agrag.common.data_models.vector_record import Distance
from agrag.embedding.base import Embedder
from agrag.embedding.cached import CachedEmbedder


class _CountingEmbedder(Embedder):
    """Bag-of-words embedder that counts its embed and dimension calls."""

    model = "counting-bag-of-words"

    def __init__(self) -> None:
        self.embed_calls: list[list[str]] = []
        self.dimension_calls = 0

    async def dimensions(self) -> int:
        self.dimension_calls += 1
        return 4

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.embed_calls.append(list(texts))
        vectors = []
        for text in texts:
            vector = [0.01] * 4
            for word in text.lower().split():
                if word in {"keep", "upload", "activity"}:
                    vector[1] += 1.0
            vectors.append(vector)
        return vectors


class TestCachedEmbedder:
    """The cache embeds each text once and returns stable vectors."""

    async def test_repeated_texts_embed_once_in_input_order(self) -> None:
        """A batch of new and cached texts embeds only the new ones, in order."""
        inner = _CountingEmbedder()
        embedder = CachedEmbedder(inner)

        first = await embedder.embed(["keep activity", "lighthouse lantern"])
        second = await embedder.embed(
            ["lighthouse lantern", "keep activity", "harbor fog"]
        )

        sent = [text for batch in inner.embed_calls for text in batch]
        assert sent == ["keep activity", "lighthouse lantern", "harbor fog"]
        assert second == [first[1], first[0], [0.01] * 4]

    async def test_concurrent_identical_embeds_share_one_call(self) -> None:
        """Two tools embedding the same query at the same time embed it once."""

        class _YieldingEmbedder(_CountingEmbedder):
            async def embed(self, texts: Sequence[str]) -> list[list[float]]:
                await asyncio.sleep(0)
                return await super().embed(texts)

        inner = _YieldingEmbedder()
        embedder = CachedEmbedder(inner)

        vectors = await asyncio.gather(
            embedder.embed(["keep activity"]),
            embedder.embed(["keep activity"]),
        )

        assert vectors[0] == vectors[1] == [[0.01, 2.01, 0.01, 0.01]]
        assert len(inner.embed_calls) == 1

    @pytest.mark.parametrize("cancelled", [0, 1], ids=["embedding", "waiting"])
    async def test_a_cancelled_call_leaves_the_others_their_vector(
        self, cancelled: int
    ) -> None:
        """Calls that share a text are not cancelled with one of them."""
        release = asyncio.Event()

        class _HeldEmbedder(_CountingEmbedder):
            async def embed(self, texts: Sequence[str]) -> list[list[float]]:
                await release.wait()
                return await super().embed(texts)

        embedder = CachedEmbedder(_HeldEmbedder())
        calls = [
            asyncio.create_task(embedder.embed(["keep activity"])) for _ in range(3)
        ]
        await asyncio.sleep(0)
        calls[cancelled].cancel()
        await asyncio.sleep(0)
        release.set()
        results = await asyncio.gather(*calls, return_exceptions=True)

        assert isinstance(results.pop(cancelled), asyncio.CancelledError)
        assert results == [[[0.01, 2.01, 0.01, 0.01]]] * 2

    async def test_failed_embed_is_retried_by_the_next_call(self) -> None:
        """A failed call removes its futures so the next call tries again."""

        class _FlakyEmbedder(_CountingEmbedder):
            def __init__(self) -> None:
                super().__init__()
                self.calls = 0

            async def embed(self, texts: Sequence[str]) -> list[list[float]]:
                self.calls += 1
                if self.calls == 1:
                    raise RuntimeError("embedding endpoint refused at 10.0.0.4")
                return await super().embed(texts)

        inner = _FlakyEmbedder()
        embedder = CachedEmbedder(inner)

        with pytest.raises(RuntimeError):
            await embedder.embed(["keep activity"])
        vectors = await embedder.embed(["keep activity"])

        assert inner.calls == 2
        assert vectors[0][1] == 2.01

    async def test_cache_stores_copies_not_live_vectors(self) -> None:
        """Mutating a returned vector does not corrupt the cached value."""
        inner = _CountingEmbedder()
        embedder = CachedEmbedder(inner)

        first = await embedder.embed(["keep activity"])
        first[0][1] = 99.0
        second = await embedder.embed(["keep activity"])

        assert second[0][1] == 2.01

    async def test_lru_evicts_the_oldest_entry(self) -> None:
        """A full cache forgets its oldest text and embeds it again."""
        inner = _CountingEmbedder()
        embedder = CachedEmbedder(inner, maxsize=2)

        await embedder.embed(["a", "b"])
        await embedder.embed(["c"])
        vectors = await embedder.embed(["c", "a"])

        assert vectors == [[0.01] * 4, [0.01] * 4]
        assert inner.embed_calls == [["a", "b"], ["c"], ["a"]]

    async def test_batch_larger_than_maxsize_returns_every_vector(self) -> None:
        """A cached text stays in the result when the same batch evicts it."""
        inner = _CountingEmbedder()
        embedder = CachedEmbedder(inner, maxsize=2)
        await embedder.embed(["keep activity"])

        vectors = await embedder.embed(["keep activity", "a", "b", "c"])

        assert vectors == [
            [0.01, 2.01, 0.01, 0.01],
            [0.01] * 4,
            [0.01] * 4,
            [0.01] * 4,
        ]

    async def test_dimensions_is_cached(self) -> None:
        """Only the first dimensions call reaches the inner embedder."""
        inner = _CountingEmbedder()
        embedder = CachedEmbedder(inner)

        first = await embedder.dimensions()
        second = await embedder.dimensions()

        assert first == second == 4
        assert inner.dimension_calls == 1

    async def test_distance_delegates_to_the_wrapped_embedder(self) -> None:
        """The distance of the wrapper is the distance of the inner embedder."""

        class _EuclidEmbedder(_CountingEmbedder):
            @property
            def distance(self) -> Distance:
                return Distance.EUCLID

        embedder = CachedEmbedder(_EuclidEmbedder())

        assert embedder.distance == Distance.EUCLID
