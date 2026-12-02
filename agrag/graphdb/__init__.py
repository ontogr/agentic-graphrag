"""Graph storage backends and the build shortcut."""

from typing import Callable, Literal

from opentelemetry.trace import Tracer

from agrag.graphdb.base import GraphStore
from agrag.graphdb.errors import (
    GraphStoreBusyError,
    GraphStoreError,
    GraphStoreMissingExtraError,
)
from agrag.graphdb.falkordb import FalkorDBGraphStore
from agrag.graphdb.neo4j import Neo4jGraphStore
from agrag.graphdb.relate import RelateGraphStore
from agrag.graphdb.settings import FalkorDBSettings, Neo4jSettings, RelateSettings


def _build_neo4j(tracer: Tracer | None = None) -> GraphStore:
    """Build a Neo4j graph store with default settings."""
    return Neo4jGraphStore(settings=Neo4jSettings(), tracer=tracer)


def _build_falkordb(tracer: Tracer | None = None) -> GraphStore:
    """Build a FalkorDB graph store with default settings."""
    return FalkorDBGraphStore(settings=FalkorDBSettings(), tracer=tracer)


def _build_relate(tracer: Tracer | None = None) -> GraphStore:
    """Build an embedded graph store with default settings."""
    return RelateGraphStore(settings=RelateSettings(), tracer=tracer)


_GRAPH_STORE_FACTORIES: dict[str, Callable[..., GraphStore]] = {
    "neo4j": _build_neo4j,
    "falkordb": _build_falkordb,
    "relate": _build_relate,
}

GraphStoreName = Literal["neo4j", "falkordb", "relate"]
DEFAULT_GRAPH_STORE: GraphStoreName = "relate"


def build_graph_store(
    value: GraphStoreName | GraphStore, *, tracer: Tracer | None = None
) -> GraphStore:
    """Build a graph store from a backend name, or return one unchanged.

    Args:
        value: ``"neo4j"``, ``"falkordb"``, ``"relate"``, or a ``GraphStore`` instance.
        tracer: Passed to the newly-built store. Not valid together with an
            already-constructed ``value`` -- that instance's tracer, if any,
            was already fixed at its own construction.

    Returns:
        A ready-to-use graph store.

    Raises:
        ValueError: ``tracer`` is given together with an already-constructed
            ``value``.
    """
    if isinstance(value, GraphStore):
        if tracer is not None:
            raise ValueError(
                "tracer has no effect on an already-constructed GraphStore; "
                "pass it to the store's own constructor instead."
            )
        return value
    return _GRAPH_STORE_FACTORIES[value](tracer=tracer)


__all__ = [
    "DEFAULT_GRAPH_STORE",
    "FalkorDBGraphStore",
    "FalkorDBSettings",
    "GraphStore",
    "GraphStoreBusyError",
    "GraphStoreError",
    "GraphStoreMissingExtraError",
    "GraphStoreName",
    "Neo4jGraphStore",
    "Neo4jSettings",
    "RelateGraphStore",
    "RelateSettings",
    "build_graph_store",
]
