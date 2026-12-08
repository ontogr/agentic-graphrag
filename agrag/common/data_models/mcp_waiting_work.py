"""Inputs saved while an MCP job waits for the embedding model."""

from base64 import b64encode
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_serializer

from agrag.common.data_models.graph_schema import GraphSchema


class McpAddSnapshot(BaseModel):
    """The checked text of an add."""

    kind: Literal["add_document"] = "add_document"
    document_key: str
    text: str


class McpFileSnapshot(BaseModel):
    """The checked bytes of a file, independent of the client's files."""

    model_config = ConfigDict(val_json_bytes="base64")

    kind: Literal["add_file"] = "add_file"
    document_key: str
    data: bytes

    @field_serializer("data", when_used="json")
    def _encode_data(self, data: bytes) -> str:
        """Encode the bytes, which need not be text, for the saved job."""
        return b64encode(data).decode("ascii")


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
