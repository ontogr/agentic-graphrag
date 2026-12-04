"""Fixtures for executing the Python blocks in the docs pages."""

import asyncio
import os
import tempfile

import pytest
import sentence_transformers  # noqa: F401
import torch  # noqa: F401

# Each doc block runs in a forked child. Importing the heavy libraries here lets every
# child inherit them, instead of loading them again.
import agrag.embedding  # noqa: F401
import agrag.ingestion  # noqa: F401
from agrag.graphdb import build_graph_store
from agrag.ingestion.extract import ExtractionLLMSettings


RESET_GUARD = "DOCS_TEST_ALLOW_NEO4J_RESET"

# Relate blocks share one throwaway graph directory instead of the repository's own
# .agrag folder. It is set at import, so every forked block inherits it.
os.environ.setdefault("RELATE_GRAPH_DIR", tempfile.mkdtemp(prefix="agrag-docs-"))


def _escape(name: str) -> str:
    """Quote a schema object name for use in a Cypher statement."""
    return name.replace("`", "``")


async def _reset_neo4j() -> None:
    """Remove all graph data and user-defined schema objects from Neo4j.

    The built-in token lookup indexes stay, because every Neo4j database has them.
    """
    graph_store = build_graph_store("neo4j")
    await graph_store.connect()
    try:
        await graph_store.execute_write("MATCH (n) DETACH DELETE n")
        constraints = await graph_store.execute_read(
            "SHOW CONSTRAINTS YIELD name RETURN name"
        )
        for row in constraints:
            await graph_store.execute_write(
                f"DROP CONSTRAINT `{_escape(row['name'])}` IF EXISTS"
            )
        indexes = await graph_store.execute_read(
            "SHOW INDEXES YIELD name, type, owningConstraint "
            "WHERE owningConstraint IS NULL AND type <> 'LOOKUP' RETURN name"
        )
        for row in indexes:
            await graph_store.execute_write(
                f"DROP INDEX `{_escape(row['name'])}` IF EXISTS"
            )
    finally:
        await graph_store.close()


async def _delete_stored_schema() -> None:
    """Remove the stored schema record, leaving every other node in place."""
    graph_store = build_graph_store("neo4j")
    await graph_store.connect()
    try:
        await graph_store.execute_write("MATCH (node:StoredSchema) DETACH DELETE node")
    finally:
        await graph_store.close()


@pytest.fixture(autouse=True)
def prepare_snippet(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Keep extraction offline and drop the stored schema before graph setup.

    Blocks share one Neo4j database, and each block that calls ``Graph.open``
    brings its own schema. Only the StoredSchema node is removed, so later blocks
    still read the data and the schema that an earlier block wrote. The removal
    runs only when DOCS_TEST_ALLOW_NEO4J_RESET=1 and NEO4J_URI is set.
    """
    for name in os.environ.copy():
        if name.startswith(("EXTRACTION_LLM_", "LLM_", "OPENAI_")):
            monkeypatch.delenv(name)
    model_config = ExtractionLLMSettings.model_config.copy()
    model_config["env_file"] = None
    monkeypatch.setattr(ExtractionLLMSettings, "model_config", model_config)

    from pytest_markdown_docs.plugin import (  # noqa: PLC0415
        MarkdownInlinePythonItem,
    )

    item = request.node
    if not isinstance(item, MarkdownInlinePythonItem):
        return
    if "Graph.open(" not in item.code:
        return
    if os.environ.get(RESET_GUARD) != "1" or "NEO4J_URI" not in os.environ:
        return
    asyncio.run(_delete_stored_schema())


@pytest.fixture
def clean_neo4j() -> None:
    """Give a doc block an empty Neo4j database with no custom schema.

    The fixture refuses to run unless DOCS_TEST_ALLOW_NEO4J_RESET=1, so a docs
    test run never wipes a database by accident. The reset runs before the block
    only. A guide can then read, in a later block, what an earlier block wrote.
    """
    if os.environ.get(RESET_GUARD) != "1":
        pytest.fail(
            f"This block deletes every node in the database at NEO4J_URI. "
            f"Set {RESET_GUARD}=1 to confirm that it is a throwaway database."
        )
    asyncio.run(_reset_neo4j())
