"""Integration tests for keeping derived edge evidence with its proof."""

import hashlib
from collections.abc import Sequence
from pathlib import Path
from uuid import uuid4

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import PendingWorkKind, WorkResult
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.embedding.base import Embedder
from agrag.evidence import explore_relationships
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import CutoverJobSettings, ExtractionSettings
from agrag.loaders.common import text_sections
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import await_indexes, build_test_store


class _Embedder(Embedder):
    """Return one stable vector for every text."""

    model = "derived-edge-proof-integration"

    async def dimensions(self) -> int:
        """Return the test index width."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return one vector per input text."""
        return [[1.0] + [0.0] * (FAKE_EMBEDDING_DIMENSIONS - 1) for _ in texts]


class _EmptyExtractor(Extractor):
    """Leave extraction to submitted client work."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return no extracted entities or relations."""
        return ExtractionResult(entities=[], relations=[], extractor_name="test")


def _document(key: str, text: str) -> Document:
    """Build a source document with a stable content hash."""
    return Document(
        text=text,
        title=key.rsplit("/", 1)[-1],
        uri=key,
        document_key=key,
        source_format=SourceFormat.TXT,
        family=DocumentFamily.PROSE,
        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        loader_name="inline",
        encoding="utf-8",
        char_count=len(text),
        line_count=1,
        sections=text_sections(text),
    )


class TestDerivedEdgeProofs:
    """Exploration keeps the passages for a derived edge's listed proof."""

    async def test_edges_from_two_rules_keep_their_own_evidence(
        self, tmp_path: Path
    ) -> None:
        """Two rules that derive one edge do not mix their source passages."""
        store = build_test_store()
        run = uuid4().hex[:8]
        label = f"Item_{run}"
        rows = [(f"REPLACES_{run}", "one"), (f"AMENDS_{run}", "two")]
        texts = {
            relation: f"Alpha {relation} Beta was recorded in source {suffix}."
            for relation, suffix in rows
        }
        keys = {
            relation: f"derived-proof://{run}/{suffix}" for relation, suffix in rows
        }
        rules_path = tmp_path / "rules.yaml"
        rules_path.write_text(
            "rules:\n"
            + "".join(
                f"  - id: head_{relation}\n"
                "    kind: supersession\n"
                f"    relation: {relation}\n"
                for relation, _ in rows
            ),
            encoding="utf-8",
        )
        graph: Graph | None = None
        try:
            graph = await Graph.open(
                schema=GraphSchema(
                    name=f"derived-proof-{run}",
                    version="1",
                    entities=[EntityType(label=label, description="A test item")],
                    relations=[
                        RelationType(
                            label=relation,
                            description="One item takes the place of another",
                            patterns=[(label, label)],
                        )
                        for relation, _ in rows
                    ],
                ),
                graph_store=store,
                embedder=_Embedder(),
                extractor=_EmptyExtractor(),
                extraction_settings=ExtractionSettings(mode="hybrid", client_work=True),
                cutover_settings=CutoverJobSettings(
                    derived_facts={"rules_file": rules_path}
                ),
            )
            await await_indexes(store)
            await graph.add(
                documents=[_document(keys[name], texts[name]) for name, _ in rows]
            )
            pending = await graph.list_pending_work(
                PendingWorkKind.EXTRACTION, limit=10
            )
            results = []
            for relation, _ in rows:
                item = next(
                    item
                    for item in pending.items
                    if texts[relation] in str(item.input["text"])
                )
                results.append(
                    WorkResult(
                        item_id=item.item_id,
                        content_version=item.content_version,
                        output={
                            "entities": [
                                {"label": label, "text": "Alpha"},
                                {"label": label, "text": "Beta"},
                            ],
                            "relations": [
                                {
                                    "label": relation,
                                    "source_text": "Alpha",
                                    "target_text": "Beta",
                                }
                            ],
                        },
                    )
                )
            outcome = await graph.submit_work_results(
                PendingWorkKind.EXTRACTION, results
            )
            assert outcome.accepted == len(rows)

            entity_rows = await store.execute_read(
                f"MATCH (entity:{label}) RETURN entity.name AS name, entity.id AS id"
            )
            ids = {str(row["name"]): str(row["id"]) for row in entity_rows}
            result = await explore_relationships(
                store,
                ids["Beta"],
                scope=frozenset(keys.values()),
                relation_types=["SUPERSEDED_BY"],
            )

            [edge] = result.edges
            assert edge.derived
            assert edge.premises
            assert {passage.document_key for passage in edge.evidence} == {
                keys[premise.relation_type] for premise in edge.premises
            }
        finally:
            if graph is not None:
                await graph.close()
            else:
                await store.close()
