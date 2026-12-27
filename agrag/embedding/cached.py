"""Embedder wrapper that caches query vectors in memory."""

import asyncio
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Sequence

from agrag.common.data_models.vector_record import Distance
from agrag.embedding.base import Embedder


class _AbandonedError(Exception):
    """The call that was embedding a text was cancelled before it finished."""


class CachedEmbedder(Embedder):
    """An ``Embedder`` that caches query vectors and deduplicates in-flight calls.

    Wraps another embedder with an in-memory LRU keyed by text, so repeated
    queries (for example the same query hitting two search tools in one
    turn) embed once. Texts that are cached or already being embedded by an
    earlier call are not sent to the inner embedder; the remaining texts go
    in one batch call. A failed inner call resolves its in-flight futures
    with the error and is retried on the next call. Cached vectors are
    stored and returned as copies, so callers cannot mutate them.
    """

    # The search of the retrieval profile compares four texts of each relation in
    # scope. Texts that fall out of the cache are read again from the vector store
    # when the search has one, and embedded otherwise.
    def __init__(self, inner: Embedder, *, maxsize: int = 20000) -> None:
        """Build the cached embedder.

        Args:
            inner: The embedder that performs the actual embedding.
            maxsize: The most vectors the LRU cache holds. The least
                recently used entry is evicted beyond this.
        """
        self._inner = inner
        self._maxsize = maxsize
        self._cache: OrderedDict[str, list[float]] = OrderedDict()
        # The future of each text being embedded, with the loader of the call that
        # embeds it.
        self._in_flight: dict[str, tuple[asyncio.Future[list[float]], object]] = {}
        self._dimensions: int | None = None

    @property
    def model(self) -> str:
        """The wrapped embedder's model name."""
        return self._inner.model

    @property
    def distance(self) -> Distance:
        """The wrapped embedder's distance metric."""
        return self._inner.distance

    async def dimensions(self) -> int:
        """Return the wrapped embedder's dimension, cached after the first call.

        Returns:
            The dimension of the vectors the wrapped embedder produces.
        """
        if self._dimensions is None:
            self._dimensions = await self._inner.dimensions()
        return self._dimensions

    async def embed(  # noqa: PLR0912, PLR0915
        self,
        texts: Sequence[str],
        load: Callable[[list[str]], Awaitable[dict[str, list[float]]]] | None = None,
    ) -> list[list[float]]:
        """Embed a batch of texts, using the cache and in-flight sharing.

        Args:
            texts: The texts to embed, in order. Duplicates are embedded
                once.
            load: Optional source of vectors that the caller already holds. It
                receives the texts that are neither cached nor in flight and
                returns a dictionary from text to vector for those it has. Only
                the other texts go to the wrapped embedder. A failure of
                ``load`` fails the call like a failure of the embedder. A call
                that waits for a text of a call with another ``load`` does not
                take that failure, and tries the text with its own. Cancelling one
                call does not cancel the calls that share a text with it.

        Returns:
            One vector per input text, in the same order. Vector values are
            fresh copies; mutating a returned vector never changes the
            cache.
        """
        unique_texts = list(dict.fromkeys(texts))
        known: dict[str, list[float]] = {}
        futures: dict[str, asyncio.Future[list[float]]] = {}
        started: list[str] = []
        borrowed: set[str] = set()
        for text in unique_texts:
            cached = self._cache_get(text)
            if cached is not None:
                known[text] = cached
                continue
            entry = self._in_flight.get(text)
            if entry is None:
                future = asyncio.get_running_loop().create_future()
                self._in_flight[text] = (future, load)
                started.append(text)
            else:
                future, owner = entry
                if owner is not load:
                    borrowed.add(text)
            futures[text] = future

        if started:
            try:
                vectors: dict[str, list[float]] = {}
                if load is not None:
                    vectors.update(await load(started))
                missing = [text for text in started if text not in vectors]
                if missing:
                    vectors.update(
                        zip(missing, await self._inner.embed(missing), strict=True)
                    )
                for text in started:
                    vector = vectors[text]
                    self._cache_put(text, list(vector))
                    self._in_flight.pop(text, None)
                    if not futures[text].done():
                        futures[text].set_result(list(vector))
            except BaseException as exc:
                # A cancellation belongs to this call, not to those that wait.
                error = exc if isinstance(exc, Exception) else _AbandonedError()
                for text in started:
                    self._in_flight.pop(text, None)
                    future = futures[text]
                    if not future.done():
                        future.set_exception(error)
                        # The initiating caller raises directly instead of
                        # awaiting its future; read the exception once so
                        # asyncio does not log it as never retrieved.
                        future.exception()
                raise

        retried: list[str] = []
        for text, future in futures.items():
            try:
                known[text] = await asyncio.shield(future)
            except _AbandonedError:
                retried.append(text)
            except Exception:
                if text not in borrowed:
                    raise
                retried.append(text)
        if retried:
            known.update(
                zip(retried, await self.embed(retried, load=load), strict=True)
            )
        return [list(known[text]) for text in texts]

    def _cache_get(self, text: str) -> list[float] | None:
        """Return the cached vector for ``text``, refreshing its recency."""
        vector = self._cache.get(text)
        if vector is not None:
            self._cache.move_to_end(text)
        return vector

    def _cache_put(self, text: str, vector: list[float]) -> None:
        """Store ``vector`` in the LRU cache, evicting the oldest entry."""
        self._cache[text] = vector
        if len(self._cache) > self._maxsize:
            self._cache.popitem(last=False)
