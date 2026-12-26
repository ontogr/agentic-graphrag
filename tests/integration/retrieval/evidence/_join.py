"""Join the mentions of one name, as a yes answer to its name question would."""

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.cypher.entities import validate_identifier
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    RebuildResult,
    write_matches_and_rebuild,
)


async def join_equal_names(
    store: GraphStore,
    schema: GraphSchema,
    labels: Sequence[str],
    *,
    also: Sequence[tuple[str, str]] = (),
) -> tuple[dict[str, str], RebuildResult | None]:
    """Match every entity of one label and name, plus the pairs in ``also``.

    Args:
        store: The graph store that holds the entities.
        schema: The schema the entities were written with.
        labels: The entity labels of this test.
        also: Pairs of different names to match as well.

    Returns:
        The lowest entity id of each name, and the rebuild, or None when nothing
        had to be matched.
    """
    ids: dict[str, list[UUID]] = defaultdict(list)
    for label in labels:
        for row in await store.execute_read(
            f"MATCH (node:{validate_identifier(label)}) "
            "RETURN node.id AS id, node.name AS name",
            {},
        ):
            ids[str(row["name"])].append(UUID(str(row["id"])))
    for members in ids.values():
        members.sort(key=str)
    pairs = [(found[0], other) for found in ids.values() for other in found[1:]]
    pairs += [(ids[left][0], ids[right][0]) for left, right in also]
    shown = {name: str(found[0]) for name, found in ids.items()}
    if not pairs:
        return shown, None
    loaded = await load_entities(store, list({i for pair in pairs for i in pair}))
    rebuild = await write_matches_and_rebuild(
        [
            MatchDecision(
                entity_a_id=left,
                entity_b_id=right,
                comparator="fuzzy_fast_path",
                decided_at=datetime.now(UTC),
            )
            for left, right in pairs
        ],
        graph_store=store,
        schema=schema,
        members=list(loaded.values()),
    )
    return shown, rebuild
