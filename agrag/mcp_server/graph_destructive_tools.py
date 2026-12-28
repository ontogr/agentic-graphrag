"""Register the destructive graph tools.

Each tool asks the client to confirm before it changes anything. The preview
returns the state it would change, with a revision that names that state. The
approved change runs as a background job. The job rechecks the revision after
it holds the write lease, and it refuses to act if the state changed. The
recheck does not stop writers that bypass the lease, such as another process
that opens the graph, so those writers must be paused while a job runs.
"""

import hashlib
from collections.abc import Awaitable, Callable, Sequence
from typing import Annotated, Any
from uuid import UUID

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Resolve
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.presets import ShippedSchemaName
from agrag.cypher.community_read import community_count_query
from agrag.cypher.match_blocks import fetch_keep_apart_query
from agrag.cypher.resolution_read import (
    fetch_active_matches_among_ids_query,
    fetch_match_endpoints_query,
)
from agrag.evidence.source_status import source_status
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from agrag.mcp_server.confirm import (
    ConfirmationResult,
    DestructiveOutcome,
    gate_confirmation,
    run_destructive,
)
from agrag.mcp_server.graph_slot import GraphSlot
from agrag.mcp_server.jobs import JobHandle, JobManager
from agrag.mcp_server.sessions import SessionRegistry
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
_STALE = "the state changed after the preview; preview the change again"
_NO_SCHEMA = (
    "the graph has no schema to replace; call agrag_apply_schema_additions first"
)

Preview = Callable[[], Awaitable[tuple[str, str]]]


def _digest(*parts: str) -> str:
    """Return a sha256 digest of the parts, separated so they cannot run together."""
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _load(schema: ShippedSchemaName | dict[str, Any]) -> GraphSchema:
    """Load a shipped preset or an inline schema object without reading files."""
    if isinstance(schema, dict) and "extends" in schema:
        raise ToolError("external schema sources are not accepted")
    try:
        return load_schema(schema)
    except SchemaLoadError as error:
        raise ToolError(str(error)) from None


