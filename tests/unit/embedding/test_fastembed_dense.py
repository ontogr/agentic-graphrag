"""Contract tests for both dense embedders, FastEmbed and sentence-transformers.

A RecordingModel stands in at the third-party boundary (``fastembed.TextEmbedding``
and the ``sentence_transformers`` module), so no model is downloaded and no network is
used. Every contract case runs against both backends.
"""

import asyncio
import sys
import threading
from array import array
from collections.abc import Iterable
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from agrag.embedding.base import Embedder, EmbeddingCache
from agrag.embedding.fastembed_dense import FastEmbedEmbedder
from agrag.embedding.sentence_transformers import SentenceTransformerEmbedder
from agrag.embedding.settings import EmbeddingSettings


# The default granite model downloads a snapshot before FastEmbed is called.
MODEL_NAME = "test/model"


class RecordingModel:
    """A stand-in for a FastEmbed model and for a sentence-transformers model.

    The raw vector of a text is ``[3, 4]`` times the text length, so a vector shows
    which text it came from and whether it was normalized.
    """

    embedding_size = 2

    def __init__(self) -> None:
        """Start with nothing encoded."""
        self.encoded_texts: list[str] = []
        self.thread: threading.Thread | None = None

    def get_sentence_embedding_dimension(self) -> int:
        """Return the dimension the way sentence-transformers reports it."""
        return self.embedding_size

    def _raw(self, texts: list[str]) -> list[list[float]]:
        self.thread = threading.current_thread()
        self.encoded_texts.extend(texts)
        return [[3.0 * len(text), 4.0 * len(text)] for text in texts]

    def embed(
        self, documents: list[str], batch_size: int = 256
    ) -> Iterable[np.ndarray]:
        """Yield raw vectors, as FastEmbed does."""
        for vector in self._raw(documents):
            yield np.array(vector, dtype=np.float32)

    def encode(
        self,
        texts: list[str],
        *,
        batch_size: int = 32,
        normalize_embeddings: bool = True,
    ) -> list[array]:
        """Return vectors normalized on request, as sentence-transformers does."""
        vectors = self._raw(texts)
        if normalize_embeddings:
            vectors = [[0.6, 0.8] for _ in vectors]
        return [array("f", vector) for vector in vectors]


class _RecordingCache(EmbeddingCache):
    """A cache that stores vectors in a dict."""

    def __init__(self) -> None:
        """Create an empty cache."""
        self.store: dict[tuple[str, str, bool], list[float]] = {}

    async def get(
        self, *, text: str, model: str, normalize: bool
    ) -> list[float] | None:
        """Return the stored vector, or None on a miss."""
        return self.store.get((text, model, normalize))

    async def set(
        self, *, text: str, model: str, normalize: bool, vector: list[float]
    ) -> None:
        """Store the vector."""
        self.store[(text, model, normalize)] = vector


