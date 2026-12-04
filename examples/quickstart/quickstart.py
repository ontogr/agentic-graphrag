"""Add a note to an embedded graph and search it, with no model or server.

The extraction result is fixed in this file, and the embedder is a stub, so
the example needs no language model, no embedding download and no database
server. Replace the stub with a real embedder for meaningful vector search.
"""

import asyncio
import tempfile
from collections.abc import Sequence
from pathlib import Path

from agrag.common.data_models.client_work import PendingWorkKind, WorkResult
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.embedding.base import Embedder
from agrag.evidence import search_evidence
from agrag.graphdb.relate import RelateGraphStore
from agrag.graphdb.settings import RelateSettings
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings


NOTE = "Aspirin relieves headache."
QUERY = "What relieves headache?"

SCHEMA = GraphSchema(
    name="quickstart",
    version="1",
    entities=[
        EntityType(label="Drug", description="A medication."),
        EntityType(label="Condition", description="A medical condition."),
    ],
    relations=[],
)

# The extraction a client model would return for NOTE.
FIXED_EXTRACTION: dict[str, object] = {
    "entities": [
        {"label": "Drug", "text": "Aspirin"},
        {"label": "Condition", "text": "headache"},
    ]
}


class ConstantVectorEmbedder(Embedder):
    """Give every text the same vector."""

    model = "quickstart-stub"

    async def dimensions(self) -> int:
        """Return the length of each vector."""
        return 4

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one fixed vector per text."""
        return [[1.0, 0.0, 0.0, 0.0] for _ in texts]


async def main() -> None:
    """Add the note, apply its fixed extraction, and print the matching passages."""
    embedder = ConstantVectorEmbedder()
    with tempfile.TemporaryDirectory() as folder:
        store = RelateGraphStore(settings=RelateSettings(graph_dir=Path(folder)))
        graph = await Graph.open(
            schema=SCHEMA,
            graph_store=store,
            embedder=embedder,
            extraction_settings=ExtractionSettings(mode="llm", client_work=True),
            max_llm_pairs=0,
        )
        try:
            await graph.add(text=NOTE)
            batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
            item = batch.items[0]
            outcome = await graph.submit_work_results(
                PendingWorkKind.EXTRACTION,
                [
                    WorkResult(
                        item_id=item.item_id,
                        content_version=item.content_version,
                        output=FIXED_EXTRACTION,
                    )
                ],
            )
            if outcome.accepted != 1:
                raise RuntimeError(f"extraction result was refused: {outcome.errors}")

            scope = frozenset(
                document.document_key for document in await graph.list_documents()
            )
            found = await search_evidence(store, embedder, QUERY, scope=scope)
            if not found.hits:
                raise RuntimeError(f"search found no passage: {found.status}")
            for hit in found.hits:
                print(f"{hit.score:.3f}  {hit.snippet}")
        finally:
            await graph.close()


if __name__ == "__main__":
    asyncio.run(main())
