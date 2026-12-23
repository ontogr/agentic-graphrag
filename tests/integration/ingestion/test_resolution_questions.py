"""Integration tests for match questions asked after each job commits."""

from collections.abc import Sequence
from itertools import combinations
from uuid import uuid4

from agrag.common.data_models.client_work import (
    PendingWorkItem,
    PendingWorkKind,
)
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.cypher.entities import validate_identifier
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import isolated_test_store
from tests.integration.ingestion._name_answers import (
    SIMILAR_PREFIX,
    card_names,
    sorted_together,
    submit_groups,
)
from tests.integration.ingestion.test_schema_change_update import (
    _document,
    _KeywordExtractor,
)


FAKE_EMBEDDING_DIMENSIONS = 4

_NAME_VECTORS: dict[str, list[float]] = {
    "Linus Torvalds": [0.0, 0.0, 0.0, 1.0],
    "Ada Lovelace": [0.96, 0.28, 0.0, 0.0],
    "Dr. Ada Lovelace": [1.0, 0.0, 0.0, 0.0],
    "Lady Ada Lovelace": [0.96, 0.0, 0.28, 0.0],
    "Grace Hopper": [0.0, 0.0, 1.0, 0.0],
    "Dr. Grace Hopper": [0.0, 0.28, 0.96, 0.0],
    "Nadia Okafor": [1.0, 0.0, 0.0, 0.0],
    "Marta Quill": [0.88, 0.475, 0.0, 0.0],
    "Hugo Pemberton": [0.88, 0.0, 0.475, 0.0],
    "Iris Varela": [0.88, 0.0, 0.0, 0.475],
    "Tobias Wren": [0.82, -0.33, -0.33, -0.33],
}


def _schema(label: str) -> GraphSchema:
    """Build the schema used by one isolated test graph."""
    return GraphSchema(
        name="resolution-questions",
        version="1",
        entities=[EntityType(label=label, description="A person")],
        relations=[
            RelationType(
                label="KNOWS",
                description="A known relation",
                patterns=[(label, label)],
            )
        ],
    )


class _NameEmbedder(Embedder):
    """Embedder with fixed name vectors, so similarity between names is known."""

    model = "question-names"

    async def dimensions(self) -> int:
        """Return the fixed test dimension."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return the fixed vectors, and an unrelated vector for any other text."""
        return [_NAME_VECTORS.get(text, [0.0, 0.0, 0.0, 1.0]) for text in texts]


async def _fail_write(*args: object, **kwargs: object) -> None:
    """Stand in for a match write that the store rejects."""
    raise RuntimeError("write failed")


async def _open(
    store: GraphStore, label: str, keyword_names: list[str], *, client_work: bool
) -> Graph:
    """Open a graph whose keyword ``k<i>`` yields the i-th name of one label."""
    return await Graph.open(
        schema=_schema(label),
        graph_store=store,
        embedder=_NameEmbedder(),
        extractor=_KeywordExtractor(
            {f"k{index}": (label, name) for index, name in enumerate(keyword_names)}
        ),
        extraction_settings=ExtractionSettings(mode="gliner", client_work=client_work),
    )


async def _ingest(graph: Graph, document_key: str, text: str) -> None:
    """Add one document whose text holds keywords such as ``k0``."""
    await graph.add(documents=[_document(document_key, text)])


async def _pending(graph: Graph) -> list[PendingWorkItem]:
    """Return the pending match questions."""
    batch = await graph.list_pending_work(PendingWorkKind.MATCH_VERIFICATION, limit=20)
    return batch.items


async def _answer(graph: Graph, item: PendingWorkItem, same: Sequence[str]) -> None:
    """Submit one answer that joins the named cards and keeps the others apart."""
    outcome = await submit_groups(graph, item, sorted_together(item, same))
    assert outcome.accepted == 1


def _asked_pairs(items: list[PendingWorkItem]) -> set[frozenset[str]]:
    """Return the name pairs on the pending questions about similar names."""
    return {
        frozenset(pair)
        for item in items
        if item.item_id.startswith(SIMILAR_PREFIX)
        for pair in combinations(card_names(item), 2)
    }


def _question_with(items: list[PendingWorkItem], *names: str) -> PendingWorkItem:
    """Return the pending question whose cards hold every one of the names."""
    return next(item for item in items if set(names) <= card_names(item))


async def _match_total(store: GraphStore, label: str) -> int:
    """Count the active match edges of one label."""
    rows = await store.execute_read(
        f"MATCH (a:{label})-[m:MATCHES]-(b:{label}) WHERE m.active = true "
        "RETURN count(DISTINCT m) AS count",
        {},
    )
    return int(rows[0]["count"])


async def _active_matches(
    store: GraphStore, label: str, first: str, second: str
) -> int:
    """Count the active match edges between two entities by name."""
    rows = await store.execute_read(
        f"MATCH (a:{label} {{name: $first}})-[m:MATCHES]-"
        f"(b:{label} {{name: $second}}) WHERE m.active = true "
        "RETURN count(m) AS count",
        {"first": first, "second": second},
    )
    return int(rows[0]["count"])


async def _keep_apart(store: GraphStore, label: str, first: str, second: str) -> int:
    """Count the keep apart blocks between two entities by name."""
    rows = await store.execute_read(
        f"MATCH (a:{label} {{name: $first}})-[k:KEEP_APART]-"
        f"(b:{label} {{name: $second}}) RETURN count(k) AS count",
        {"first": first, "second": second},
    )
    return int(rows[0]["count"])


class TestResolutionQuestions:
    """Match questions are listed after commit and answered through client work."""

    async def test_name_with_nothing_similar_asks_no_question(self) -> None:
        """A new name with no similar entity in the graph is not asked about."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(
                store,
                label,
                ["Linus Torvalds", "Grace Hopper"],
                client_work=True,
            )

            await _ingest(graph, "doc-linus", "k0")
            await _ingest(graph, "doc-grace", "k1")

            assert await _pending(graph) == []
            assert await graph.list_matches() == []