def _tracing_provider() -> tuple[TracerProvider, InMemorySpanExporter]:
    """Return a provider wired to an in-memory exporter."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    return provider, exporter


@pytest.fixture(params=["fastembed", "sentence-transformers"])
def backend(request: pytest.FixtureRequest):
    """Return an embedder class and the factory its library calls to load a model."""
    build = mock.Mock(side_effect=lambda *args, **kwargs: RecordingModel())
    if request.param == "fastembed":
        with mock.patch("fastembed.TextEmbedding", build):
            yield FastEmbedEmbedder, build
    else:
        library = SimpleNamespace(SentenceTransformer=build)
        with mock.patch.dict(sys.modules, {"sentence_transformers": library}):
            yield SentenceTransformerEmbedder, build


def _make(cls: type, *, normalize: bool = True, **kwargs: object) -> Embedder:
    settings = EmbeddingSettings(model_name=MODEL_NAME, normalize=normalize)
    return cls(settings=settings, **kwargs)


class TestModelLoad:
    """The model loads on first use, once, and a failed load can be retried."""

    async def test_concurrent_first_calls_load_the_model_once(self, backend) -> None:
        """Construction loads nothing; later calls share one load and one span."""
        cls, build = backend
        provider, exporter = _tracing_provider()
        entered = threading.Event()
        release = threading.Event()

        def slow_build(*args: object, **kwargs: object) -> RecordingModel:
            entered.set()
            release.wait(timeout=5)
            return RecordingModel()

        build.side_effect = slow_build
        embedder = _make(cls, tracer=provider.get_tracer("test"))
        assert build.call_count == 0

        first = asyncio.create_task(embedder.embed(["a"]))
        await asyncio.to_thread(entered.wait, 5)
        others = [
            asyncio.create_task(embedder.dimensions()),
            asyncio.create_task(embedder.embed(["b"])),
        ]
        await asyncio.sleep(0.05)
        release.set()
        _, dimensions, _ = await asyncio.gather(first, *others)
        await embedder.embed(["c"])

        assert dimensions == 2
        assert build.call_count == 1
        spans = exporter.get_finished_spans()
        loads = [s for s in spans if s.name == "agrag.embedding.model_load"]
        assert [(s.attributes or {}).get("agrag.model") for s in loads] == [MODEL_NAME]
        encodes = [s for s in spans if s.name == "agrag.embedding.encode"]
        assert [(s.attributes or {}).get("agrag.text_count") for s in encodes] == [
            1,
            1,
            1,
        ]

    async def test_failed_load_can_be_retried(self, backend) -> None:
        """A load failure does not leave the embedder stuck."""
        cls, build = backend
        build.side_effect = [RuntimeError("boom"), RecordingModel()]
        embedder = _make(cls, normalize=False)

        with pytest.raises(RuntimeError, match="boom"):
            await embedder.embed(["a"])

        assert await embedder.embed(["a"]) == [[3.0, 4.0]]


class TestEmbed:
    """Vectors come back in input order, off the event loop, and cached."""

    async def test_model_runs_off_the_loop_thread(self, backend) -> None:
        """The blocking model never runs on the event loop thread."""
        cls, _ = backend
        model = RecordingModel()

        await _make(cls, model=model).embed(["a", "b"])

        assert model.thread is not None
        assert model.thread is not threading.current_thread()

    async def test_partial_hits_preserve_input_order(self, backend) -> None:
        """A mixed request encodes only the misses and caches each under its text."""
        cls, _ = backend
        model = RecordingModel()
        embedder = _make(cls, normalize=False, model=model, cache=_RecordingCache())
        await embedder.embed(["a"])

        assert await embedder.embed(["bbb", "a", "cc"]) == [
            [9.0, 12.0],
            [3.0, 4.0],
            [6.0, 8.0],
        ]
        assert await embedder.embed(["cc", "bbb"]) == [[6.0, 8.0], [9.0, 12.0]]
        assert model.encoded_texts == ["a", "bbb", "cc"]

    async def test_opposite_normalize_settings_do_not_share_cache_entries(
        self, backend
    ) -> None:
        """Embedders that differ only in normalize stay apart in one cache."""
        cls, _ = backend
        cache = _RecordingCache()
        normalized = _make(cls, model=RecordingModel(), cache=cache)
        raw = _make(cls, normalize=False, model=RecordingModel(), cache=cache)

        for _ in range(2):
            vector = await normalized.embed_one("a")
            assert vector == pytest.approx([0.6, 0.8])
            assert all(type(x) is float for x in vector)
            assert await raw.embed_one("a") == [3.0, 4.0]

    async def test_full_cache_hit_exports_embed_span_without_encode(
        self, backend
    ) -> None:
        """A fully cached embed encodes nothing but still opens one span."""
        cls, _ = backend
        provider, exporter = _tracing_provider()
        model = RecordingModel()
        embedder = _make(
            cls,
            model=model,
            cache=_RecordingCache(),
            tracer=provider.get_tracer("test"),
        )
        first = await embedder.embed(["a", "b"])
        exporter.clear()

        assert await embedder.embed(["a", "b"]) == first

        assert len(first) == 2
        assert model.encoded_texts == ["a", "b"]
        (span,) = exporter.get_finished_spans()
        assert span.name == "agrag.embedding.embed"
        assert (span.attributes or {}).get("agrag.cache_hit_count") == 2


class TestFastEmbedNormalization:
    """FastEmbed returns raw vectors, so the embedder normalizes them itself."""

    async def test_zero_vector_is_not_divided_by_zero(self) -> None:
        """A zero vector stays zero instead of becoming NaN."""
        embedder = FastEmbedEmbedder(model=RecordingModel())

        assert await embedder.embed([""]) == [[0.0, 0.0]]
