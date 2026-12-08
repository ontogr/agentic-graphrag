"""Inputs saved while an MCP job waits for the embedding model."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from agrag.common.data_models.graph_schema import GraphSchema


class McpAddSnapshot(BaseModel):
    """The checked text of an add."""

    kind: Literal["add_document"] = "add_document"
    document_key: str
    text: str


class McpFileSnapshot(BaseModel):
    """The checked bytes of a file, independent of the client's files."""

    model_config = ConfigDict(ser_json_bytes="base64", val_json_bytes="base64")

    kind: Literal["add_file"] = "add_file"
    document_key: str
    data: bytes


class McpSchemaAddition(BaseModel):
    """The resolved schema to install when the model is ready."""

    kind: Literal["apply_schema_additions"] = "apply_schema_additions"
    graph_schema: GraphSchema


class McpWaitingWork(BaseModel):
    """Work and the session identity that authorized it."""

    # A validation error reaches other sessions, so it must not quote the document.
    model_config = ConfigDict(hide_input_in_errors=True)

    operation: Annotated[
        McpAddSnapshot | McpFileSnapshot | McpSchemaAddition,
        Field(discriminator="kind"),
    ]
    scope: list[str]
    project_id: str
    agent_id: str
    session_id: str | None
