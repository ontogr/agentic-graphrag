"""Register the graph write tools: the first schema, and document add and update.

Every write runs as a background job. The tool checks the server's read-only
flag, the document scope, and the stored schema before the job starts.
"""

from typing import Annotated, Any, Literal

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field

from agrag.common.data_models.document import SourceFormat
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.mcp_job import McpJob
from agrag.loaders.common import build_prose_document, text_sections
from agrag.loaders.types import ReadOptions, SourceRef
from agrag.loaders.walk import normalize_inline_text
from agrag.mcp_server.graph_slot import NO_SCHEMA_MESSAGE, GraphSlot
from agrag.mcp_server.ingest_paths import read_ingest_file
from agrag.mcp_server.jobs import JobHandle, JobManager
from agrag.mcp_server.results import bounded_value
from agrag.mcp_server.settings import McpServerSettings
from agrag.schema.errors import SchemaLoadError
from agrag.schema.loader import load_schema


_WRITE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)
_PRESETS = Literal["default", "operations", "legal"]


def _load(schema: _PRESETS | dict[str, Any]) -> GraphSchema:
    """Load a shipped preset or an inline schema object without reading files."""
    if isinstance(schema, dict) and "extends" in schema:
        raise ToolError("external schema sources are not accepted")
    try:
        return load_schema(schema)
    except SchemaLoadError as error:
        raise ToolError(str(error)) from None


def register_graph_write_tools(  # noqa: PLR0915
    server: MCPServer,
    settings: McpServerSettings,
    slot: GraphSlot,
    jobs: JobManager,
) -> None:
    """Register the schema and document write tools.

    Args:
        server: MCP server that receives the tools.
        settings: Trusted read-only gate and scope.
        slot: The graph that writes go through.
        jobs: The manager that runs writes in the background.
    """

    async def check_document_write(document_key: str) -> None:
        if settings.read_only:
            raise ToolError("the server is read-only")
        if not settings.allows_document(document_key):
            raise ToolError("the document key is outside the configured scope")
        if not await slot.has_schema():
            raise ToolError(NO_SCHEMA_MESSAGE)

    async def start_add(kind: str, document_key: str, text: str) -> CallToolResult:
        options = ReadOptions()
        normalized, normalization = normalize_inline_text(text, options)
        document = build_prose_document(
            source=SourceRef(uri=document_key, extension=".txt"),
            text=normalized,
            encoding="utf-8",
            source_format=SourceFormat.TXT,
            loader_name="inline",
            opts=options,
            title=document_key,
            sections=text_sections(normalized),
        ).model_copy(
            update={
                "normalization": normalization,
                "document_key": document_key,
            }
        )

        async def add(handle: JobHandle) -> dict[str, Any]:
            await handle.progress("adding document")
            await slot.write(lambda graph: graph.add(documents=[document]))
            return {"document_key": document_key}

        job = await jobs.start(kind, add)
        return bounded_value(settings.max_response_chars, job)

    @server.tool(
        annotations=_WRITE,
        description=(
            "Publish the first schema of an empty graph, as a background job. "
            "Pass a shipped preset name or an inline schema object. The server "
            "scope must be '*', because the schema applies to every document. "
            "External schema sources are not accepted."
        ),
    )
    async def set_initial_schema(
        schema: _PRESETS | dict[str, Any],
    ) -> Annotated[CallToolResult, McpJob]:
        """Start a job that publishes the schema, when the graph has none."""
        if settings.read_only:
            raise ToolError("the server is read-only")
        if "*" not in settings.scope:
            raise ToolError("the server scope must be '*' to set the schema")
        if await slot.has_schema():
            raise ToolError("the graph already has a schema")
        graph_schema = _load(schema)

        async def publish(handle: JobHandle) -> dict[str, Any]:
            await handle.progress("publishing schema")
            await slot.install(graph_schema, expect_absent=True)
            return {"schema": graph_schema.name, "version": graph_schema.version}

        job = await jobs.start("set_initial_schema", publish)
        return bounded_value(settings.max_response_chars, job)

    @server.tool(
        annotations=_WRITE,
        description=(
            "Add one text document under a document key, as a background job. "
            "Read the job with get_job. Unchanged text is skipped."
        ),
    )
    async def add_document(
        document_key: Annotated[str, Field(min_length=1, max_length=1000)],
        text: Annotated[str, Field(min_length=1, max_length=1_000_000)],
    ) -> Annotated[CallToolResult, McpJob]:
        """Start a job that adds or changes one text document."""
        await check_document_write(document_key)
        return await start_add("add_document", document_key, text)

    @server.tool(
        annotations=_WRITE,
        description=(
            "Add one UTF-8 text file from the working directory or from a directory "
            "in MCP_INGEST_ROOTS, as a background job. Read the job with get_job. "
            "The document key is the file's resolved path."
        ),
    )
    async def add_file(
        path: Annotated[str, Field(min_length=1, max_length=4096)],
    ) -> Annotated[CallToolResult, McpJob]:
        """Start a job that adds the text of one file under a configured root."""
        if settings.read_only:
            raise ToolError("the server is read-only")
        document_key, text = read_ingest_file(settings, path)
        if not await slot.has_schema():
            raise ToolError(NO_SCHEMA_MESSAGE)
        return await start_add("add_file", document_key, text)

    @server.tool(
        annotations=_WRITE,
        description=(
            "Replace the text of one stored document, as a background job. "
            "Read the job with get_job. force re-stores text that is unchanged."
        ),
    )
    async def update_document(
        document_key: Annotated[str, Field(min_length=1, max_length=1000)],
        text: Annotated[str, Field(min_length=1, max_length=1_000_000)],
        force: bool = False,
    ) -> Annotated[CallToolResult, McpJob]:
        """Start a job that replaces the text of one stored document."""
        await check_document_write(document_key)

        async def update(handle: JobHandle) -> dict[str, Any]:
            await handle.progress("updating document")
            result = await slot.write(
                lambda graph: graph.update(document_key, text=text, force=force)
            )
            return {"document_key": document_key, "no_op": result.no_op}

        job = await jobs.start("update_document", update)
        return bounded_value(settings.max_response_chars, job)

    @server.tool(
        annotations=_WRITE,
        description=(
            "Add schema types and properties without removing or tightening "
            "what is stored, as a background job. Pass a shipped preset name "
            "or an inline schema object. The server scope must be '*'."
        ),
    )
    async def apply_schema_additions(
        schema: _PRESETS | dict[str, Any],
    ) -> Annotated[CallToolResult, McpJob]:
        """Start a job that installs a schema additively."""
        if settings.read_only:
            raise ToolError("the server is read-only")
        if "*" not in settings.scope:
            raise ToolError("the server scope must be '*' to change the schema")
        graph_schema = _load(schema)

        async def add_types(handle: JobHandle) -> dict[str, Any]:
            await handle.progress("adding schema types")
            await slot.install(graph_schema)
            return {"schema": graph_schema.name, "version": graph_schema.version}

        job = await jobs.start("apply_schema_additions", add_types)
        return bounded_value(settings.max_response_chars, job)

    @server.tool(
        annotations=_WRITE,
        description=(
            "Re-embed missing committed vectors, as a background job. The "
            "server scope must be '*' and the graph must use an external "
            "vector store. Read the job with get_job."
        ),
    )
    async def repair_vectors() -> Annotated[CallToolResult, McpJob]:
        """Start a job that restores missing vectors in every collection."""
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

        job = await jobs.start("repair_vectors", repair)
        return bounded_value(settings.max_response_chars, job)
