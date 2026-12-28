"""Integration tests for the search that finds persisted candidates for a mention.

Adding a document searches for similar entities of the same label. A pair of
names that are alike but not equal is asked as a question about similar names,
so these tests use "Mara Voss" and "Mara Vos". Each entity carries a
description, so its stored embedding text is never the bare name. The search
is then the only call that embeds a bare name.
"""

from collections.abc import Sequence
from uuid import uuid4

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import PendingWorkItem, PendingWorkKind
from agrag.common.data_models.extraction import ExtractedEntity, ExtractionResult
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    PropertySpec,
)
from agrag.cypher.entities import validate_identifier
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.loaders.types import ErrorPolicy
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import isolated_test_store
from tests.integration.ingestion._name_answers import SIMILAR_PREFIX, card_names
from tests.integration.ingestion.test_schema_change_update import _document


_VOSS = "Mara Voss"
_VOS = "Mara Vos"


class _FlakyNameEmbedder(Embedder):
    """Gives every text one vector and fails once on the bare name ``fail_name``."""

    model = "flaky-name"

    def __init__(self) -> None:
        """Start without a failure; the test arms it."""
        self.fail_name: str | None = None

    async def dimensions(self) -> int:
        """Return the fake embedding dimension."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return the same vector for every text, or fail once on the name."""
        if self.fail_name is not None and list(texts) == [self.fail_name]:
            self.fail_name = None
            raise RuntimeError("embedder unavailable")
        return [[1.0] + [0.0] * (FAKE_EMBEDDING_DIMENSIONS - 1) for _ in texts]


class _NameExtractor(Extractor):
    """Mentions each name whose keyword is in the chunk, with a description."""

    def __init__(self, label: str) -> None:
        """Remember the label of the mentions."""
        self._label = label

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Mention the names of the keywords found in the chunk."""
        mentions = {
            "k0": (_VOSS, "keeps the harbor books"),
            "k1": (_VOS, "audits the mill"),
        }
        return ExtractionResult(
            entities=[
                ExtractedEntity(
                    chunk_id=chunk.id,  # type: ignore[arg-type]
                    label=self._label,
                    text=name,
                    char_start=0,
                    char_end=len(name),
                    properties={"description": description},
                )
                for keyword, (name, description) in mentions.items()
                if keyword in chunk.text
            ],
            relations=[],
            extractor_name="names",
        )


def _schema(label: str) -> GraphSchema:
    """Return a schema with one person label that has a description."""
    return GraphSchema(
        name="candidate-search",
        version="1",
        entities=[
            EntityType(
                label=label,
                description="A person.",
                properties={"description": PropertySpec(type="string")},
            )
        ],
        relations=[],
    )


async def _open(store: GraphStore, label: str, embedder: Embedder) -> Graph:
    """Open a client-mode graph, which runs the matching that is still due."""
    return await Graph.open(
        schema=_schema(label),
        graph_store=store,
        embedder=embedder,
        extractor=_NameExtractor(label),
        extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
    )


async def _similar_question(graph: Graph) -> PendingWorkItem:
    """Return the one pending question about similar names."""
    batch = await graph.list_pending_work(PendingWorkKind.MATCH_VERIFICATION, limit=50)
    (item,) = [item for item in batch.items if item.item_id.startswith(SIMILAR_PREFIX)]
    return item


class TestCandidateSearch:
    """A mention is compared with persisted entities of other documents."""

    async def test_candidate_from_another_document_gets_no_passage(self) -> None:
        """An entity of document A is not mentioned in a passage of document B."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, _FlakyNameEmbedder())
            await graph.add(
                documents=[_document("cand-a", "k0 keeps the harbor books.")]
            )
            await graph.add(documents=[_document("cand-b", "k1 audits the mill.")])

            item = await _similar_question(graph)
            assert card_names(item) == {
                _VOSS,
                _VOS,
            }

            rows = await store.execute_read(
                f"MATCH (d:Document)-[:HAS_PART]->(:Chunk)-[:MENTIONED_IN]->"
                f"(e:{label}) RETURN e.id AS entity, d.document_key AS document",
                {},
            )
            documents_of: dict[str, set[str]] = {}
            for row in rows:
                documents_of.setdefault(str(row["entity"]), set()).add(
                    str(row["document"])
                )
            assert sorted(sorted(docs) for docs in documents_of.values()) == [
                ["cand-a"],
                ["cand-b"],
            ]

    async def test_failed_candidate_search_is_retried(self) -> None:
        """A failed search keeps the passage; opening the graph searches again."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            embedder = _FlakyNameEmbedder()
            graph = await _open(store, label, embedder)
            await graph.add(
                documents=[_document("retry-a", "k0 keeps the harbor books.")]
            )

            embedder.fail_name = _VOS
            result = await graph.add(
                documents=[_document("retry-b", "k1 audits the mill.")],
                error_policy=ErrorPolicy.SKIP,
            )

            assert [failure.error_message for failure in result.storage.failures] == [
                "embedder unavailable"
            ]
            committed = await store.execute_read(
                f"MATCH (d:Document {{document_key: 'retry-b'}})-[:HAS_PART]->"
                f"(:Chunk)-[:MENTIONED_IN]->(e:{label}) RETURN e.name AS name",
                {},
            )
            assert committed == [{"name": _VOS}]

            reopened = await _open(store, label, embedder)
            item = await _similar_question(reopened)
            assert card_names(item) == {
                _VOSS,
                _VOS,
            }
