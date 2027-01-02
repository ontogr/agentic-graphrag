"""Integration tests for the questions that the server's own model answers."""

from collections.abc import Sequence
from uuid import uuid4

import pytest

from agrag.common.data_models.client_work import PendingWorkItem, PendingWorkKind
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.cypher.entities import validate_identifier
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import isolated_test_store
from tests.integration._matching import configure_server_model, keep_apart
from tests.integration.ingestion.test_schema_change_update import (
    _document,
    _KeywordExtractor,
)


_FILLER = "filler words " * 180


class _SameVectorEmbedder(Embedder):
    """Gives every name the same vector, so the names alone decide nothing."""

    model = "server-model-questions"

    async def dimensions(self) -> int:
        """Return the fixed test dimension."""
        return 4

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return the same vector for every text."""
        return [[0.0, 0.0, 0.0, 1.0] for _ in texts]


def _schema(label: str) -> GraphSchema:
    """Build the schema of one isolated test graph."""
    return GraphSchema(
        name="server-model-questions",
        version="1",
        entities=[EntityType(label=label, description="A person")],
        relations=[
            RelationType(
                label="PARENT_OF",
                description="A parent of another person",
                patterns=[(label, label)],
            )
        ],
    )


async def _open(store: GraphStore, label: str) -> Graph:
    """Open a server-mode graph where keywords ``k0`` to ``k3`` yield names."""
    return await Graph.open(
        schema=_schema(label),
        graph_store=store,
        embedder=_SameVectorEmbedder(),
        extractor=_KeywordExtractor(
            {
                "k0": (label, "Mara Voss"),
                "k1": (label, "Mara Voss"),
                "k2": (label, "Mara Hill"),
                "k3": (label, "Mara Quill"),
            }
        ),
        extraction_settings=ExtractionSettings(mode="gliner", client_work=False),
    )


async def _pending(graph: Graph) -> list[PendingWorkItem]:
    """Return the questions that are still open."""
    batch = await graph.list_pending_work(PendingWorkKind.MATCH_VERIFICATION, limit=20)
    return batch.items


class TestServerModelQuestions:
    """The server's own model answers the questions that a client would answer."""

    async def test_server_model_keeps_parent_and_child_apart(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A mother and her daughter of one name stay two groups after the model."""
        model = configure_server_model(monkeypatch, keep_apart)
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label)

            await graph.add(
                documents=[
                    _document(
                        "doc-family",
                        f"k0 owns the mill in Harrow. {_FILLER}\n\n"
                        f"k1 studies in Lisbon. {_FILLER}",
                    )
                ]
            )

            assert model.asked
            assert await _pending(graph) == []
            rows = await store.execute_read(
                f"MATCH (e:{label}) WHERE e.name = 'Mara Voss' "
                "OPTIONAL MATCH (e)-[m:MATCHES]-(:" + label + ") "
                "RETURN count(DISTINCT e) AS mentions, count(m) AS matches"
            )
            assert rows == [{"mentions": 2, "matches": 0}]

    async def test_refused_answer_is_not_asked_forever(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A refused answer is asked again once, then the question stays open."""
        # The question has no card 99, so the answer is refused.
        model = configure_server_model(monkeypatch, lambda cards: [[99]])
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label)
            await graph.add(
                documents=[
                    _document(
                        "doc-family",
                        f"k0 owns the mill in Harrow. {_FILLER}\n\n"
                        f"k1 studies in Lisbon. {_FILLER}",
                    )
                ]
            )
            (item,) = await _pending(graph)
            model.asked.clear()

            report = await graph.consolidate(apply=True)

            assert model.asked == [item.item_id, item.item_id]
            assert [failure.item_id for failure in report.failures] == [item.item_id]
            assert [pending.item_id for pending in await _pending(graph)] == [
                item.item_id
            ]

    async def test_question_refused_twice_is_asked_again_only_in_the_next_run(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A question refused twice is not asked again in the same add, only later."""
        model = configure_server_model(monkeypatch, lambda cards: [[99]])
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label)
            await graph.add(
                documents=[
                    _document(
                        "doc-family",
                        f"k0 owns the mill in Harrow. {_FILLER}\n\n"
                        f"k2 studies in Lisbon. {_FILLER}",
                    )
                ]
            )
            (item,) = await _pending(graph)
            assert model.asked == [item.item_id, item.item_id]
            model.asked.clear()

            await graph.add(documents=[_document("doc-quill", f"k3 sails. {_FILLER}")])
            assert model.asked.count(item.item_id) == 2

            model.asked.clear()
            await graph.consolidate(apply=True)
            assert model.asked.count(item.item_id) == 2
