"""Integration tests for listing current documents from a graph."""

from uuid import uuid4

from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import isolated_test_store
from tests.integration.retrieval.evidence._corpus import (
    BagOfWordsEmbedder,
    NoEntityExtractor,
    make_document,
)


class TestGraphListDocuments:
    """The document list holds each current key once and reflects no-op updates."""

    async def test_lists_each_current_document_once(self) -> None:
        """An empty graph lists nothing, and unchanged text is not listed twice."""
        async with isolated_test_store() as (store, _):
            graph = await Graph.open(
                schema="default",
                graph_store=store,
                embedder=BagOfWordsEmbedder(),
                extractor=NoEntityExtractor(),
                extraction_settings=ExtractionSettings(mode="gliner"),
            )
            try:
                assert await graph.list_documents() == []

                keys = [
                    f"docs://{uuid4().hex}/one.txt",
                    f"docs://{uuid4().hex}/two.txt",
                ]
                await graph.add(documents=[make_document(keys[0], "First text")])
                await graph.add(documents=[make_document(keys[1], "Second text")])
                await graph.add(documents=[make_document(keys[0], "First text")])

                listed = await graph.list_documents()
                assert sorted(item.document_key for item in listed) == sorted(keys)
                assert all(item.activation_sequence >= 1 for item in listed)
            finally:
                await store.close()
