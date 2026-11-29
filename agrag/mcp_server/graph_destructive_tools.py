"""Register the destructive graph tools.

Each tool asks the client to confirm before it changes anything. The preview
returns the state it would change, with a revision that names that state. The
approved change runs as a background job. The job reads the revision again
after it holds the write lease, and it refuses to act if the state changed.
"""

import hashlib
from collections.abc import Awaitable, Callable
from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Resolve
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import BaseModel, Field

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.mcp_job import McpJobState
from agrag.evidence.source_status import source_status
from agrag.graphdb.base import GraphStore
from agrag.mcp_server.confirm import (
    ConfirmationResult,
    gate_confirmation,
    run_destructive,
)
from agrag.mcp_server.graph_slot import GraphSlot
from agrag.mcp_server.jobs import JobHandle, JobManager
from agrag.mcp_server.settings import McpServerSettings
from agrag.schema.errors import SchemaLoadError
from agrag.schema.loader import load_schema
from agrag.schema.stored import (
    read_stored_schema,
    schema_changes,
    stored_schema_fingerprint,
)


_DESTRUCTIVE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=False,
)
_PRESETS = Literal["default", "operations", "legal"]
_STALE = "the state changed after the preview; preview the change again"
_NO_SCHEMA = "the graph has no schema to replace; call set_initial_schema first"

Preview = Callable[[], Awaitable[tuple[str, str]]]


class GraphDestructiveOutcome(BaseModel):
    """A preview, a decline, or the job started by a confirmed graph change."""

    operation: str | None = None
    preview: str | None = None
    confirmation_token: str | None = None
    declined: bool | None = None
    id: str | None = None
    kind: str | None = None
    owner_scope: str | None = None
    state: McpJobState | None = None
    progress: str | None = None
    cancellation_requested: bool | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    lease_expires_at: int | None = None


def _digest(*parts: str) -> str:
    """Return a sha256 digest of the parts, separated so they cannot run together."""
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _load(schema: _PRESETS | dict[str, Any]) -> GraphSchema:
    """Load a shipped preset or an inline schema object without reading files."""
    if isinstance(schema, dict) and "extends" in schema:
        raise ToolError("external schema sources are not accepted")
    try:
        return load_schema(schema)
    except SchemaLoadError as error:
        raise ToolError(str(error)) from None


def register_graph_destructive_tools(
    server: MCPServer,
    store: GraphStore,
    settings: McpServerSettings,
    slot: GraphSlot,
    jobs: JobManager,
) -> None:
    """Register the destructive graph tools.

    Args:
        server: MCP server that receives the tools.
        store: The store that the previews read.
        settings: Trusted read-only gate and document scope.
        slot: The graph that approved changes write through.
        jobs: The manager that runs approved changes in the background.
    """

    async def delete_preview(document_key: str) -> tuple[str, str]:
        status = await source_status(store, document_key)
        text = status.model_dump_json()
        return text, _digest(text)

    async def replace_preview(schema: GraphSchema) -> tuple[str, str]:
        stored = await read_stored_schema(store)
        if stored is None:
            raise ToolError(_NO_SCHEMA)
        changes = schema_changes(stored, schema)
        text = "\n".join(changes) or "no removals or tightening; the change is additive"
        revision = _digest(
            stored_schema_fingerprint(stored), stored_schema_fingerprint(schema)
        )
        return text, revision

    async def delete_gate(
        ctx: Context[Any, Any],
        document_key: str,
        purge: bool = False,
        confirmation_token: str | None = None,
    ) -> Any:
        """Preview a document removal and ask the client for consent."""
        if settings.read_only:
            raise ToolError("the server is read-only")
        if not settings.allows_document(document_key):
            raise ToolError("the document key is outside the configured scope")
        return await gate_confirmation(
            ctx,
            operation="delete_document",
            arguments={"document_key": document_key, "purge": purge},
            scope=settings.scope,
            preview=lambda: delete_preview(document_key),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        annotations=_DESTRUCTIVE,
        description=(
            "Remove a document from the graph, as a background job. purge also "
            "deletes every stored version and its evidence."
        ),
    )
    async def delete_document(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(delete_gate)],
        document_key: Annotated[str, Field(min_length=1, max_length=1000)],
        purge: bool = False,
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
        """Start the approved removal after the client confirms it."""

        async def preview() -> tuple[str, str]:
            return await delete_preview(document_key)

        async def apply(revision: str) -> Any:
            async def remove(handle: JobHandle) -> dict[str, Any]:
                await handle.progress("removing document")
                _, current = await preview()
                if current != revision:
                    raise ToolError(_STALE)
                if purge:
                    await slot.write(lambda graph: graph.purge_document(document_key))
                else:
                    await slot.write(lambda graph: graph.delete_document(document_key))
                return {"document_key": document_key, "purged": purge}

            return await jobs.start("delete_document", remove)

        return await run_destructive(
            ctx,
            confirmation,
            operation="delete_document",
            arguments={"document_key": document_key, "purge": purge},
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            deadline=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def replace_gate(
        ctx: Context[Any, Any],
        schema: _PRESETS | dict[str, Any],
        confirmation_token: str | None = None,
    ) -> Any:
        """Preview a schema replacement and ask the client for consent."""
        if settings.read_only:
            raise ToolError("the server is read-only")
        if "*" not in settings.scope:
            raise ToolError("the server scope must be '*' to replace the schema")
        graph_schema = _load(schema)
        return await gate_confirmation(
            ctx,
            operation="replace_schema",
            arguments={"schema": schema},
            scope=settings.scope,
            preview=lambda: replace_preview(graph_schema),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        annotations=_DESTRUCTIVE,
        description=(
            "Replace the stored schema, as a background job. The preview lists "
            "removals and tightening. Pass a shipped preset name or an inline "
            "schema object. External schema sources are not accepted."
        ),
    )
    async def replace_schema(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(replace_gate)],
        schema: _PRESETS | dict[str, Any],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
        """Start the approved schema replacement after the client confirms it."""
        graph_schema = _load(schema)

        async def preview() -> tuple[str, str]:
            return await replace_preview(graph_schema)

        async def apply(revision: str) -> Any:
            async def publish(handle: JobHandle) -> dict[str, Any]:
                await handle.progress("replacing schema")
                _, current = await preview()
                if current != revision:
                    raise ToolError(_STALE)
                await slot.install(graph_schema, replace_schema=True)
                return {"schema": graph_schema.name, "version": graph_schema.version}

            return await jobs.start("replace_schema", publish)

        return await run_destructive(
            ctx,
            confirmation,
            operation="replace_schema",
            arguments={"schema": schema},
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            deadline=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )
