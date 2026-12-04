"""Add one document to a Relate graph and stop inside its write.

The writer test runs this file in a child process and kills it after the
first line of output. The stop happens at the first commit that sees the
document row inside the open transaction, so the earlier commits of the same
add are already on disk and the document commit is not.

Usage: python _relate_writer.py GRAPH_DIR TEXT
"""

import asyncio
import sys
import threading
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from unittest.mock import patch

import relate

from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.relate import RelateGraphStore
from agrag.graphdb.settings import RelateSettings
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import CutoverJobSettings, ExtractionSettings


# A killed writer keeps its job lease until this many seconds pass.
LEASE_TTL_SECONDS = 2


class FixedEmbedder(Embedder):
    """Give every text the same vector."""

    model = "fixed"

    async def dimensions(self) -> int:
        """Return the length of each vector."""
        return 4

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one fixed vector per text."""
        return [[0.1, 0.1, 0.1, 0.1] for _ in texts]


async def open_graph(store: GraphStore) -> Graph:
    """Open the graph that the writer and its reader share.

    Args:
        store: A connected Relate store.

    Returns:
        A graph whose extraction is supplied by the client, so no model runs.
    """
    return await Graph.open(
        schema=DEFAULT_SCHEMA,
        graph_store=store,
        embedder=FixedEmbedder(),
        cutover_settings=CutoverJobSettings(lease_ttl_seconds=LEASE_TTL_SECONDS),
        extraction_settings=ExtractionSettings(mode="llm", client_work=True),
        max_llm_pairs=0,
    )


def _stop_before_document_commit(
    commit: Callable[..., None],
) -> Callable[..., None]:
    """Wrap Relate's commit so the first commit that sees a document blocks."""

    def commit_or_block(connection: relate.Connection, *args: Any) -> None:
        rows = connection.execute("MATCH (d:Document) RETURN count(d) AS n").fetchall()
        if rows[0].data()["n"]:
            print("document uncommitted", flush=True)
            threading.Event().wait()
        commit(connection, *args)

    return commit_or_block


async def _add(graph_dir: Path, text: str) -> None:
    store = RelateGraphStore(settings=RelateSettings(graph_dir=graph_dir))
    await store.connect()
    graph = await open_graph(store)
    with patch.object(
        relate.Connection,
        "commit",
        _stop_before_document_commit(relate.Connection.commit),
    ):
        await graph.add(text=text)


def main() -> None:
    """Add the text, which never returns if the write is stopped."""
    asyncio.run(_add(Path(sys.argv[1]), sys.argv[2]))


if __name__ == "__main__":
    main()
