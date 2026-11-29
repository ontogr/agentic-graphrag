"""Integration tests for first-only graph bootstrap and failed opens.

The MCP server publishes the first schema in a background job. The open at
that boundary must compare the expected state, and a failed open must leave a
store that other server tools still share.
"""

from unittest.mock import patch

import pytest

from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.schema.errors import StaleSchemaError
from agrag.schema.stored import read_stored_schema
from tests.integration._backend import isolated_test_store
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    NoEntityExtractor,
)


class TestGraphBootstrap:
    """Bootstrapping compares the expected schema and keeps shared stores open."""

    async def test_first_only_open_refuses_an_existing_schema(self) -> None:
        """An open that expects no schema fails when one was published first."""
        async with isolated_test_store() as (store, _):
            first = await Graph.open(
                schema="default",
                graph_store=store,
                embedder=BagOfWordsEmbedder(),
                extractor=NoEntityExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )
            assert first is not None
            assert await read_stored_schema(store) is not None
            with pytest.raises(StaleSchemaError):
                await Graph.open(
                    schema="default",
                    graph_store=store,
                    embedder=BagOfWordsEmbedder(),
                    extractor=NoEntityExtractor(),
                    extraction_settings=ExtractionSettings(mode="gliner"),
                    expect_absent=True,
                    close_stores_on_error=False,
                )

    async def test_failed_open_keeps_a_shared_store_usable(self) -> None:
        """A failed open leaves the shared store connected when closing is off."""
        async with isolated_test_store() as (store, _):
            with (
                patch.object(
                    store, "setup_constraints", side_effect=RuntimeError("boom")
                ),
                pytest.raises(RuntimeError, match="boom"),
            ):
                await Graph.open(
                    schema="default",
                    graph_store=store,
                    embedder=BagOfWordsEmbedder(),
                    extractor=NoEntityExtractor(),
                    extraction_settings=ExtractionSettings(mode="gliner"),
                    close_stores_on_error=False,
                )
            assert await read_stored_schema(store) is None
