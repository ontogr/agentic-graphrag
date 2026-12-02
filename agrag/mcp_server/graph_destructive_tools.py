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
from typing import Annotated, Any, Literal
from uuid import UUID

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Resolve
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import BaseModel, Field, ValidationError

from agrag.candidates.review import list_candidates as list_candidate_groups
from agrag.candidates.review import (
    move_candidates,
    reject_candidates,
)
from agrag.candidates.review import (
    prune_candidates as prune_candidate_groups,
)
from agrag.common.data_models.candidate import CandidateState
from agrag.common.data_models.candidate_review import (
    CandidateGroup,
    CandidateQuery,
    SchemaPatch,
    states_that_reach,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.mcp_job import McpJobState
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
_PRESETS = Literal["default", "operations", "legal"]
_STALE = "the state changed after the preview; preview the change again"
_NO_SCHEMA = "the graph has no schema to replace; call apply_schema_additions first"

Preview = Callable[[], Awaitable[tuple[str, str]]]


class GraphDestructiveOutcome(BaseModel):
    """A preview, a decline, or the job started by a confirmed graph change."""

    operation: str | None = None
    preview: str | None = None
    confirmation_token: str | None = None
    declined: bool | None = None
    id: str | None = None
    kind: str | None = None
    document_keys: list[str] | None = None
    state: McpJobState | None = None
    progress: str | None = None
    cancellation_requested: bool | None = None
    result: Any = None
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


def _parse_patch(raw: dict[str, Any]) -> SchemaPatch:
    """Validate a patch sent back from a candidate patch read."""
    try:
        return SchemaPatch.model_validate(raw)
    except ValidationError as error:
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
        rows = await store.execute_read(
            fetch_keep_apart_query(), {"entity_ids": ids, "pending_job_id": None}
        )
        state = _digest(
            *(
                f"{row['first_entity_id']}:{row['second_entity_id']}:"
                f"{row.get('source') or ''}"
                for row in sorted(rows, key=str)
            )
        )
        return f"Lift the keep apart block between {ids[0]} and {ids[1]}.", state

    async def review_groups(
        keys: list[str], to_state: CandidateState
    ) -> list[CandidateGroup]:
        """List candidate groups in a state that can enter to_state."""
        groups: list[CandidateGroup] = []
        for state in states_that_reach(to_state):
            groups.extend(
                await list_candidate_groups(
                    store,
                    CandidateQuery(state=state),
                    limit=len(keys),
                    keys=frozenset(keys),
                )
            )
        return groups

    async def candidate_rows(
        keys: list[str], action: str
    ) -> list[dict[str, str | None]]:
        """Resolve candidate keys to the groups that the action can review."""
        to_state: CandidateState = "approved" if action == "move" else "rejected"
        visible = {group.key: group for group in await review_groups(keys, to_state)}
        rows: list[dict[str, str | None]] = []
        for key in keys:
            group = visible.get(key)
            if group is None:
                raise ToolError(
                    "the candidate key does not exist or cannot take this action"
                )
            rows.append({"key": key, "state": group.state})
        return rows

    async def candidate_preview(
        ctx: Context[Any, Any], keys: list[str], action: str
    ) -> tuple[str, str]:
        """Describe the candidate groups an approved call would review."""
        await require_writable(ctx)
        await require_graph_scope(ctx)
        rows = await candidate_rows(keys, action)
        state = _digest(*(f"{row['key']}:{row['state']}" for row in rows))
        return f"{action} {len(rows)} candidate group(s).", state

    async def patch_preview(
        ctx: Context[Any, Any], patch: SchemaPatch
    ) -> tuple[str, str]:
        """Bind approval to the patch and the stored schema it applies to."""
        await require_graph_scope(ctx)
        await require_schema()
        stored = await read_stored_schema(store)
        if stored is None:
            raise ToolError(_NO_SCHEMA)
        return (
            f"Apply patch {patch.patch_id}.",
            _digest(patch.patch_id, stored_schema_fingerprint(stored)),
        )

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
            fetch_active_matches_among_ids_query(), {"ids": ids, "job_id": None}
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
            "Prune vectors whose nodes no longer exist.",
            stored_schema_fingerprint(stored),
        )

    async def prune_candidates_preview(
        ctx: Context[Any, Any],
        rejected: bool,
        older_than_days: int | None,
        below_count: int | None,
    ) -> tuple[str, str]:
        """Dry-run a candidate prune and bind approval to its report."""
        await require_graph_scope(ctx)
        await require_schema()
        report = await prune_candidate_groups(
            store,
            rejected=rejected,
            pending_older_than_days=older_than_days,
            pending_below_count=below_count,
            apply=False,
        )
        text = report.model_dump_json()
        return f"Prune candidate groups: {text}", _digest(text)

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
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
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
            deadline=settings.request_deadline_seconds,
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
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
        """Deactivate a match after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings

        async def preview() -> tuple[str, str]:
            return await match_preview(ctx, match_id)

        async def apply(revision: str) -> Any:
            async def deactivate(graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                entities = await graph.deactivate_match(match_id)
                return {"result": [item.model_dump(mode="json") for item in entities]}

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
            deadline=settings.request_deadline_seconds,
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
            operation="allow_match",
            arguments={
                "entity_a_id": str(entity_a_id),
                "entity_b_id": str(entity_b_id),
            },
            scope=settings.scope,
            preview=lambda: block_preview(ctx, entity_a_id, entity_b_id),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        annotations=_DESTRUCTIVE,
        description=(
            "Lift the keep apart block on a pair of entities, as a background "
            "job after the client confirms the preview."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def allow_match(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(allow_gate)],
        entity_a_id: UUID,
        entity_b_id: UUID,
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
        """Lift a block after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings

        async def preview() -> tuple[str, str]:
            return await block_preview(ctx, entity_a_id, entity_b_id)

        async def apply(revision: str) -> Any:
            async def allow(graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                await graph.allow_match(entity_a_id, entity_b_id)
                return {"result": {"allowed": True}}

            return await confirmed_job(
                "allow_match",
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
            operation="allow_match",
            arguments={
                "entity_a_id": str(entity_a_id),
                "entity_b_id": str(entity_b_id),
            },
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            deadline=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def review_gate(
        ctx: Context[Any, Any],
        keys: list[str],
        action: Literal["move", "reject"],
        confirmation_token: str | None = None,
    ) -> Any:
        """Preview a candidate review and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="review_candidates",
            arguments={"keys": keys, "action": action},
            scope=settings.scope,
            preview=lambda: candidate_preview(ctx, keys, action),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        annotations=_DESTRUCTIVE,
        description=(
            "Approve or reject candidate groups as a background job. move "
            "approves the groups; reject keeps them as suppression records. "
            "Requires the server "
            "scope '*', because a group can rest on documents outside a narrower "
            "scope."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def review_candidates(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(review_gate)],
        keys: Annotated[list[str], Field(min_length=1, max_length=200)],
        action: Literal["move", "reject"],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
        """Review in-scope candidates after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings

        async def preview() -> tuple[str, str]:
            return await candidate_preview(ctx, keys, action)

        async def apply(revision: str) -> Any:
            async def review(_graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                rows = await candidate_rows(keys, action)
                if action == "move":
                    outcome = await move_candidates(store, rows, to_state="approved")
                else:
                    outcome = await reject_candidates(
                        store, keys=[str(row["key"]) for row in rows]
                    )
                return outcome.model_dump(mode="json")

            return await confirmed_job(
                "review_candidates",
                "reviewing candidates",
                preview,
                revision,
                review,
                document_keys=sorted(settings.scope),
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="review_candidates",
            arguments={"keys": keys, "action": action},
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            deadline=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def prune_candidates_gate(
        ctx: Context[Any, Any],
        rejected: bool,
        pending_older_than_days: int | None,
        pending_below_count: int | None,
        confirmation_token: str | None = None,
    ) -> Any:
        """Preview a candidate prune and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="prune_candidates",
            arguments={
                "rejected": rejected,
                "pending_older_than_days": pending_older_than_days,
                "pending_below_count": pending_below_count,
            },
            scope=settings.scope,
            preview=lambda: prune_candidates_preview(
                ctx, rejected, pending_older_than_days, pending_below_count
            ),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        annotations=_DESTRUCTIVE,
        description=(
            "Delete candidate groups that match a prune criterion, as a "
            "background job after the client confirms the dry run."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def prune_candidates(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(prune_candidates_gate)],
        rejected: bool = False,
        pending_older_than_days: Annotated[int | None, Field(ge=1)] = None,
        pending_below_count: Annotated[int | None, Field(ge=1)] = None,
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
        """Delete prunable candidates after the client confirms the change."""
        state = sessions.state(ctx)
        settings = state.settings

        async def preview() -> tuple[str, str]:
            return await prune_candidates_preview(
                ctx, rejected, pending_older_than_days, pending_below_count
            )

        async def apply(revision: str) -> Any:
            async def prune(_graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                report = await prune_candidate_groups(
                    store,
                    rejected=rejected,
                    pending_older_than_days=pending_older_than_days,
                    pending_below_count=pending_below_count,
                    apply=True,
                )
                return report.model_dump(mode="json")

            return await confirmed_job(
                "prune_candidates",
                "pruning candidates",
                preview,
                revision,
                prune,
                document_keys=sorted(settings.scope),
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="prune_candidates",
            arguments={
                "rejected": rejected,
                "pending_older_than_days": pending_older_than_days,
                "pending_below_count": pending_below_count,
            },
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            deadline=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def convert_gate(
        ctx: Context[Any, Any],
        patch: dict[str, Any],
        confirmation_token: str | None = None,
    ) -> Any:
        """Preview candidate conversion and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="convert_candidates",
            arguments={"patch": patch},
            scope=settings.scope,
            preview=lambda: patch_preview(ctx, _parse_patch(patch)),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        annotations=_DESTRUCTIVE,
        description=(
            "Convert approved candidates under an applied patch, as a "
            "background job. Pass the patch returned by get_candidate_patch."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def convert_candidates(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(convert_gate)],
        patch: dict[str, Any],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
        """Convert approved candidates after the client confirms the patch."""
        state = sessions.state(ctx)
        settings = state.settings
        parsed = _parse_patch(patch)

        async def preview() -> tuple[str, str]:
            return await patch_preview(ctx, parsed)

        async def apply(revision: str) -> Any:
            async def convert(graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                result = await graph.convert_candidates(parsed)
                return result.model_dump(mode="json")

            return await confirmed_job(
                "convert_candidates",
                "converting candidates",
                preview,
                revision,
                convert,
                document_keys=sorted(settings.scope),
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="convert_candidates",
            arguments={"patch": patch},
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            deadline=settings.request_deadline_seconds,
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
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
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
            deadline=settings.request_deadline_seconds,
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
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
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
            deadline=settings.request_deadline_seconds,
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
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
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
            deadline=settings.request_deadline_seconds,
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
        annotations=_DESTRUCTIVE,
        description=(
            "Delete stored vectors whose graph nodes no longer exist, as a "
            "background job. The graph must use an external vector store."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def prune_vectors(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(prune_vectors_gate)],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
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
            deadline=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )

    async def schema_patch_gate(
        ctx: Context[Any, Any],
        patch: dict[str, Any],
        confirmation_token: str | None = None,
    ) -> Any:
        """Preview a schema patch and ask the client for consent."""
        state = sessions.state(ctx)
        settings = state.settings
        await require_writable(ctx)
        return await gate_confirmation(
            ctx,
            state=state,
            operation="apply_schema_patch",
            arguments={"patch": patch},
            scope=settings.scope,
            preview=lambda: patch_preview(ctx, _parse_patch(patch)),
            confirmation_token=confirmation_token,
        )

    @server.tool(
        annotations=_DESTRUCTIVE,
        description=(
            "Publish an approved schema patch and convert its candidates, as "
            "a background job. Pass the patch returned by get_candidate_patch."
            " Pause other graph writers until the job finishes; a change they "
            "make after the preview is not caught by the approval check."
        ),
    )
    async def apply_schema_patch(  # noqa: PLR0917
        ctx: Context[Any, Any],
        confirmation: Annotated[ConfirmationResult, Resolve(schema_patch_gate)],
        patch: dict[str, Any],
        confirmation_token: Annotated[str | None, Field(max_length=64)] = None,
    ) -> Annotated[CallToolResult, GraphDestructiveOutcome]:
        """Apply a schema patch after the client confirms it."""
        state = sessions.state(ctx)
        settings = state.settings
        parsed = _parse_patch(patch)

        async def preview() -> tuple[str, str]:
            return await patch_preview(ctx, parsed)

        async def apply(revision: str) -> Any:
            async def publish(graph: Graph, _handle: JobHandle) -> dict[str, Any]:
                result = await graph.apply_patch(parsed)
                return result.model_dump(mode="json")

            return await confirmed_job(
                "apply_schema_patch",
                "applying schema patch",
                preview,
                revision,
                publish,
                document_keys=sorted(settings.scope),
            )

        return await run_destructive(
            ctx,
            confirmation,
            state=state,
            operation="apply_schema_patch",
            arguments={"patch": patch},
            scope=settings.scope,
            preview=preview,
            confirmation_token=confirmation_token,
            deadline=settings.request_deadline_seconds,
            response_limit=settings.max_response_chars,
            apply=apply,
        )
