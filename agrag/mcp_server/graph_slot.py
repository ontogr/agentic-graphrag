"""The graph that MCP writes go through, opened once per server process."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from mcp.server.mcpserver.exceptions import ToolError

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion.errors import GraphNeedsRebuildError
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph, check_graph_is_current
from agrag.ingestion.settings import ExtractionSettings
from agrag.schema.errors import StaleSchemaError
from agrag.schema.stored import (
    read_stored_schema,
    require_stored_schema,
    stored_schema_fingerprint,
)
from agrag.vectordb.base import VectorStore


NO_SCHEMA_MESSAGE = (
    "the graph has no schema yet; call agrag_apply_schema_additions first"
)
_ResultT = TypeVar("_ResultT")


class GraphSlot:
    """Hold the graph that writes use and open it from the stored schema.

    The first write opens the graph from the schema the store holds. Each later
    write opens it again when the stored schema changed in the meantime, for
    example because another server replaced it.
    """

    def __init__(
        self,
        store: GraphStore,
        embedder: Embedder,
        vector_store: VectorStore | None,
        extractor: Extractor | None,
        *,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        """Bind the slot to the store and the components a graph needs.

        Args:
            store: The connected store that the read tools share.
            embedder: Embeds chunks and entities during writes.
            vector_store: Optional external vector index.
            extractor: Local extractor for ``gliner`` and ``hybrid``. None uses
                the default GLiNER model in those modes.
            before_write: Check whether a mutation may start on this owner.
        """
        self._store = store
        self._embedder = embedder
        self._vector_store = vector_store
        self._extractor = extractor
        self._before_write = before_write
        self._graph: Graph | None = None
        self._fingerprint: str | None = None
        self._checked_current = False
        self._lock = asyncio.Lock()

    async def has_schema(self) -> bool:
        """Report whether the store holds a schema for writes to use."""
        return await read_stored_schema(self._store) is not None

    async def require_current(self) -> None:
        """Refuse a write to a graph that an older version built.

        A graph that passed the check stays current, so later calls skip it.

        Raises:
            ToolError: The graph must be built again. The message says so.
        """
        if self._checked_current:
            return
        try:
            await check_graph_is_current(self._store)
        except GraphNeedsRebuildError as error:
            raise ToolError(str(error)) from None
        self._checked_current = True

    async def require_writable(self) -> None:
        """Refuse a write to a graph that must be built again or has no schema.

        Raises:
            ToolError: The graph must be built again, or it has no stored schema.
        """
        await self.require_current()
        if not await self.has_schema():
            raise ToolError(NO_SCHEMA_MESSAGE)

    async def install(
        self,
        schema: GraphSchema,
        *,
        replace_schema: bool = False,
        expected_fingerprint: str | None = None,
        require_no_stored_schema: bool = False,
    ) -> None:
        """Provision the graph under a schema and keep it for later writes.

        Args:
            schema: The schema to publish.
            replace_schema: Accept a change that removes or tightens the stored
                schema. False refuses such a change.
            expected_fingerprint: Fingerprint the stored schema must still have
                when the publication commits. None checks the publication against
                the schema the open observes.
            require_no_stored_schema: Publish only while the graph holds no schema.

        Raises:
            SchemaChangeError: The change removes or tightens the stored schema
                and replace_schema is false.
            StaleSchemaError: The stored schema is not the expected one, or
                require_no_stored_schema is true and a schema is stored.
        """
        if self._before_write is not None:
            self._before_write()
        async with self._lock:
            self._graph = await self._open(
                schema,
                replace_schema=replace_schema,
                expected_fingerprint=expected_fingerprint,
                require_no_stored_schema=require_no_stored_schema,
            )
            stored = await read_stored_schema(self._store)
            self._fingerprint = (
                None if stored is None else stored_schema_fingerprint(stored)
            )

    async def ensure_schema(self, default: GraphSchema) -> GraphSchema:
        """Return the stored schema, publishing ``default`` on an empty graph.

        The publication commits only while the graph still has no schema. A
        schema published by another writer after the check makes it raise
        StaleSchemaError, so the first publication wins.

        Args:
            default: The schema to publish when the graph holds none.

        Returns:
            The schema the graph uses for the write that follows.

        Raises:
            StaleSchemaError: Another writer published a schema after the check.
        """
        if await read_stored_schema(self._store) is None:
            await self.install(default, require_no_stored_schema=True)
        return await require_stored_schema(self._store)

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
        if self._before_write is not None:
            self._before_write()
        graph = await self.open()
        try:
            return await action(graph)
        except StaleSchemaError:
            async with self._lock:
                if self._graph is graph:
                    self._graph = None
            raise

    async def open(self) -> Graph:
        """Open the stored schema and resume any unfinished document runs."""
        async with self._lock:
            stored = await read_stored_schema(self._store)
            if stored is None:
                raise ToolError(NO_SCHEMA_MESSAGE)
            fingerprint = stored_schema_fingerprint(stored)
            if self._graph is None or fingerprint != self._fingerprint:
                self._graph = await self._open(stored)
                self._fingerprint = fingerprint
            return self._graph

    async def dry_run(self, action: Callable[[Graph], Awaitable[_ResultT]]) -> _ResultT:
        """Run a read-only action on a graph built from the stored schema.

        The graph is not opened, so nothing is provisioned, published, or
        recovered while the action runs.

        Args:
            action: The read to run. It receives an unopened graph for the
                stored schema.

        Returns:
            The result of the action.

        Raises:
            ToolError: The graph has no stored schema yet.
        """
        stored = await read_stored_schema(self._store)
        if stored is None:
            raise ToolError(NO_SCHEMA_MESSAGE)
        graph = Graph(
            schema=stored,
            graph_store=self._store,
            embedder=self._embedder,
            vector_store=self._vector_store,
            extractor=self._extractor,
            extraction_settings=ExtractionSettings(client_work=True),
        )
        return await action(graph)

    async def _open(
        self,
        schema: GraphSchema,
        *,
        replace_schema: bool = False,
        expected_fingerprint: str | None = None,
        require_no_stored_schema: bool = False,
    ) -> Graph:
        """Open the graph, which provisions and publishes the schema.

        The read tools share the stores the slot was given, so a failed open
        leaves them connected. A successful open has passed the currency check.
        """
        graph = await Graph.open(
            schema=schema,
            graph_store=self._store,
            embedder=self._embedder,
            vector_store=self._vector_store,
            extractor=self._extractor,
            extraction_settings=ExtractionSettings(client_work=True),
            replace_schema=replace_schema,
            expected_fingerprint=expected_fingerprint,
            require_no_stored_schema=require_no_stored_schema,
            close_stores_on_error=False,
        )
        self._checked_current = True
        return graph
