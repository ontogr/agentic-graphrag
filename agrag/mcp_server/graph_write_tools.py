"""Register the graph write tools: the first schema, and document add and update.

Every write runs as a background job. The tool checks the server's read-only
flag, the document scope, and the stored schema before the job starts.
"""

import asyncio
from functools import partial
from pathlib import PurePath
from typing import Annotated, Any

from mcp.server import MCPServer
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from agrag.common.data_models.document import Document, SourceFormat
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.mcp_job import McpJobReply
from agrag.common.data_models.mcp_waiting_work import (
    McpAddSnapshot,
    McpFileSnapshot,
    McpSchemaAddition,
    McpWaitingWork,
)
from agrag.common.data_models.presets import ShippedSchemaName
from agrag.loaders import registry
from agrag.loaders.common import build_prose_document, source_title, text_sections
from agrag.loaders.docling import DoclingLoader, DoclingPdfLoader
from agrag.loaders.errors import MissingExtraError
from agrag.loaders.types import ReadOptions, SourceRef
from agrag.loaders.walk import normalize_inline_text
from agrag.mcp_server.conversion import check_unpacked_size, convert_document
from agrag.mcp_server.graph_slot import NO_SCHEMA_MESSAGE, GraphSlot
from agrag.mcp_server.ingest_paths import read_ingest_file
from agrag.mcp_server.jobs import JobHandle, JobManager
from agrag.mcp_server.results import bounded_value
from agrag.mcp_server.sessions import MCP_SESSION_HEADER, SessionRegistry
from agrag.schema.errors import SchemaLoadError
from agrag.schema.loader import load_schema


# Other files are read as plain text, so a record file stays one document.
_DOCLING_EXTENSIONS = DoclingLoader.extensions | DoclingPdfLoader.extensions
_ZIP_EXTENSIONS = frozenset({".docx", ".pptx", ".xlsx"})


def _file_source(document_key: str, data: bytes) -> SourceRef:
    """Describe a file for the loader registry."""
    return SourceRef(
        uri=document_key,
        extension=PurePath(document_key).suffix.lower(),
        byte_size=len(data),
    )


_WRITE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)


def _load(schema: ShippedSchemaName | dict[str, Any]) -> GraphSchema:
    """Load a shipped preset or an inline schema object without reading files."""
    if isinstance(schema, dict) and "extends" in schema:
        raise ToolError("external schema sources are not accepted")
    try:
        return load_schema(schema)
    except SchemaLoadError as error:
        raise ToolError(str(error)) from None


async def execute_graph_write(
    slot: GraphSlot, work: McpWaitingWork, handle: JobHandle
) -> dict[str, Any]:
    """Run a schema addition or document add from its saved inputs."""
    operation = work.operation
    if isinstance(operation, McpSchemaAddition):
        await handle.progress("adding schema types")
        schema = operation.graph_schema
        await slot.install(schema)
        return {"schema": schema.name, "version": schema.version}

    document_key = operation.document_key
    if isinstance(operation, McpFileSnapshot) and (
        (source := _file_source(document_key, operation.data)).extension
        in _DOCLING_EXTENSIONS
    ):
        await handle.progress("reading file")
        document = await convert_document(source, operation.data)
    else:
        text = (
            operation.data.decode("utf-8")
            if isinstance(operation, McpFileSnapshot)
            else operation.text
        )
        options = ReadOptions()
        normalized, normalization = normalize_inline_text(text, options)
        source = SourceRef(
            uri=(
                document_key
                if isinstance(operation, McpFileSnapshot)
                else f"inline://{document_key}"
            ),
            extension=".txt",
        )
        document = build_prose_document(
            source=source,
            text=normalized,
            encoding="utf-8",
            source_format=SourceFormat.TXT,
            loader_name="inline",
            read_options=options,
            title=(
                source_title(source)
                if isinstance(operation, McpFileSnapshot)
                else document_key
            ),
            sections=text_sections(normalized),
        ).model_copy(
            update={
                "normalization": normalization,
                "id": Document.node_id_for(document_key=document_key),
                "document_key": document_key,
            }
        )
    # Publish only after the source is read, so a failed or cancelled read
    # leaves no schema behind.
    await handle.progress("adding document")
    stored = await slot.ensure_schema(load_schema("default"))
    result = await slot.write(lambda graph: graph.add(documents=[document]))
    return {
        "document_key": document_key,
        "schema": stored.name,
        "version": stored.version,
        "report": result.report.model_dump(mode="json"),
    }


