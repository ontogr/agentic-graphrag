"""Helpers of the tests that answer questions about names as a client."""

from collections.abc import Sequence
from typing import cast
from uuid import UUID, uuid4

from agrag.common.data_models.client_work import (
    PendingWorkItem,
    PendingWorkKind,
    SubmitOutcome,
    WorkResult,
)
from agrag.common.data_models.graph_record import NodeRecord
from agrag.cypher.entities import NODE_IDENTITY_LABEL
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion.graph import Graph
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS


SIMILAR_PREFIX = "similar:"


class FamilyEmbedder(Embedder):
    """Embeds a name by its first word, so names that share it are alike.

    Each family gets its own basis vector. Any other text gets the spare vector,
    which no family vector is like.
    """

    model = "name-families"

    def __init__(self, families: Sequence[str]) -> None:
        """Assign one basis vector to each family, in order."""
        self._basis = {word: index for index, word in enumerate(families)}

    async def dimensions(self) -> int:
        """Return the fake embedding dimension."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return the family vector of each text, or the spare vector."""
        vectors: list[list[float]] = []
        for text in texts:
            vector = [0.0] * FAKE_EMBEDDING_DIMENSIONS
            index = self._basis.get(text.split(" ", 1)[0])
            vector[FAKE_EMBEDDING_DIMENSIONS - 1 if index is None else index] = 1.0
            vectors.append(vector)
        return vectors


async def submit_groups(
    graph: Graph,
    item: PendingWorkItem,
    groups: list[list[int]],
    *,
    uncertain: Sequence[int] = (),
    content_version: str | None = None,
) -> SubmitOutcome:
    """Submit an answer that sorts the cards of a question.

    Args:
        graph: The graph that lists the question.
        item: The question as it was listed.
        groups: The numbers of the cards that are one thing, group by group.
        uncertain: The numbers of the cards that cannot be placed.
        content_version: The version to answer. Defaults to the listed one.
    """
    return await graph.submit_work_results(
        PendingWorkKind.MATCH_VERIFICATION,
        [
            WorkResult(
                item_id=item.item_id,
                content_version=content_version or item.content_version,
                output={"groups": groups, "uncertain": list(uncertain)},
            )
        ],
    )


def cards(item: PendingWorkItem) -> list[dict[str, object]]:
    """Return the cards of a question in number order."""
    return cast(list[dict[str, object]], item.input["mentions"])


def card_names(item: PendingWorkItem) -> set[str]:
    """Return the names on the cards of a question."""
    return {str(card["name"]) for card in cards(item)}


def sorted_together(item: PendingWorkItem, together: Sequence[str]) -> list[list[int]]:
    """Return groups that join the named cards and keep every other card apart."""
    numbers = {str(card["name"]): cast(int, card["number"]) for card in cards(item)}
    joined = [numbers[name] for name in together]
    return [
        joined,
        *([number] for number in sorted(numbers.values()) if number not in joined),
    ]


async def raw_ids(store: GraphStore, label: str, name: str) -> list[UUID]:
    """Return the ids of the raw entities that carry one name."""
    rows = await store.execute_read(
        f"MATCH (n:{label}) WHERE n.name = $name RETURN n.id AS id ORDER BY id",
        {"name": name},
    )
    return [UUID(str(row["id"])) for row in rows]


REBUILD_MESSAGE = (
    "this graph was built by an older version and cannot be opened; build a new "
    "graph from its documents and keep this one unchanged"
)


async def seed_raw_mention(store: GraphStore, label: str) -> None:
    """Store an entity with a merge key and no extraction id, mentioned by a chunk.

    Graphs written before extraction ids existed hold entities in this shape.
    """
    entity_id, chunk_id = uuid4(), uuid4()
    await store.upsert_nodes(
        label,
        [
            NodeRecord(
                id=entity_id,
                labels=[NODE_IDENTITY_LABEL, label],
                properties={
                    "name": "Mara Voss",
                    "label": label,
                    "merge_key": f"{label}:mara voss@{chunk_id}",
                },
            )
        ],
    )
    await store.upsert_nodes(
        "Chunk",
        [
            NodeRecord(
                id=chunk_id,
                labels=[NODE_IDENTITY_LABEL, "Chunk"],
                properties={},
            )
        ],
    )
    await store.execute_write(
        "MATCH (chunk:Chunk {id: $chunk_id}), (entity {id: $entity_id}) "
        "CREATE (chunk)-[:MENTIONED_IN]->(entity)",
        {"chunk_id": str(chunk_id), "entity_id": str(entity_id)},
    )


async def graph_counts(store: GraphStore) -> tuple[int, int]:
    """Return the number of nodes and relationships in the store."""
    nodes = await store.execute_read("MATCH (n) RETURN count(n) AS count", {})
    edges = await store.execute_read("MATCH ()-[r]->() RETURN count(r) AS count", {})
    return int(str(nodes[0]["count"])), int(str(edges[0]["count"]))
