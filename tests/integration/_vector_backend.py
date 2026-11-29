"""Select the vector-store implementation used by integration tests."""

import os

from agrag.vectordb.base import VectorStore
from agrag.vectordb.milvus import MilvusSettings, MilvusVectorStore
from agrag.vectordb.qdrant import QdrantSettings, QdrantVectorStore
from agrag.vectordb.weaviate import WeaviateSettings, WeaviateVectorStore
from tests.integration._fake_vector_store import FakeVectorStore
from tests.integration._isolation import current_isolation


def selected_vector_stores() -> tuple[str, ...]:
    """Return requested vector store names, defaulting to the in-memory fake."""
    raw_names = os.environ.get("AGRAG_TEST_VECTOR_STORES", "fake")
    names = tuple(name.strip().lower() for name in raw_names.split(",") if name.strip())
    if not names:
        return ("fake",)
    if len(names) != len(set(names)):
        raise ValueError("AGRAG_TEST_VECTOR_STORES contains duplicate names")
    unknown = set(names) - {"fake", "qdrant", "milvus", "weaviate"}
    if unknown:
        raise ValueError(f"Unsupported vector store selection: {sorted(unknown)}")
    return names


def build_vector_store(name: str, *, collection_prefix: str = "test") -> VectorStore:
    """Build the selected vector store without importing optional clients.

    Args:
        name: Backend name from ``selected_vector_stores``.
        collection_prefix: Requested prefix for fake stores and calls outside
            per-case isolation. Isolated external stores use the case's prefix.
            Read the returned store's prefix when configuring another client.

    Returns:
        A vector store that is not initialized yet.

    Raises:
        ValueError: ``name`` is not a supported backend.
    """
    isolation = current_isolation()
    if name == "fake":
        return FakeVectorStore(collection_prefix=collection_prefix)
    effective_prefix = (
        isolation.vector_prefix if isolation is not None else collection_prefix
    )
    if name == "qdrant":
        store = QdrantVectorStore(
            settings=QdrantSettings(collection_prefix=effective_prefix)
        )
    elif name == "milvus":
        store = MilvusVectorStore(
            settings=MilvusSettings(collection_prefix=effective_prefix)
        )
    elif name == "weaviate":
        store = WeaviateVectorStore(
            settings=WeaviateSettings(collection_prefix=effective_prefix)
        )
    else:
        raise ValueError(f"Unsupported vector store: {name!r}")
    if isolation is not None:
        isolation.register_vector_store(name, effective_prefix)
    return store