def register_graph_write_tools(  # noqa: PLR0915
    server: MCPServer,
    sessions: SessionRegistry,
    slot: GraphSlot,
    jobs: JobManager,
) -> None:
    """Register the schema and document write tools.

    Args:
        server: MCP server that receives the tools.
        sessions: Per-session read-only gate, scope and working directory.
        slot: The graph that writes go through.
        jobs: The manager that runs writes in the background.
    """

    def check_document_write(ctx: Context[Any, Any], document_key: str) -> None:
        """Check the caller's permission to write the document."""
        settings = sessions.state(ctx).settings
        if settings.read_only:
            raise ToolError("the server is read-only")
        if not settings.allows_document(document_key):
            raise ToolError("the document key is outside the configured scope")

    async def start_or_queue(
        ctx: Context[Any, Any],
        operation: McpAddSnapshot | McpFileSnapshot | McpSchemaAddition,
    ) -> CallToolResult:
        """Start a write now or save its inputs while the model is preparing."""
        settings = sessions.state(ctx).settings
        scope = sorted(settings.scope)
        if isinstance(operation, McpSchemaAddition):
            keys = scope
        else:
            keys = [operation.document_key]
        work = McpWaitingWork(
            operation=operation,
            scope=scope,
            project_id=settings.project_id,
            agent_id=settings.agent_id,
            session_id=(ctx.headers or {}).get(MCP_SESSION_HEADER),
        )
        job = await jobs.start(
            operation.kind,
            partial(execute_graph_write, slot, work),
            document_keys=keys,
            waiting=work,
        )
        return bounded_value(settings.max_response_chars, await jobs.reply(job))

    @server.tool(
        name="agrag_add_document",
        annotations=_WRITE,
        description=(
            "Add one text document under a document key, as a background job. "
            "Read the job with agrag_get_job. Unchanged text is skipped. On a graph "
            "with no schema, the job publishes the default schema first, and its "
            "result names the schema used. The finished job's result carries "
            "report, with the entities and relations saved and removed, removed "
            "counts by reason, and the most common removed labels. In the "
            "default llm extraction mode nothing is extracted when a document "
            "is added, so the counts are zero until extraction work is submitted."
        ),
    )
    async def add_document(
        ctx: Context[Any, Any],
        document_key: Annotated[str, Field(min_length=1, max_length=1000)],
        text: Annotated[str, Field(min_length=1, max_length=1_000_000)],
    ) -> Annotated[CallToolResult, McpJobReply]:
        """Start a job that adds or changes one text document."""
        check_document_write(ctx, document_key)
        return await start_or_queue(
            ctx,
            McpAddSnapshot(document_key=document_key, text=text),
        )

    @server.tool(
        name="agrag_add_file",
        annotations=_WRITE,
        description=(
            "Add one file from the working directory or from a directory in "
            "MCP_INGEST_ROOTS, as a background job. Read the job with agrag_get_job. "
            "Markdown, HTML, AsciiDoc, DOCX, PPTX and XLSX files keep their "
            "headings and tables. PDF and image files need the docling extra. "
            "Every other file must be UTF-8 text. "
            "The document key is the file's resolved path. On a graph with no "
            "schema, the job publishes the default schema first, and its result "
            "names the schema used. The finished job's result carries report, "
            "with the entities and relations saved and removed, removed counts "
            "by reason, and the most common removed labels. In the default llm "
            "extraction mode nothing is extracted when a document is added, so "
            "the counts are zero until extraction work is submitted."
        ),
    )
    async def add_file(
        ctx: Context[Any, Any],
        path: Annotated[str, Field(min_length=1, max_length=4096)],
    ) -> Annotated[CallToolResult, McpJobReply]:
        """Start a job that adds one file under a configured root."""
        state = sessions.state(ctx)
        settings = state.settings
        if settings.read_only:
            raise ToolError("the server is read-only")
        document_key, data = await asyncio.to_thread(
            read_ingest_file, settings, path, cwd=state.cwd
        )
        source = _file_source(document_key, data)
        if source.extension in _DOCLING_EXTENSIONS:
            try:
                registry.for_source(source)
            except MissingExtraError as error:
                raise ToolError(str(error)) from None
            if source.extension in _ZIP_EXTENSIONS:
                check_unpacked_size(data)
        else:
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                raise ToolError("the file is not UTF-8 text") from None
        return await start_or_queue(
            ctx, McpFileSnapshot(document_key=document_key, data=data)
        )

    @server.tool(
        name="agrag_update_document",
        annotations=_WRITE,
        description=(
            "Replace the text of one stored document, as a background job. "
            "Read the job with agrag_get_job. force re-stores text that is unchanged. "
            "When the update changed the graph, the finished job's result "
            "carries report, with the entities and relations saved and removed, "
            "removed counts by reason, and the most common removed labels."
        ),
    )
    async def update_document(
        ctx: Context[Any, Any],
        document_key: Annotated[str, Field(min_length=1, max_length=1000)],
        text: Annotated[str, Field(min_length=1, max_length=1_000_000)],
        force: bool = False,
    ) -> Annotated[CallToolResult, McpJobReply]:
        """Start a job that replaces the text of one stored document."""
        state = sessions.state(ctx)
        settings = state.settings
        check_document_write(ctx, document_key)
        await jobs.reject_waiting_document(document_key)
        if not await slot.has_schema():
            raise ToolError(NO_SCHEMA_MESSAGE)

        async def update(handle: JobHandle) -> dict[str, Any]:
            await handle.progress("updating document")
            result = await slot.write(
                lambda graph: graph.update(document_key, text=text, force=force)
            )
            summary: dict[str, Any] = {
                "document_key": document_key,
                "no_op": result.no_op,
            }
            if result.add_result is not None:
                summary["report"] = result.add_result.report.model_dump(mode="json")
            return summary

        job = await jobs.start("update_document", update, document_keys=[document_key])
        return bounded_value(settings.max_response_chars, await jobs.reply(job))

    @server.tool(
        name="agrag_apply_schema_additions",
        annotations=_WRITE,
        description=(
            "Add schema types and properties without removing or tightening "
            "what is stored, as a background job. On an empty graph it publishes "
            "the first schema. Call it before the first add to use a schema other "
            "than the default. Pass a shipped schema name or an inline schema "
            "object. The server scope must be '*'."
        ),
    )
    async def apply_schema_additions(
        ctx: Context[Any, Any],
        schema: ShippedSchemaName | dict[str, Any],
    ) -> Annotated[CallToolResult, McpJobReply]:
        """Start a job that installs a schema additively."""
        state = sessions.state(ctx)
        settings = state.settings
        if settings.read_only:
            raise ToolError("the server is read-only")
        if "*" not in settings.scope:
            raise ToolError("the server scope must be '*' to change the schema")
        return await start_or_queue(ctx, McpSchemaAddition(graph_schema=_load(schema)))

    @server.tool(
        name="agrag_repair_vectors",
        annotations=_WRITE,
        description=(
            "Re-embed missing committed vectors, as a background job. The "
            "server scope must be '*' and the graph must use an external "
            "vector store. Read the job with agrag_get_job."
        ),
    )
    async def repair_vectors(
        ctx: Context[Any, Any],
    ) -> Annotated[CallToolResult, McpJobReply]:
        """Start a job that restores missing vectors in every collection."""
        state = sessions.state(ctx)
        settings = state.settings
        if settings.read_only:
            raise ToolError("the server is read-only")
        if "*" not in settings.scope:
            raise ToolError("the server scope must be '*' to repair vectors")
        if not await slot.has_schema():
            raise ToolError(NO_SCHEMA_MESSAGE)

        async def repair(handle: JobHandle) -> dict[str, Any]:
            await handle.progress("repairing vectors")
            result = await slot.write(lambda graph: graph.repair_vectors())
            return result.model_dump(mode="json")

        job = await jobs.start(
            "repair_vectors", repair, document_keys=sorted(settings.scope)
        )
        return bounded_value(settings.max_response_chars, await jobs.reply(job))
