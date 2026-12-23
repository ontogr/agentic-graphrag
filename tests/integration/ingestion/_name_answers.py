"""Helpers of the tests that answer questions about names as a client."""

from collections.abc import Sequence
from typing import cast
from uuid import UUID

from agrag.common.data_models.client_work import (
    PendingWorkItem,
    PendingWorkKind,
    SubmitOutcome,
    WorkResult,
)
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
