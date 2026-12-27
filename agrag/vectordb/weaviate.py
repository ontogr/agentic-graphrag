"""Weaviate collections with self-provided vectors and native BM25 fusion."""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any, ClassVar, Literal
from urllib.parse import urlparse
from uuid import UUID
from weakref import WeakKeyDictionary

from opentelemetry.trace import SpanKind, Tracer
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from agrag.common._asyncio_locks import _get_loop_lock, _LoopLockRegistry
from agrag.common.data_models.vector_record import (
    CollectionInfo,
    Distance,
    VectorHit,
    VectorKind,
    VectorRecord,
)
from agrag.common.validation import (
    require_encrypted_remote_connection,
    require_positive_batch_size,
)
from agrag.observability import get_tracer
from agrag.vectordb.base import VectorStore
from agrag.vectordb.errors import (
    CollectionMismatchError,
    VectorStoreError,
    VectorStoreMissingExtraError,
)
from agrag.vectordb.settings import CollectionPrefix


if TYPE_CHECKING:
    from weaviate import WeaviateAsyncClient


_METRICS = {Distance.COSINE: "cosine", Distance.EUCLID: "l2-squared"}
_COLLECTION_LOCKS: _LoopLockRegistry = WeakKeyDictionary()
_DESCRIPTION_PREFIX = "agrag-vector-v1:"
_LOGGER = logging.getLogger(__name__)


