"""Tests for Graph.reevaluate input checks."""

from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest

from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings


class TestGraphReevaluate:
    """Graph.reevaluate refuses ids it cannot find."""

    async def test_raises_for_unknown_id(self) -> None:
        """An id with no stored entity raises ValueError."""
        store = AsyncMock()
        store.execute_read.return_value = []
        graph = Graph(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=AsyncMock(),
            extractor=MagicMock(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )

        with pytest.raises(ValueError, match="Unknown entity"):
            await graph.reevaluate([uuid4()])
