"""Publish an explicit schema for tests that seed a store outside ``Graph.open``."""

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.schema_fingerprint import schema_fingerprint
from agrag.graphdb.base import GraphStore
from agrag.schema.stored import read_stored_schema, write_stored_schema


async def publish_fixture_schema(store: GraphStore, schema: GraphSchema) -> None:
    """Publish ``schema`` as the store's schema for the rest of a test.

    Tests that build a ``Graph`` directly or write raw nodes still declare the
    exact schema they use. The expected fingerprint comes from the store, which
    may already hold a schema left by another test in a shared database.
    """
    stored = await read_stored_schema(store)
    await write_stored_schema(
        store,
        schema,
        expected_fingerprint=schema_fingerprint(stored) if stored else None,
    )
