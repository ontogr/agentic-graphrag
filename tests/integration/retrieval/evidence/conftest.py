"""Fixtures for the evidence integration tests.

Each test seeds the authored corpus in its isolated store.
"""

from collections.abc import AsyncGenerator
from dataclasses import dataclass
from uuid import uuid4

import pytest

from agrag.chunking import Chunker
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import await_indexes, isolated_test_store
from tests.integration.retrieval.evidence._corpus import (
    HARBOR_TEXT,
    KEEP_TEXT,
    VIBER_TEXT,
    BagOfWordsEmbedder,
    NoEntityExtractor,
    make_document,
)
from tests.integration.retrieval.evidence._scripted import open_mill


# Small chunks keep the authored documents to several chunks each.
_CHUNK_SIZE = 60


@dataclass
class EvidenceEnv:
    """A graph loaded with the authored corpus for one test.

    Attributes:
        run: The per-test id that every document key carries.
        store: The connected graph store, shared with the test.
        graph: The graph that wrote the corpus.
        server_environment: Variables that point a server subprocess at the
            same data as ``store``.
    """

    run: str
    store: GraphStore
    graph: Graph
    server_environment: dict[str, str]

    def key(self, name: str) -> str:
        """Return the document key for a short document name."""
        return f"evidence://{self.run}/{name}"

    @property
    def keep(self) -> str:
        """Return the key of the Keep privacy notice."""
        return self.key("keep")

    @property
    def viber(self) -> str:
        """Return the key of the Viber distractor notice."""
        return self.key("viber")

    @property
    def harbor(self) -> str:
        """Return the key of the long lighthouse log."""
        return self.key("harbor")


@pytest.fixture
async def evidence_env() -> AsyncGenerator[EvidenceEnv, None]:
    """Open a graph, add the authored corpus, and wait for the indexes."""
    run = uuid4().hex[:8]
    schema = GraphSchema(name="evidence", version="1", entities=[], relations=[])
    async with isolated_test_store() as (store, server_environment):
        graph = await Graph.open(
            schema=schema,
            graph_store=store,
            embedder=BagOfWordsEmbedder(),
            extractor=NoEntityExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(size=_CHUNK_SIZE),
        )
        env = EvidenceEnv(
            run=run,
            store=store,
            graph=graph,
            server_environment=server_environment,
        )
        await await_indexes(store)
        await graph.add(
            documents=[
                make_document(env.keep, KEEP_TEXT),
                make_document(env.viber, VIBER_TEXT),
                make_document(env.harbor, HARBOR_TEXT),
            ]
        )
        yield env


@pytest.fixture
async def mill() -> AsyncGenerator[tuple[GraphStore, Graph], None]:
    """Give a store that holds the mill documents, and the graph that wrote them."""
    async with isolated_test_store() as (real, _):
        yield real, await open_mill(real)
