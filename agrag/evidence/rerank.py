"""Cross-encoder reranker for fused evidence hits."""

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import Future
from threading import Lock
from typing import Any

from agrag.retrieval.settings import RetrievalSettings


Reranker = Callable[[str, Sequence[str]], Awaitable[Sequence[float]]]

# Cross-encoder models read roughly this much of each passage; longer text
# adds latency without changing the score.
MAX_PASSAGE_CHARS = 2000

_MODEL_CACHE: dict[str, Any] = {}
_MODEL_LOADS: dict[str, Future[Any]] = {}
_MODEL_LOADS_GUARD = Lock()


def _build_cross_encoder(model: str) -> Any:
    """Construct a new CrossEncoder instance for the given model name."""
    from fastembed.common.model_description import ModelSource  # noqa: PLC0415
    from fastembed.rerank.cross_encoder import TextCrossEncoder  # noqa: PLC0415

    if model == "awinml/ettin-reranker-17m-v1-ONNX":
        with _MODEL_LOADS_GUARD:
            supported = {m["model"] for m in TextCrossEncoder.list_supported_models()}
            if model not in supported:
                TextCrossEncoder.add_custom_model(
                    model=model,
                    sources=ModelSource(hf=model),
                    model_file="onnx/model.onnx",
                )
    return TextCrossEncoder(model_name=model)


def _finish_cross_encoder_load(model: str, load: Future[Any]) -> None:
    """Build a model and publish its result to callers on any event loop."""
    try:
        instance = _build_cross_encoder(model)
    except BaseException as error:
        with _MODEL_LOADS_GUARD:
            if _MODEL_LOADS.get(model) is load:
                del _MODEL_LOADS[model]
        load.set_exception(error)
        return

    with _MODEL_LOADS_GUARD:
        _MODEL_CACHE[model] = instance
        _MODEL_LOADS.pop(model, None)
    load.set_result(instance)


async def _load_cross_encoder(model: str) -> Any:
    """Return a cached CrossEncoder instance, loading it once per model name.

    Construction runs in the default executor because it can download model
    weights. Callers share one thread-safe future per model, so waiters do not
    occupy executor threads. Instances are cached per name across event loops.

    Args:
        model: The FastEmbed cross-encoder model name.

    Returns:
        The cached CrossEncoder instance for the model name.
    """
    with _MODEL_LOADS_GUARD:
        if model in _MODEL_CACHE:
            return _MODEL_CACHE[model]
        load = _MODEL_LOADS.get(model)
        if load is None:
            load = Future()
            _MODEL_LOADS[model] = load
            try:
                asyncio.get_running_loop().run_in_executor(
                    None, _finish_cross_encoder_load, model, load
                )
            except BaseException as error:
                del _MODEL_LOADS[model]
                load.set_exception(error)
                raise
    return await asyncio.shield(asyncio.wrap_future(load))


class CrossEncoderReranker:
    """A reranker backed by a FastEmbed cross-encoder.

    The model loads lazily on the first
    call, so constructing the reranker never downloads weights. Every
    blocking call into the model runs in a worker thread so the event loop
    stays free while a batch scores.

    A running worker thread cannot be cancelled, so a caller timeout
    (``asyncio.timeout`` around the ``await``) stops only the waiting, not
    the prediction. Each call therefore runs its prediction inside a
    semaphore and awaits it through ``asyncio.shield``: a timed-out caller
    gives up its wait while the prediction finishes, and the next call waits
    on the semaphore instead of stacking a second prediction.
    """

    def __init__(self, model: str) -> None:
        """Build the reranker.

        Args:
            model: The FastEmbed cross-encoder model name.
        """
        self._model_name = model
        self._predict_semaphore = asyncio.Semaphore(1)

    async def warm_up(self) -> None:
        """Load the model, so the first rerank call is not slow."""
        await _load_cross_encoder(self._model_name)

    async def __call__(self, query: str, texts: Sequence[str]) -> list[float]:
        """Score each passage against the query.

        Args:
            query: The natural-language query text.
            texts: The passage texts to score.

        Returns:
            One score per text, in the input order, higher is better.
        """
        passages = [text[:MAX_PASSAGE_CHARS] for text in texts]

        async def predict() -> list[float]:
            cross_encoder = await _load_cross_encoder(self._model_name)
            async with self._predict_semaphore:
                scores = await asyncio.to_thread(
                    lambda: list(cross_encoder.rerank(query, passages))
                )
            return [float(score) for score in scores]

        task = asyncio.create_task(predict())
        # A caller whose timeout fires stops waiting through the shield, so
        # nobody may await this task's outcome; read the exception once so
        # asyncio does not log it as never retrieved.
        task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
        return await asyncio.shield(task)


def reranker_from_settings(settings: RetrievalSettings) -> CrossEncoderReranker | None:
    """Build the reranker the retrieval settings configure, or ``None``.

    Never loads the model; loading happens on the first rerank call or an
    explicit ``warm_up``.

    Args:
        settings: The retrieval settings to read.

    Returns:
        A ``CrossEncoderReranker`` when enabled, otherwise ``None``.
    """
    if not settings.rerank_enabled:
        return None
    return CrossEncoderReranker(settings.cross_encoder_model)
