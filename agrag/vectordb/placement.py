"""Validate that a graph continues to use its original vector placement."""

import math
from datetime import UTC, datetime

from agrag.common.data_models.vector_record import Distance, VectorKind
from agrag.cypher.vector_placement import (
    VECTOR_PLACEMENT_ID,
    claim_legacy_placement_query,
    graph_vectors_exist_query,
    read_placement_query,
    write_placement_query,
)
from agrag.graphdb.base import GraphStore
from agrag.vectordb.base import VectorStore
from agrag.vectordb.errors import VectorPlacementError


PROBE_TEXT = "agrag embedding identity probe"
PROBE_MIN_COSINE = 0.995


async def _holds_vectors(
    graph_store: GraphStore, vector_store: VectorStore | None
) -> bool:
    """Report whether the graph or its external collections hold vectors."""
    if await graph_store.execute_read(graph_vectors_exist_query(), {}):
        return True
    if vector_store is None:
        return False
    for kind in VectorKind:
        info = await vector_store.collection_info(kind, exact_count=False)
        if info is not None and info.count > 0:
            return True
    return False


def _probe_matches(stored: object, current: list[float]) -> bool:
    """Compare a stored probe vector with the current embedder's probe."""
    if not isinstance(stored, (list, tuple)) or len(stored) != len(current):
        return False
    dot = sum(a * b for a, b in zip(stored, current, strict=True))
    norm = math.sqrt(sum(a * a for a in stored)) * math.sqrt(
        sum(b * b for b in current)
    )
    return norm > 0 and dot / norm >= PROBE_MIN_COSINE


async def validate_placement(
    graph_store: GraphStore,
    *,
    vector_store: VectorStore | None,
    dimensions: int,
    distance: Distance,
    embedding_model: str,
    probe_vector: list[float],
    record_placement_if_missing: bool,
) -> None:
    """Compare the graph's placement with the embedder used to open it.

    The store, collection prefix, dimensions, distance, and embedding model
    name must all match a recorded placement, and the recorded probe vector
    must agree with the embedder's output for ``PROBE_TEXT``. A graph that
    holds vectors but has no placement is refused. A graph without vectors may
    claim the identity when ``record_placement_if_missing`` is true, including
    when its record predates the embedding identity fields. A read-only check defers the
    identity comparison until a writer can claim that older record. A writer
    whose claim loses to another checks the identity of the winning record.

    Args:
        graph_store: The graph that holds the placement record.
        vector_store: The external store in use, or None for graph-native
            indexes.
        dimensions: The dimensions of the embedding in use.
        distance: The distance metric of the embedding in use.
        embedding_model: Name of the embedding model in use.
        probe_vector: This embedder's embedding of ``PROBE_TEXT``.
        record_placement_if_missing: Whether to record placement when none exists.

    Raises:
        VectorPlacementError: A field or the probe differs from the stored
            placement, or the graph has content without a placement record.
    """
    expected = {
        "store": vector_store.name if vector_store is not None else "graph",
        "collection_prefix": (
            vector_store.collection_prefix if vector_store is not None else ""
        ),
        "dimensions": dimensions,
        "distance": distance.value,
        "embedding_model": embedding_model,
    }
    params = {"id": str(VECTOR_PLACEMENT_ID)}
    rows = await graph_store.execute_read(read_placement_query(), params)
    if not rows:
        if await _holds_vectors(graph_store, vector_store):
            raise VectorPlacementError(
                "The graph holds vectors but has no vector placement record; "
                "rebuild the graph before using it with this embedder"
            )
        if not record_placement_if_missing:
            return
        rows = await graph_store.execute_write(
            write_placement_query(),
            {
                **params,
                **expected,
                "probe_vector": probe_vector,
                "created_at": datetime.now(UTC).isoformat(),
            },
        )
    if not rows:
        return
    row = rows[0]
    legacy = row.get("embedding_model") is None and row.get("probe_vector") is None
    holds_no_vectors = (
        not await _holds_vectors(graph_store, vector_store) if legacy else False
    )
    defer_identity = legacy and holds_no_vectors and not record_placement_if_missing
    if (
        legacy
        and holds_no_vectors
        and record_placement_if_missing
        and all(
            row.get(key) == value
            for key, value in expected.items()
            if key != "embedding_model"
        )
    ):
        claimed = await graph_store.execute_write(
            claim_legacy_placement_query(),
            {**params, **expected, "probe_vector": probe_vector},
        )
        if claimed:
            row = claimed[0]
        else:
            winner = await graph_store.execute_read(read_placement_query(), params)
            row = winner[0] if winner else row
    for key, value in expected.items():
        if defer_identity and key == "embedding_model":
            continue
        if row.get(key) != value:
            raise VectorPlacementError(
                f"Vector placement {key} is {row.get(key)!r}, requested {value!r}"
            )
    if defer_identity:
        return
    if not _probe_matches(row.get("probe_vector"), probe_vector):
        raise VectorPlacementError(
            "Vector placement probe does not match the embedding model in use"
        )
