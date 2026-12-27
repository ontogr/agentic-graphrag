"""Integration proof that matched entities follow match decisions."""

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID, uuid4

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import PendingWorkKind, WorkResult
from agrag.common.data_models.document import Document, DocumentFamily, SourceFormat
from agrag.common.data_models.entity import Entity
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.embedding.base import Embedder
from agrag.ingestion.extract import Extractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.resolved_entities import (
    MatchDecision,
    match_id_for,
    write_matches_and_rebuild,
)
from agrag.ingestion.settings import ExtractionSettings
from agrag.loaders.common import text_sections
from tests.conftest import FAKE_EMBEDDING_DIMENSIONS
from tests.integration._backend import build_test_store
from tests.integration._reads import matched_entities
from tests.integration.e2e._artifact import write_artifact


class _Embedder(Embedder):
    """Return one vector for every text so names resolve as similar."""

    model = "matched-entities-integration"

    async def dimensions(self) -> int:
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * (FAKE_EMBEDDING_DIMENSIONS - 1) for _ in texts]


class _EmptyExtractor(Extractor):
    """Leave entity and relation extraction to submitted client work."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        return ExtractionResult(entities=[], relations=[], extractor_name="test")


def _document(key: str, text: str) -> Document:
    return Document(
        text=text,
        title="matched entities",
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


class TestMatchedEntities:
    """A match groups its members until the match is deactivated."""

    async def test_match_groups_members_until_deactivated(self) -> None:
        """A match between two members groups them until it is deactivated."""
        store = build_test_store()
        label = f"Item_{uuid4().hex[:8]}"
        schema = GraphSchema(
            name="matched-entities",
            version="1",
            entities=[EntityType(label=label, description="A test item")],
            relations=[
                RelationType(
                    label="SUPERSEDES",
                    description="Supersedes another item",
                    patterns=[(label, label)],
                ),
            ],
        )
        keys = [f"matched://{uuid4().hex}/{name}" for name in ("ab", "bc")]
        source_rows = [
            (
                "Alpha SUPERSEDES Beta was recorded in this test source document.",
                "Alpha",
                "Beta",
            ),
            (
                "Beta Two SUPERSEDES Gamma was recorded in this test source document.",
                "Beta Two",
                "Gamma",
            ),
        ]
        graph: Graph | None = None
        try:
            graph = await Graph.open(
                schema=schema,
                graph_store=store,
                embedder=_Embedder(),
                extractor=_EmptyExtractor(),
                extraction_settings=ExtractionSettings(mode="hybrid", client_work=True),
            )
            await graph.add(
                documents=[
                    _document(key, row[0])
                    for key, row in zip(keys, source_rows, strict=True)
                ]
            )
            pending = await graph.list_pending_work(
                PendingWorkKind.EXTRACTION, limit=10
            )
            results = []
            for text, source, target in source_rows:
                item = next(
                    item for item in pending.items if text in str(item.input["text"])
                )
                results.append(
                    WorkResult(
                        item_id=item.item_id,
                        content_version=item.content_version,
                        output={
                            "entities": [
                                {"label": label, "text": source},
                                {"label": label, "text": target},
                            ],
                            "relations": [
                                {
                                    "label": "SUPERSEDES",
                                    "source_text": source,
                                    "target_text": target,
                                }
                            ],
                        },
                    )
                )
            outcome = await graph.submit_work_results(
                PendingWorkKind.EXTRACTION, results
            )
            assert outcome.accepted == len(source_rows)

            names = ["Alpha", "Beta", "Beta Two", "Gamma"]
            rows = await store.execute_read(
                "MATCH (entity) WHERE entity.name IN $names "
                "AND $label IN labels(entity) "
                "RETURN entity.name AS name, entity.id AS id",
                {"names": names, "label": label},
            )
            ids = {str(row["name"]): str(row["id"]) for row in rows}
            scope = frozenset(keys)

            beta_match = match_id_for(UUID(ids["Beta"]), UUID(ids["Beta Two"]))
            await write_matches_and_rebuild(
                [
                    MatchDecision(
                        entity_a_id=UUID(ids["Beta"]),
                        entity_b_id=UUID(ids["Beta Two"]),
                        comparator="test",
                        decided_at=datetime.now(UTC),
                    )
                ],
                graph_store=store,
                schema=schema,
                members=[
                    Entity(id=UUID(ids["Beta"]), label=label, name="Beta"),
                    Entity(id=UUID(ids["Beta Two"]), label=label, name="Beta Two"),
                ],
            )
            await graph.reevaluate([UUID(ids["Beta"]), UUID(ids["Beta Two"])])

            matched = await matched_entities(
                store,
                _Embedder(),
                "Beta",
                scope=scope,
                labels=[label],
            )
            [group] = [entity for entity in matched if entity.name == "Beta Two"]
            assert group.other_names == ["Beta"]

            await graph.deactivate_match(beta_match)
            separated = await matched_entities(
                store,
                _Embedder(),
                "Beta",
                scope=scope,
                labels=[label],
            )
            separated_names = sorted(
                entity.name
                for entity in separated
                if entity.name in {"Beta", "Beta Two"}
            )
            assert separated_names == ["Beta", "Beta Two"]
            artifact = {
                "matched_group": group.name,
                "separated_groups": separated_names,
            }
            assert write_artifact("matched_entities", artifact) == (artifact)
        finally:
            if graph is not None:
                await graph.close()
            else:
                await store.close()
