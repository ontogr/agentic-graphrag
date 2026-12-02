"""Inputs saved while an MCP job waits for the embedding model."""

from typing import Annotated, Literal

from pydantic import BaseModel, Field

from agrag.common.data_models.graph_schema import GraphSchema


class McpAddSnapshot(BaseModel):
    """The checked source of an add, independent of the client's files."""

    kind: Literal["add_file", "add_document"]
    document_key: str
    text: str


class McpSchemaAddition(BaseModel):
    """The resolved schema to install when the model is ready."""

    kind: Literal["apply_schema_additions"] = "apply_schema_additions"
    graph_schema: GraphSchema


class McpWaitingWork(BaseModel):
    """Work and the session identity that authorized it."""

    operation: Annotated[
        McpAddSnapshot | McpSchemaAddition, Field(discriminator="kind")
    ]
    scope: list[str]
    project_id: str
    agent_id: str
    session_id: str | None