def register_graph_destructive_tools(  # noqa: PLR0915
    server: MCPServer,
    store: GraphStore,
    sessions: SessionRegistry,
    slot: GraphSlot,
    jobs: JobManager,
) -> None:
    """Register the destructive graph tools.

    Args:
        server: MCP server that receives the tools.
        store: The store that the previews read.
        sessions: Per-session settings, working directory and approvals.
        slot: The graph that approved changes write through.
        jobs: The manager that runs approved changes in the background.
    """

    async def delete_preview(document_key: str) -> tuple[str, str]:
        status = await source_status(store, document_key)
        text = status.model_dump_json()
        volatile = {"job_age_seconds", "lease_expires_at"}
        return text, _digest(status.model_dump_json(exclude=volatile))

    async def replace_preview(schema: GraphSchema) -> tuple[str, str]:
        stored = await read_stored_schema(store)
        if stored is None:
            raise ToolError(_NO_SCHEMA)
        changes = schema_changes(stored, schema)
        text = "\n".join(changes) or "no removals or tightening; the change is additive"
        return text, stored_schema_fingerprint(stored)

    async def require_writable(ctx: Context[Any, Any]) -> None:
        """Refuse a destructive call before any preview or job starts."""
        state = sessions.state(ctx)
        settings = state.settings
        if settings.read_only:
            raise ToolError("the server is read-only")
        await slot.require_current()

    async def require_graph_scope(ctx: Context[Any, Any]) -> None:
        """Refuse graph-wide changes when the server sees only some documents."""
        state = sessions.state(ctx)
        settings = state.settings
        if "*" not in settings.scope:
            raise ToolError("the server scope must be '*' for this operation")

    async def require_schema() -> None:
        """Refuse a graph operation before a schema is stored."""
        if not await slot.has_schema():
            raise ToolError(_NO_SCHEMA)

    async def verified_write(
        preview: Preview,
        revision: str,
        action: Callable[[Graph], Awaitable[Any]],
    ) -> Any:
        """Run an approved action under the write lock after rechecking its state."""

        async def write(graph: Graph) -> Any:
            _, current = await preview()
            if current != revision:
                raise ToolError(_STALE)
            return await action(graph)

        return await slot.write(write)

    async def confirmed_job(
        kind: str,
        progress: str,
        preview: Preview,
        revision: str,
        action: Callable[[Graph, JobHandle], Awaitable[dict[str, Any]]],
        *,
        document_keys: Sequence[str],
    ) -> Any:
        """Start a job that rechecks approval before its first write."""

        async def run(handle: JobHandle) -> dict[str, Any]:
            await handle.progress(progress)

            async def write(graph: Graph) -> dict[str, Any]:
                _, current = await preview()
                if current != revision:
                    raise ToolError(_STALE)
                return await action(graph, handle)

            return await slot.write(write)

        job = await jobs.start(kind, run, document_keys=document_keys)
        return await jobs.reply(job)

    async def match_preview(ctx: Context[Any, Any], match_id: UUID) -> tuple[str, str]:
        """Describe one match and bind approval to its endpoints."""
        await require_graph_scope(ctx)
        rows = await store.execute_read(
            fetch_match_endpoints_query(), {"match_id": str(match_id)}
        )
        if not rows:
            raise ToolError("match not found")
        row = dict(rows[0])
        endpoints = sorted((str(row["a"]["id"]), str(row["b"]["id"])))
        return (
            f"Deactivate match {match_id} between {endpoints[0]} and {endpoints[1]}.",
            _digest(*endpoints),
        )

    async def block_preview(
        ctx: Context[Any, Any], entity_a_id: UUID, entity_b_id: UUID
    ) -> tuple[str, str]:
        """Describe the keep apart block on a pair, when one exists."""
        await require_graph_scope(ctx)
        ids = sorted((str(entity_a_id), str(entity_b_id)))
        rows = await store.execute_read(fetch_keep_apart_query(), {"entity_ids": ids})
        revision = _digest(
            *(
                f"{row['entity_a_id']}:{row['entity_b_id']}:{row.get('source') or ''}"
                for row in sorted(rows, key=str)
            )
        )
        return f"Lift the keep apart block between {ids[0]} and {ids[1]}.", revision

    async def communities_preview(ctx: Context[Any, Any]) -> tuple[str, str]:
        """Bind approval to the current schema and community count."""
        await require_graph_scope(ctx)
        await require_schema()
        rows = await store.execute_read(community_count_query(), {})
        count = int(rows[0]["count"]) if rows else 0
        stored = await read_stored_schema(store)
        if stored is None:
            raise ToolError(_NO_SCHEMA)
        return (
            f"Recompute communities; {count} are stored.",
            _digest(stored_schema_fingerprint(stored), str(count)),
        )

    async def consolidation_preview(ctx: Context[Any, Any]) -> tuple[str, str]:
        """Dry-run consolidation and bind approval to its matched pairs."""
        await require_graph_scope(ctx)
        await require_schema()
        report = await slot.dry_run(lambda graph: graph.consolidate(apply=False))
        text = report.model_dump_json()
        pairs: list[str] = []
        for match in report.would_match:
            first, second = sorted((str(match.entity_a_id), str(match.entity_b_id)))
            pairs.append(f"{first}|{second}|{match.comparator}")
        return f"Consolidate entities: {text}", _digest(*sorted(pairs))

    async def reevaluate_preview(
        ctx: Context[Any, Any], entity_ids: list[UUID]
    ) -> tuple[str, str]:
        """Bind approval to the entities and their active matches."""
        await require_graph_scope(ctx)
        await require_schema()
        ids = sorted(str(value) for value in entity_ids)
        rows = await store.execute_read(
            fetch_active_matches_among_ids_query(), {"ids": ids}
        )
        matches = ",".join(
            sorted(str(row["match_id"]) for row in rows if isinstance(row, dict))
        )
        return f"Reevaluate {len(ids)} entities.", _digest(*ids, matches)

    async def prune_vectors_preview(ctx: Context[Any, Any]) -> tuple[str, str]:
        """Bind vector pruning to the schema that owns the graph."""
        await require_graph_scope(ctx)
        await require_schema()
        stored = await read_stored_schema(store)
        if stored is None:
            raise ToolError(_NO_SCHEMA)
        return (
            "Prune vectors that the graph no longer lists.",
            stored_schema_fingerprint(stored),
        )

    async def delete_gate(
        ctx: Context[Any, Any],
        document_key: str,
        purge: bool = False,
        confirmation_token: str | None = None,
    ) -> Any:
        """Preview a document removal and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        if not settings.allows_document(document_key):
            raise ToolError("the document key is outside the configured scope")
        await jobs.reject_waiting_document(document_key)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="delete_document",
            arguments={"document_key": document_key, "purge": purge},
            scope=settings.scope,
            preview=lambda: delete_preview(document_key),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        name="agrag_delete_document",
        annotations=_DESTRUCTIVE,
        description=(
            "Remove a document from the graph, as a background job. purge also "
            "deletes every stored version and its evidence."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def delete_document(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(delete_gate)],
        document_key: Annotated[str, Field(min_length=1, max_length=1000)],
        purge: bool = False,
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Start the approved removal after the client confirms it."""
        state = sessions.state(ctx)
        settings = state.settings

        async def preview() -> tuple[str, str]:
            return await delete_preview(document_key)

        async def apply(revision: str) -> Any:
            async def remove(handle: JobHandle) -> dict[str, Any]:
                await handle.progress("removing document")

                async def delete(graph: Graph) -> dict[str, Any]:
                    if purge:
                        await graph.purge_document(document_key)
                    else:
                        await graph.delete_document(document_key)
                    return {"document_key": document_key, "purged": purge}

                return await verified_write(preview, revision, delete)

            job = await jobs.start(
                "delete_document", remove, document_keys=[document_key]
            )
            return await jobs.reply(job)

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="delete_document",
            arguments={"document_key": document_key, "purge": purge},
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            timeout_seconds=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def replace_gate(
        ctx: Context[Any, Any],
        schema: ShippedSchemaName | dict[str, Any],
        confirmation_token: str | None = None,
    ) -> Any:
        """Preview a schema replacement and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        await require_graph_scope(ctx)
        graph_schema = _load(schema)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="replace_schema",
            arguments={"schema": schema},
            scope=settings.scope,
            preview=lambda: replace_preview(graph_schema),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        name="agrag_replace_schema",
        annotations=_DESTRUCTIVE,
        description=(
            "Replace the stored schema, as a background job. The preview lists "
            "removals and tightening. Pass a shipped schema name or an inline "
            "schema object. External schema sources are not accepted."
        ),
    )
    async def replace_schema(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(replace_gate)],
        schema: ShippedSchemaName | dict[str, Any],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Start the approved schema replacement after the client confirms it."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        await require_graph_scope(ctx)
        graph_schema = _load(schema)

        async def preview() -> tuple[str, str]:
            return await replace_preview(graph_schema)

        async def apply(revision: str) -> Any:
            async def publish(handle: JobHandle) -> dict[str, Any]:
                await handle.progress("replacing schema")
                await slot.install(
                    graph_schema, replace_schema=True, expected_fingerprint=revision
                )
                return {"schema": graph_schema.name, "version": graph_schema.version}

            job = await jobs.start(
                "replace_schema", publish, document_keys=sorted(settings.scope)
            )
            return await jobs.reply(job)

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="replace_schema",
            arguments={"schema": schema},
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            timeout_seconds=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def deactivate_gate(
        ctx: Context[Any, Any],
        match_id: UUID,
        confirmation_token: str | None = None,
    ) -> Any:
        """Preview a match deactivation and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="deactivate_match",
            arguments={"match_id": str(match_id)},
            scope=settings.scope,
            preview=lambda: match_preview(ctx, match_id),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        name="agrag_deactivate_match",
        annotations=_DESTRUCTIVE,
        description=(
            "Deactivate one committed match and keep its pair apart, as a "
            "background job after the client confirms the preview."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def deactivate_match(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(deactivate_gate)],
        match_id: UUID,
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Deactivate a match after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings

        async def preview() -> tuple[str, str]:
            return await match_preview(ctx, match_id)

        async def apply(revision: str) -> Any:
            async def deactivate(graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                entities = await graph.deactivate_match(match_id)
                return {"matches": [item.model_dump(mode="json") for item in entities]}

            return await confirmed_job(
                "deactivate_match",
                "deactivating match",
                preview,
                revision,
                deactivate,
                document_keys=sorted(settings.scope),
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="deactivate_match",
            arguments={"match_id": str(match_id)},
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            timeout_seconds=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def allow_gate(
        ctx: Context[Any, Any],
        entity_a_id: UUID,
        entity_b_id: UUID,
        confirmation_token: str | None = None,
    ) -> Any:
        """Preview lifting a keep apart block and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="lift_keep_apart",
            arguments={
                "entity_a_id": str(entity_a_id),
                "entity_b_id": str(entity_b_id),
            },
            scope=settings.scope,
            preview=lambda: block_preview(ctx, entity_a_id, entity_b_id),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        name="agrag_lift_keep_apart",
        annotations=_DESTRUCTIVE,
        description=(
            "Lift the keep apart block on a pair of entities, as a background "
            "job after the client confirms the preview."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def lift_keep_apart(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(allow_gate)],
        entity_a_id: UUID,
        entity_b_id: UUID,
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Lift a block after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings

        async def preview() -> tuple[str, str]:
            return await block_preview(ctx, entity_a_id, entity_b_id)

        async def apply(revision: str) -> Any:
            async def allow(graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                await graph.lift_keep_apart(entity_a_id, entity_b_id)
                return {"allowed": True}

            return await confirmed_job(
                "lift_keep_apart",
                "lifting keep apart block",
                preview,
                revision,
                allow,
                document_keys=sorted(settings.scope),
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="lift_keep_apart",
            arguments={
                "entity_a_id": str(entity_a_id),
                "entity_b_id": str(entity_b_id),
            },
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            timeout_seconds=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def communities_gate(
        ctx: Context[Any, Any], confirmation_token: str | None = None
    ) -> Any:
        """Preview community recomputation and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="apply_communities",
            arguments={},
            scope=settings.scope,
            preview=lambda: communities_preview(ctx),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        name="agrag_apply_communities",
        annotations=_DESTRUCTIVE,
        description=(
            "Recompute and write entity communities from the current schema, "
            "as a background job. Prior communities are replaced."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def apply_communities(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(communities_gate)],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Write communities after the client confirms the recomputation."""
        state = sessions.state(ctx)
        settings = state.settings

        async def apply(revision: str) -> Any:
            async def detect(graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                result = await graph.detect_communities(apply=True)
                return result.model_dump(mode="json")

            return await confirmed_job(
                "apply_communities",
                "detecting communities",
                lambda: communities_preview(ctx),
                revision,
                detect,
                document_keys=sorted(settings.scope),
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="apply_communities",
            arguments={},
            scope=settings.scope,
            preview=lambda: communities_preview(ctx),
            confirmation_token=confirmation_token,
            timeout_seconds=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def consolidate_gate(
        ctx: Context[Any, Any], confirmation_token: str | None = None
    ) -> Any:
        """Preview entity consolidation and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="consolidate_entities",
            arguments={},
            scope=settings.scope,
            preview=lambda: consolidation_preview(ctx),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        name="agrag_consolidate_entities",
        annotations=_DESTRUCTIVE,
        description=(
            "Consolidate matching entities into resolved groups, as a "
            "background job. The preview runs the same check without writing."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def consolidate_entities(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(consolidate_gate)],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Consolidate entities after the client confirms the dry run."""
        state = sessions.state(ctx)
        settings = state.settings

        async def apply(revision: str) -> Any:
            async def consolidate(graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                result = await graph.consolidate(apply=True)
                return result.model_dump(mode="json")

            return await confirmed_job(
                "consolidate_entities",
                "consolidating entities",
                lambda: consolidation_preview(ctx),
                revision,
                consolidate,
                document_keys=sorted(settings.scope),
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="consolidate_entities",
            arguments={},
            scope=settings.scope,
            preview=lambda: consolidation_preview(ctx),
            confirmation_token=confirmation_token,
            timeout_seconds=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def reevaluate_gate(
        ctx: Context[Any, Any],
        entity_ids: list[UUID],
        confirmation_token: str | None = None,
    ) -> Any:
        """Preview match reevaluation and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="reevaluate_matches",
            arguments={"entity_ids": [str(value) for value in entity_ids]},
            scope=settings.scope,
            preview=lambda: reevaluate_preview(ctx, entity_ids),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        name="agrag_reevaluate_matches",
        annotations=_DESTRUCTIVE,
        description=(
            "Reevaluate matches among the given entities, as a background "
            "job. Only that set of entities is compared or changed."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def reevaluate_matches(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(reevaluate_gate)],
        entity_ids: Annotated[list[UUID], Field(max_length=200)],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Reevaluate matches after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings

        async def preview() -> tuple[str, str]:
            return await reevaluate_preview(ctx, entity_ids)

        async def apply(revision: str) -> Any:
            async def reevaluate(graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                result = await graph.reevaluate(entity_ids)
                return result.model_dump(mode="json")

            return await confirmed_job(
                "reevaluate_matches",
                "reevaluating matches",
                preview,
                revision,
                reevaluate,
                document_keys=sorted(settings.scope),
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="reevaluate_matches",
            arguments={"entity_ids": [str(value) for value in entity_ids]},
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            timeout_seconds=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def prune_vectors_gate(
        ctx: Context[Any, Any], confirmation_token: str | None = None
    ) -> Any:
        """Preview vector pruning and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="prune_vectors",
            arguments={},
            scope=settings.scope,
            preview=lambda: prune_vectors_preview(ctx),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        name="agrag_prune_vectors",
        annotations=_DESTRUCTIVE,
        description=(
            "Delete stored vectors whose graph node or relationship text no "
            "longer exists, as a background job. The graph must use an external "
            "vector store."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def prune_vectors(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(prune_vectors_gate)],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, DestructiveOutcome]:
        """Prune vectors after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings

        async def apply(revision: str) -> Any:
            async def prune(graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                result = await graph.repair_vectors(prune=True)
                return result.model_dump(mode="json")

            return await confirmed_job(
                "prune_vectors",
                "pruning vectors",
                lambda: prune_vectors_preview(ctx),
                revision,
                prune,
                document_keys=sorted(settings.scope),
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="prune_vectors",
            arguments={},
            scope=settings.scope,
            preview=lambda: prune_vectors_preview(ctx),
            confirmation_token=confirmation_token,
            timeout_seconds=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )
