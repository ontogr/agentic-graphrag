"""Integration coverage for derived facts after client match verdicts."""

import hashlib
from collections.abc import Sequence
from pathlib import Path
from typing import cast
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
from tests.integration._backend import build_test_store


class _Embedder(Embedder):
    """Return a stable vector for every entity name."""

    model = "client-match-derived-refresh-integration"

    async def dimensions(self) -> int:
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [[1.0] + [0.0] * (FAKE_EMBEDDING_DIMENSIONS - 1) for _ in texts]


class _EmptyExtractor(Extractor):
    """Leave extraction to submitted client work."""

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        return ExtractionResult(entities=[], relations=[], extractor_name="test")


def _document(key: str, text: str) -> Document:
    return Document(
        text=text,
        title="client match derived refresh",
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


class TestClientMatchDerivedRefresh:
    """Client confirmed matches refresh derived facts immediately."""

    async def test_client_match_verdict_rebuilds_derived_chain(
        self, tmp_path: Path
    ) -> None:
        """Submitting the verdict alone makes the chain visible to readers."""
        store = build_test_store()
        label = f"Item_{uuid4().hex[:8]}"
        schema = GraphSchema(
            name="client-match-derived-refresh",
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
        rules_path = tmp_path / "rules.yaml"
        rules_path.write_text(
            "rules:\n"
            "  - id: supersession_head\n"
            "    kind: supersession\n"
            "    relation: SUPERSEDES\n",
            encoding="utf-8",
        )
        keys = [f"client-match://{uuid4().hex}/{name}" for name in ("ab", "bc")]
        source_rows = [
            (
                "Alpha SUPERSEDES Beta was recorded in this test source document.",
                "Alpha",
                "Beta",
            ),
            (
                "Bee SUPERSEDES Gamma was recorded in this test source document.",
                "Bee",
                "Gamma",
            ),
        ]
        graph: Graph | None = None
        ids: dict[str, str] = {}
        try:
            graph = await Graph.open(
                schema=schema,
                graph_store=store,
                embedder=_Embedder(),
                extractor=_EmptyExtractor(),
                extraction_settings=ExtractionSettings(mode="hybrid", client_work=True),
                cutover_settings=CutoverJobSettings(
                    derived_facts={"rules_file": rules_path}
                ),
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
            extraction_outcome = await graph.submit_work_results(
                PendingWorkKind.EXTRACTION, results
            )
            assert extraction_outcome.accepted == 2

            rows = await store.execute_read(
                "MATCH (entity) WHERE entity.name IN $names "
                "AND $label IN labels(entity) "
                "RETURN entity.name AS name, entity.id AS id",
                {"names": ["Alpha", "Beta", "Bee", "Gamma"], "label": label},
            )
            ids = {str(row["name"]): str(row["id"]) for row in rows}
            await graph.consolidate(apply=True)
            match_batch = await graph.list_pending_work(
                PendingWorkKind.MATCH_VERIFICATION, limit=10
            )
            pair = {"Beta", "Bee"}
            match_item = next(
                (
                    item
                    for item in match_batch.items
                    if (
                        (
                            entity_name := str(
                                cast(dict[str, object], item.input["entity"])["name"]
                            )
                        )
                        in pair
                        and pair - {entity_name}
                        <= {
                            str(candidate["name"])
                            for candidate in cast(
                                list[dict[str, object]], item.input["candidates"]
                            )
                        }
                    )
                ),
                None,
            )
            assert match_item is not None
            candidates = cast(list[dict[str, object]], match_item.input["candidates"])
            asking_name = str(
                cast(dict[str, object], match_item.input["entity"])["name"]
            )
            candidate_name = next(iter(pair - {asking_name}))
            candidate_number = next(
                cast(int, candidate["number"])
                for candidate in candidates
                if str(candidate["name"]) == candidate_name
            )
            outcome = await graph.submit_work_results(
                PendingWorkKind.MATCH_VERIFICATION,
                [
                    WorkResult(
                        item_id=match_item.item_id,
                        content_version=match_item.content_version,
                        output={"same": [candidate_number]},
                    )
                ],
            )
            assert outcome.accepted == 1
            chain = await explore_relationships(
                store,
                ids["Gamma"],
                scope=frozenset(keys),
                relation_types=["SUPERSEDED_BY"],
                depth=2,
            )
            derived = next(
                edge
                for edge in chain.edges
                if edge.derived
                and edge.source_id == ids["Gamma"]
                and edge.target_id == ids["Alpha"]
            )
            assert derived.rule_id == "supersession_head"
        finally:
            await store.execute_write(
                "MATCH (n:ResolvedEntity) WHERE any(member_id IN n.member_ids "
                "WHERE member_id IN $ids) DETACH DELETE n",
                {"ids": list(ids.values())},
            )
            await store.execute_write(f"MATCH (n:{label}) DETACH DELETE n")
            for key in keys:
                await store.execute_write(
                    "MATCH (d:Document {document_key: $key}) DETACH DELETE d",
                    {"key": key},
                )
            if graph is not None:
                await graph.close()
