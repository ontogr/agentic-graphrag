"""Keep tool requests from using the embedder before the owner is ready."""

from collections.abc import Sequence

from agrag.common.data_models.owner_readiness import OwnerReadiness, OwnerReadinessState
from agrag.common.data_models.vector_record import Distance
from agrag.embedding.base import Embedder, EmbeddingUnavailableError


class OwnerEmbedder(Embedder):
    """Expose the owner's embedder only after its placement is validated."""

    def __init__(self, embedder: Embedder, readiness: OwnerReadiness) -> None:
        """Bind the embedder to the readiness of the owner serving it."""
        self._embedder = embedder
        self._readiness = readiness

    @property
    def model(self) -> str:
        """Return the configured model name without loading it."""
        return self._embedder.model

    @property
    def distance(self) -> Distance:
        """Return the configured distance without loading the model."""
        return self._embedder.distance

    async def dimensions(self) -> int:
        """Return the model dimensions when the owner is ready."""
        self._require_ready()
        return await self._embedder.dimensions()

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Embed texts when the owner is ready."""
        self._require_ready()
        return await self._embedder.embed(texts)

    def _require_ready(self) -> None:
        """Raise the current readiness error before touching the model."""
        match self._readiness.state:
            case OwnerReadinessState.READY:
                return
            case OwnerReadinessState.PLACEMENT_MISMATCH:
                raise EmbeddingUnavailableError(self._readiness.cause)
            case OwnerReadinessState.FAILED:
                raise EmbeddingUnavailableError(
                    f"embedding model preparation failed: {self._readiness.cause}"
                )
            case _:
                raise EmbeddingUnavailableError(
                    "the embedding model is still preparing; retry when it is ready"
                )
