"""The graph that MCP writes go through, opened once per server process."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from mcp.server.mcpserver.exceptions import ToolError

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.merge import no_llm_descriptions
from agrag.ingestion.settings import ExtractionSettings
from agrag.schema.errors import StaleSchemaError
from agrag.schema.stored import read_stored_schema, stored_schema_fingerprint
from agrag.vectordb.base import VectorStore


NO_SCHEMA_MESSAGE = "the graph has no schema yet; call set_initial_schema first"
_ResultT = TypeVar("_ResultT")


class GraphSlot:
    """Hold the graph that writes use and open it from the stored schema.

    The first write opens the graph from the schema the store holds. A write
    that finds the schema replaced by another handle drops the cached graph,
    so the next write opens the new schema.
    """

    def __init__(
        self,
        store: GraphStore,
        embedder: Embedder,
        vector_store: VectorStore | None,
        extractor: Extractor | None,
    ) -> None:
        """Bind the slot to the store and the components a graph needs.

        Args:
            store: The connected store that the read tools share.
            embedder: Embeds chunks and entities during writes.
            vector_store: Optional external vector index.
            extractor: The local extractor. None uses the default GLiNER model.
        """
        self._store = store
        self._embedder = embedder
        self._vector_store = vector_store
        self._extractor = extractor
        self._graph: Graph | None = None
        self._lock = asyncio.Lock()

    async def has_schema(self) -> bool:
        """Report whether the store holds a schema for writes to use."""
        return await read_stored_schema(self._store) is not None

    async def install(
        self,
        schema: GraphSchema,
        *,
        replace_schema: bool = False,
        expect_absent: bool = False,
        expected_fingerprint: str | None = None,
    ) -> None:
        """Provision the graph under a schema and keep it for later writes.

        Args:
            schema: The schema to publish.
            replace_schema: Accept a change that removes or tightens the stored
                schema. False refuses such a change.
            expect_absent: Publish only while the store still has no schema.
                A schema published by another writer fails the install.
            expected_fingerprint: Fingerprint the stored schema must still
                have when the install takes the lock. None skips the check.

        Raises:
            SchemaChangeError: The change removes or tightens the stored schema
                and replace_schema is false.
            StaleSchemaError: expect_absent is true but a schema is stored.
        """
        async with self._lock:
            if expected_fingerprint is not None:
                stored = await read_stored_schema(self._store)
                current = (
                    stored_schema_fingerprint(stored) if stored is not None else ""
                )
                if current != expected_fingerprint:
                    raise StaleSchemaError(
                        expected=expected_fingerprint, current=current or None
                    )
            self._graph = await self._open(
                schema, replace_schema=replace_schema, expect_absent=expect_absent
            )

    async def write(self, action: Callable[[Graph], Awaitable[_ResultT]]) -> _ResultT:
        """Run one write against the cached graph.

        Args:
            action: The write to run. It receives the graph opened from the
                stored schema.

        Returns:
            The result of the write.

        Raises:
            ToolError: The graph has no stored schema yet.
            StaleSchemaError: The stored schema changed under the cached graph.
                The next write opens the stored schema again.
        """
        async with self._lock:
            if self._graph is None:
                stored = await read_stored_schema(self._store)
                if stored is None:
                    raise ToolError(NO_SCHEMA_MESSAGE)
                self._graph = await self._open(stored)
            graph = self._graph
        try:
            with no_llm_descriptions():
                return await action(graph)
        except StaleSchemaError:
            async with self._lock:
                if self._graph is graph:
                    self._graph = None
            raise

    async def _open(
        self,
        schema: GraphSchema,
        *,
        replace_schema: bool = False,
        expect_absent: bool = False,
    ) -> Graph:
        """Open the graph, which provisions and publishes the schema.

        The read tools share the stores the slot was given, so a failed open
        leaves them connected. Description merges stay local to this process.
        """
        with no_llm_descriptions():
            return await Graph.open(
                schema=schema,
                graph_store=self._store,
                embedder=self._embedder,
                vector_store=self._vector_store,
                extractor=self._extractor,
                extraction_settings=ExtractionSettings(mode="gliner"),
                max_llm_pairs=0,
                replace_schema=replace_schema,
                expect_absent=expect_absent,
                close_stores_on_error=False,
            )