class WeaviateSettings(BaseSettings):
    """Weaviate connection and collection isolation settings.

    Attributes:
        mode: Explicit cloud or custom deployment selection.
        url: HTTP endpoint, including scheme and optional port.
        api_key: Optional API key, hidden in representations and errors.
        grpc_port: Custom deployment gRPC port. Cloud uses TLS on port 443.
        require_tls: Require encryption for non-loopback custom deployments.
        collection_prefix: Required graph-specific prefix. Its first letter
            must be lowercase to prevent first-letter normalization collisions.

    Environment variables use the ``WEAVIATE_`` prefix. Both HTTP and gRPC
    must be reachable. Remote credentials require TLS on both transports.
    """

    model_config = SettingsConfigDict(
        env_prefix="WEAVIATE_",
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    mode: Literal["cloud", "custom"] = "custom"
    url: str = "http://localhost:8080"
    api_key: SecretStr | None = None
    grpc_port: int = Field(default=50051, ge=1, le=65535)
    require_tls: bool = False
    collection_prefix: CollectionPrefix

    @model_validator(mode="after")
    def _validate_connection(self) -> "WeaviateSettings":
        """Reject unsafe transports, embedded credentials and aliased prefixes."""
        parsed = urlparse(self.url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "url must be an HTTP(S) endpoint without credentials or path"
            )
        if self.mode == "cloud" and parsed.scheme != "https":
            raise ValueError("cloud mode requires HTTPS")
        if not self.collection_prefix[0].islower():
            raise ValueError("collection_prefix must start with a lowercase letter")
        require_encrypted_remote_connection(
            url=self.url,
            has_credential=self.api_key is not None,
            encrypted_schemes={"https"},
            require_encryption=self.require_tls,
        )
        return self


class WeaviateVectorStore(VectorStore):
    """An exclusive external index backed by Weaviate.

    Collections persist dimensions in their description, including when empty.
    Changing that description outside this adapter invalidates the collection.
    Dense scores use the graph-native scale. Hybrid scores are rank-only.
    Server-side asynchronous indexing must be disabled for read-after-write
    consistency. Each collection belongs to exactly one graph. Use and close
    each store instance on the event loop that initializes it.
    """

    name: ClassVar[str] = "weaviate"
    max_results: int = 10000

    def __init__(
        self,
        *,
        settings: WeaviateSettings | None = None,
        tracer: Tracer | None = None,
    ) -> None:
        """Bind settings and an optional tracer without loading the client.

        Args:
            settings: Connection settings and the graph's collection prefix.
            tracer: Emits database client spans when supplied. None disables
                tracing even when a global provider is configured.
        """
        self._settings = settings if settings is not None else WeaviateSettings()
        self.collection_prefix = self._settings.collection_prefix
        self._tracer = get_tracer(tracer)
        self._client: WeaviateAsyncClient | None = None
        self._connect_lock = asyncio.Lock()

    async def initialize(self) -> None:
        """Connect and verify readiness, raising VectorStoreError on failure."""
        await self._connected_client()

    async def close(self) -> None:
        """Close connections after all requests have finished.

        The caller owns request lifetimes and must await active operations
        before closing the store. Repeated calls are harmless.
        """
        if not self._check_event_loop():
            return
        async with self._connect_lock:
            if self._client is not None:
                client, self._client = self._client, None
                async with self._operation("close"):
                    await client.close()

    def collection_name(self, kind: VectorKind) -> str:
        """Capitalize only the first letter of the prefixed collection name."""
        name = super().collection_name(kind)
        return name[0].upper() + name[1:]

    async def ensure_collection(
        self,
        kind: VectorKind,
        *,
        dimensions: int,
        distance: Distance,
    ) -> None:
        """Create a collection or reject incompatible dimensions and metric.

        An existing collection without adapter-owned dimension metadata is
        rejected rather than silently adopted. DOT raises ValueError.
        """
        if distance not in _METRICS:
            raise ValueError("Weaviate does not support DOT distance")
        if dimensions <= 0:
            raise ValueError("dimensions must be positive")
        client = await self._connected_client()
        from weaviate.classes.config import (  # noqa: PLC0415
            Configure,
            DataType,
            Property,
            Tokenization,
            VectorDistances,
        )
        from weaviate.exceptions import UnexpectedStatusCodeError  # noqa: PLC0415

        name = self.collection_name(kind)
        lock = _get_loop_lock(_COLLECTION_LOCKS, (self._settings.url, name))
        async with lock, self._operation("ensure_collection", kind):
            if not await client.collections.exists(name):
                description = _DESCRIPTION_PREFIX + json.dumps(
                    {
                        "dimensions": dimensions,
                        "prefix": self.collection_prefix,
                    }
                )
                try:
                    await client.collections.create(
                        name=name,
                        description=description,
                        vector_config=Configure.Vectors.self_provided(
                            name="vector",
                            vector_index_config=Configure.VectorIndex.hnsw(
                                distance_metric=VectorDistances(_METRICS[distance]),
                            ),
                        ),
                        properties=[
                            Property(
                                name="labels",
                                data_type=DataType.TEXT_ARRAY,
                                tokenization=Tokenization.FIELD,
                                index_searchable=False,
                            ),
                            Property(name="text", data_type=DataType.TEXT),
                        ],
                    )
                except UnexpectedStatusCodeError as error:
                    duplicate_message = "class already exists"
                    if (
                        error.status_code != 422
                        or duplicate_message not in str(error.error).lower()
                        or not await client.collections.exists(name)
                    ):
                        raise
            info = await self.collection_info(kind, exact_count=False)
            if info is None or (info.dimensions, info.distance) != (
                dimensions,
                distance,
            ):
                raise CollectionMismatchError(
                    f"{name} does not match dimensions={dimensions}, "
                    f"distance={distance}"
                )

    async def collection_info(
        self, kind: VectorKind, *, exact_count: bool = True
    ) -> CollectionInfo | None:
        """Return persisted dimensions, actual metric and count, or None if absent.

        Args:
            kind: The collection to describe.
            exact_count: Also fetch a sample vector to verify its dimensions. When
                false, only schema metadata and the object count are read.
        """
        client = await self._connected_client()
        name = self.collection_name(kind)
        async with self._operation("collection_info", kind):
            metadata = await self._collection_metadata(kind)
            if metadata is None:
                return None
            dimensions, distance = metadata
            collection = client.collections.use(name)
            if exact_count:
                sample = await collection.query.fetch_objects(
                    limit=1, include_vector=True
                )
                if sample.objects:
                    vector = sample.objects[0].vector.get("vector")
                    if vector is None or len(vector) != dimensions:
                        raise CollectionMismatchError(
                            f"{name} vector dimension mismatch"
                        )
            count = await collection.aggregate.over_all(total_count=True)
            if count.total_count is None:
                raise VectorStoreError("Weaviate omitted collection count metadata")
            return CollectionInfo(
                dimensions=dimensions,
                distance=distance,
                count=count.total_count,
            )

    async def delete_collection(self, kind: VectorKind) -> None:
        """Delete a collection, ignoring one that does not exist."""
        client = await self._connected_client()
        async with self._operation("delete_collection", kind):
            name = self.collection_name(kind)
            if await client.collections.exists(name):
                await client.collections.delete(name)

    async def upsert(
        self,
        kind: VectorKind,
        records: Sequence[VectorRecord],
        *,
        batch_size: int = 256,
    ) -> None:
        """Insert or replace UUIDs in batches, checking every batch response.

        Missing collections and wrong vector dimensions raise VectorStoreError.
        Batch import replaces an object with an existing UUID in Weaviate.
        """
        require_positive_batch_size(batch_size)
        client = await self._connected_client()
        from weaviate.classes.data import DataObject  # noqa: PLC0415

        async with self._operation("upsert", kind):
            metadata = await self._collection_metadata(kind)
            if metadata is None:
                raise VectorStoreError("Cannot upsert into a missing collection")
            if any(len(record.vector) != metadata[0] for record in records):
                raise VectorStoreError("Vector dimensions do not match the collection")
            collection = client.collections.use(self.collection_name(kind))
            for start in range(0, len(records), batch_size):
                result = await collection.data.insert_many(
                    [
                        DataObject(
                            uuid=record.id,
                            vector={"vector": record.vector},
                            properties={"labels": record.labels, "text": record.text},
                        )
                        for record in records[start : start + batch_size]
                    ]
                )
                if result.has_errors:
                    raise VectorStoreError(
                        f"Weaviate rejected {len(result.errors)} vector records"
                    )

    async def search(
        self,
        kind: VectorKind,
        vector: Sequence[float],
        *,
        limit: int,
        labels: Sequence[str] | None = None,
    ) -> list[VectorHit]:
        """Return dense matches on the graph-native score scale, best first."""
        self._validate_limit(limit)
        client = await self._connected_client()
        from weaviate.classes.query import MetadataQuery  # noqa: PLC0415

        async with self._operation("search", kind):
            metadata = await self._collection_metadata(kind)
            if metadata is None or (labels is not None and not labels):
                return []
            _, metric = metadata
            response = await client.collections.use(
                self.collection_name(kind)
            ).query.near_vector(
                near_vector=list(vector),
                target_vector="vector",
                limit=limit,
                filters=self._label_filter(labels),
                return_properties=["labels"],
                return_metadata=MetadataQuery(distance=True),
            )
            hits = []
            for obj in response.objects:
                distance = obj.metadata.distance
                if distance is None:
                    raise VectorStoreError("Weaviate omitted dense distance metadata")
                score = (
                    1 - distance / 2
                    if metric == Distance.COSINE
                    else 1 / (1 + distance)
                )
                hits.append(
                    VectorHit(
                        id=obj.uuid,
                        score=score,
                        payload={"labels": obj.properties["labels"]},
                    )
                )
            return sorted(hits, key=lambda hit: hit.score, reverse=True)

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
        """Fuse dense and BM25 ranks, with exact dense and lexical endpoints."""
        self._validate_limit(limit)
        if not 0 <= alpha <= 1:
            raise ValueError("alpha must be between zero and one")
        if alpha == 1:
            return await self.search(kind, vector, limit=limit, labels=labels)
        client = await self._connected_client()
        from weaviate.classes.query import (  # noqa: PLC0415
            HybridFusion,
            MetadataQuery,
        )

        async with self._operation("hybrid_search", kind):
            name = self.collection_name(kind)
            if not await client.collections.exists(name) or (
                labels is not None and not labels
            ):
                return []
            query = client.collections.use(name).query
            if alpha == 0:
                response = await query.bm25(
                    query=text,
                    query_properties=["text"],
                    limit=limit,
                    filters=self._label_filter(labels),
                    return_properties=["labels"],
                    return_metadata=MetadataQuery(score=True),
                )
            else:
                response = await query.hybrid(
                    query=text,
                    vector=list(vector),
                    alpha=alpha,
                    target_vector="vector",
                    query_properties=["text"],
                    limit=limit,
                    fusion_type=HybridFusion.RELATIVE_SCORE,
                    filters=self._label_filter(labels),
                    return_properties=["labels"],
                    return_metadata=MetadataQuery(score=True),
                )
            hits = []
            for obj in response.objects:
                if obj.metadata.score is None:
                    raise VectorStoreError("Weaviate omitted hybrid score metadata")
                hits.append(
                    VectorHit(
                        id=obj.uuid,
                        score=obj.metadata.score,
                        payload={"labels": obj.properties["labels"]},
                    )
                )
            return sorted(hits, key=lambda hit: hit.score, reverse=True)

    async def fetch(
        self, kind: VectorKind, ids: Sequence[UUID]
    ) -> dict[UUID, VectorRecord]:
        """Fetch stored objects in batches of 256 IDs, omitting missing ones."""
        if not ids:
            return {}
        client = await self._connected_client()
        records: dict[UUID, VectorRecord] = {}
        async with self._operation("fetch", kind):
            name = self.collection_name(kind)
            if not await client.collections.exists(name):
                return {}
            collection = client.collections.use(name)
            for start in range(0, len(ids), 256):
                batch = ids[start : start + 256]
                response = await collection.query.fetch_objects_by_ids(
                    batch,
                    limit=len(batch),
                    include_vector=["vector"],
                    return_properties=["text", "labels"],
                )
                for obj in response.objects:
                    record_id = UUID(str(obj.uuid))
                    records[record_id] = VectorRecord.model_validate(
                        {
                            "id": record_id,
                            "vector": obj.vector["vector"],
                            "labels": obj.properties["labels"],
                            "text": obj.properties["text"],
                        }
                    )
        return records

    async def delete(self, kind: VectorKind, ids: Sequence[UUID]) -> None:
        """Delete in batches of at most 500 IDs, ignoring missing records."""
        client = await self._connected_client()
        from weaviate.classes.query import Filter  # noqa: PLC0415

        async with self._operation("delete", kind):
            name = self.collection_name(kind)
            if not await client.collections.exists(name):
                return
            collection = client.collections.use(name)
            for start in range(0, len(ids), 500):
                result = await collection.data.delete_many(
                    where=Filter.by_id().contains_any(
                        [str(id_) for id_ in ids[start : start + 500]],
                    ),
                )
                if result.failed:
                    raise VectorStoreError(
                        f"Weaviate failed to delete {result.failed} IDs"
                    )

    async def list_ids(
        self,
        kind: VectorKind,
        *,
        after: UUID | None = None,
        limit: int = 1000,
    ) -> list[UUID]:
        """Return ascending IDs strictly after the cursor.

        Weaviate cursors walk objects in ascending UUID order, so the server
        cursor starts at ``after`` and each call reads about ``limit`` objects.
        """
        if limit < 0:
            raise ValueError("limit must be nonnegative")
        if limit == 0:
            return []
        client = await self._connected_client()
        async with self._operation("list_ids", kind):
            name = self.collection_name(kind)
            if not await client.collections.exists(name):
                return []
            collection = client.collections.use(name)
            cursor = str(after) if after is not None else None
            collected: list[UUID] = []
            while len(collected) < limit:
                response = await collection.query.fetch_objects(
                    limit=min(1000, limit - len(collected)),
                    after=cursor,
                    return_properties=[],
                )
                if not response.objects:
                    break
                collected.extend(UUID(str(obj.uuid)) for obj in response.objects)
                cursor = str(response.objects[-1].uuid)
            return collected

    async def _collection_metadata(
        self, kind: VectorKind
    ) -> tuple[int, Distance] | None:
        """Read and validate schema metadata without fetching objects or counts."""
        client = await self._connected_client()
        name = self.collection_name(kind)
        if not await client.collections.exists(name):
            return None
        config = await client.collections.use(name).config.get()
        description = config.description or ""
        if not description.startswith(_DESCRIPTION_PREFIX):
            raise CollectionMismatchError(f"{name} lacks dimension metadata")
        try:
            metadata = json.loads(description[len(_DESCRIPTION_PREFIX) :])
            dimensions = metadata["dimensions"]
            if (
                type(dimensions) is not int
                or dimensions <= 0
                or metadata["prefix"] != self.collection_prefix
            ):
                raise ValueError("invalid collection metadata")
            if config.vector_config is None:
                raise ValueError("missing named vector configuration")
            index_config = config.vector_config["vector"].vector_index_config
            if not hasattr(index_config, "distance_metric"):
                raise ValueError("missing vector distance metric")
            metric = index_config.distance_metric
            distance = next(key for key, value in _METRICS.items() if value == metric)
        except (ValueError, TypeError, KeyError, StopIteration) as exc:
            raise CollectionMismatchError(f"{name} has incompatible metadata") from exc
        return dimensions, distance

    async def _connected_client(self) -> "WeaviateAsyncClient":
        """Import the optional SDK lazily and serialize connection creation."""
        self._check_event_loop(bind=True)
        async with self._connect_lock:
            if self._client is not None:
                return self._client
            try:
                import weaviate  # noqa: PLC0415
                from weaviate.classes.init import Auth  # noqa: PLC0415
            except ImportError as exc:
                raise VectorStoreMissingExtraError("weaviate") from exc
            settings = self._settings
            auth = (
                Auth.api_key(settings.api_key.get_secret_value())
                if settings.api_key is not None
                else None
            )
            parsed = urlparse(settings.url)
            host = parsed.hostname
            if host is None:
                raise VectorStoreError("Weaviate endpoint requires a hostname")
            if settings.mode == "cloud":
                if auth is None:
                    raise VectorStoreError("Weaviate cloud requires an API key")
                client = weaviate.use_async_with_weaviate_cloud(
                    cluster_url=settings.url,
                    auth_credentials=auth,
                )
            else:
                secure = parsed.scheme == "https"
                client = weaviate.use_async_with_custom(
                    http_host=host,
                    http_port=parsed.port or (443 if secure else 80),
                    http_secure=secure,
                    grpc_host=host,
                    grpc_port=settings.grpc_port,
                    grpc_secure=secure,
                    auth_credentials=auth,
                )
            try:
                async with self._operation("initialize"):
                    await client.connect()
                    if not await client.is_ready():
                        raise VectorStoreError("Weaviate is not ready")
            except BaseException:
                try:
                    await client.close()
                except Exception:
                    _LOGGER.warning("Weaviate cleanup after failed connection failed")
                raise
            self._client = client
            return client

    def _validate_limit(self, limit: int) -> None:
        """Reject invalid search windows before issuing any request."""
        if not 1 <= limit <= self.max_results:
            raise ValueError(f"limit must be between 1 and {self.max_results}")

    @staticmethod
    def _label_filter(labels: Sequence[str] | None) -> Any:
        """Build an exact any-of array filter without interpolating strings."""
        from weaviate.classes.query import Filter  # noqa: PLC0415

        return (
            Filter.by_property("labels").contains_any(list(labels)) if labels else None
        )

    @asynccontextmanager
    async def _operation(
        self, operation: str, kind: VectorKind | None = None
    ) -> AsyncGenerator[None]:
        """Translate SDK failures without exposing server responses or credentials."""
        from weaviate.exceptions import WeaviateBaseError  # noqa: PLC0415

        attributes = {"db.system.name": "weaviate", "agrag.vector.operation": operation}
        if kind is not None:
            attributes["db.collection.name"] = self.collection_name(kind)
            attributes["agrag.vector.kind"] = kind.value
        with self._tracer.start_as_current_span(
            f"agrag.vectordb.{operation}",
            kind=SpanKind.CLIENT,
            attributes=attributes,
        ):
            try:
                yield
            except WeaviateBaseError:
                raise VectorStoreError(f"Weaviate {operation} failed") from None
