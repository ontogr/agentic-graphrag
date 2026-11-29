"""Publish an explicit schema for tests that seed a store outside ``Graph.open``."""

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.graphdb.base import GraphStore
from agrag.schema.stored import (
    read_stored_schema,
    stored_schema_fingerprint,
    write_stored_schema,
)


async def publish_fixture_schema(store: GraphStore, schema: GraphSchema) -> None:
    """Publish ``schema`` as the store's schema for the rest of a test.

    Tests that build a ``Graph`` directly or write raw nodes still declare the
    exact schema they use. A case can publish a new schema after seeding the
    same store with an earlier one.
    """
    stored = await read_stored_schema(store)
    await write_stored_schema(
        store,
        schema,
        expected_fingerprint=stored_schema_fingerprint(stored) if stored else None,
    )
