"""Integration tests for agent builds against real stores."""

import importlib.util
from collections.abc import AsyncGenerator, Sequence
from uuid import uuid4

import pytest

from agrag.agents.build import build_agent
from agrag.agents.settings import AgentLLMSettings
from agrag.chunking import Chunker
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.cypher.entities import validate_identifier
from agrag.embedding.base import Embedder
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.llm.client_config import LLMClientConfig
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import await_indexes, build_test_store
from tests.integration._schema_fixtures import publish_fixture_schema
from tests.integration.retrieval.evidence._corpus import (
    NoEntityExtractor,
    make_document,
)


neo4j_missing = importlib.util.find_spec("neo4j") is None
deepagents_missing = importlib.util.find_spec("deepagents") is None


class _EmptyRunAgent:
    """Agent stand-in that returns an empty run without calling a model."""

    async def ainvoke(self, payload: dict, config: dict | None = None) -> dict:
        """Return an empty result for one agent run."""
        del payload, config
        return {"messages": []}


class _KeywordEmbedder(Embedder):
    """Embedder that separates texts by their first keyword.

    Two keyword dimensions, one per keyword, padded to four to match
    the vector indexes the fixtures create, so texts containing
    different keywords land far apart and no two fixtures tie in
    similarity. The all-equal vectors a fixed embedder produces make
    every candidate equally near the query, leaving the returned order
    to the backend. A text with no keyword gets a neutral uniform
    vector, since Neo4j rejects an all-zero query vector.
    """

    model = "keyword"
    _KEYWORDS = ("alice", "acme")

    async def dimensions(self) -> int:
        """Return 4 dimensions."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one padded keyword vector per text over the keywords."""
        vectors = []
        for text in texts:
            lowered = text.lower()
            keyword = [0.0, 0.0]
            for index, word in enumerate(self._KEYWORDS):
                if word in lowered:
                    keyword[index] = 1.0
            if not any(keyword):
                keyword = [0.5, 0.5]
            vectors.append([*keyword, 0.0, 0.0])
        return vectors


@pytest.mark.integration
@pytest.mark.enable_socket
class TestAgentBuildIntegration:
    """Agent build with real stores and mocked LLM."""

    @pytest.fixture(autouse=True)
    async def setup_engine(self) -> AsyncGenerator[None, None]:
        """Set up a graph store and isolated labels for this test."""
        self.store = build_test_store()
        await self.store.connect()
        self.label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        self.other_label = validate_identifier(f"Organization_{uuid4().hex[:8]}")
        self.schema = GraphSchema(
            name="agent-schema",
            version="1",
            entities=[
                EntityType(label=self.label, description="A person."),
                EntityType(label=self.other_label, description="An organization."),
            ],
            relations=[
                RelationType(
                    label="WORKS_FOR",
                    description="A person works for an organization.",
                    patterns=[(self.label, self.other_label)],
                )
            ],
        )
        await publish_fixture_schema(self.store, self.schema)
        self.embedder = _KeywordEmbedder()
        await Graph.open(
            schema=self.schema,
            graph_store=self.store,
            embedder=self.embedder,
            extractor=NoEntityExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
        )
        self.document_one = f"agent-integration-one-{uuid4().hex[:8]}"
        self.document_two = f"agent-integration-two-{uuid4().hex[:8]}"
        yield
        for label in (self.label, self.other_label):
            await self.store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
        await self.store.close()

    async def _seed_chunk(self, text: str) -> None:
        """Add a document holding the text, as ingestion would write it."""
        graph = await Graph.open(
            schema=self.schema,
            graph_store=self.store,
            embedder=self.embedder,
            extractor=NoEntityExtractor(),
            # The tests seed their own entities, so no configured LLM may add them.
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(size=2000),
        )
        await graph.add(documents=[make_document(self.document_one, text)])
        await await_indexes(self.store)

    @pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
    @pytest.mark.skipif(deepagents_missing, reason="deepagents not installed")
    async def test_model_receives_the_declared_types(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The run prompt lists every declared entity and relation type."""
        await self._seed_chunk("Alice works at Acme.")
        captured: dict[str, str] = {}

        def build_recording_agent(**kwargs: object) -> _EmptyRunAgent:
            """Capture the agent's system prompt and return a fake agent."""
            captured["system_prompt"] = str(kwargs["system_prompt"])
            return _EmptyRunAgent()

        monkeypatch.setattr("deepagents.create_deep_agent", build_recording_agent)
        settings = AgentLLMSettings(
            clients=[
                LLMClientConfig(
                    name="agent",
                    provider="openai-generic",
                    model="unused-model",
                    api_key="unused-key",
                    base_url="http://127.0.0.1:9/v1",
                )
            ]
        )
        agent = build_agent(
            graph_store=self.store,
            embedder=self.embedder,
            scope=frozenset({self.document_one, self.document_two}),
            project_id="agent-integration",
            agent_id="integration-agent",
            llm_settings=settings,
        )

        await agent.ainvoke(
            {
                "task_name": f"declared-types-{uuid4().hex[:8]}",
                "question": "Name the declared types.",
            }
        )

        for name in (self.label, self.other_label, "WORKS_FOR"):
            assert name in captured["system_prompt"]
