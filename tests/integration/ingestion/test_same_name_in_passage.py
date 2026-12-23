"""Integration test for two different things that share one name in one passage."""

from uuid import UUID, uuid4

import pytest

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import PendingWorkItem, PendingWorkKind
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.extraction_reply import ExtractionReply
from agrag.common.data_models.graph_record import NodeRecord
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    PropertySpec,
    RelationType,
)
from agrag.cypher.entities import NODE_IDENTITY_LABEL, validate_identifier
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.ingestion.errors import GraphNeedsRebuildError
from agrag.ingestion.extract import LLMExtractor, convert_reply
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import isolated_test_store
from tests.integration.ingestion._name_answers import (
    FamilyEmbedder,
)


_FILLER = "filler words " * 180
_PASSAGE = (
    "Mara Voss, the mother of Jonah, signed the deed. "
    "Mara Voss, the daughter of Ruth, signed the deed too. "
    f"Lee taught both of them. {_FILLER}"
)
_MOTHER = "Mother of Jonah, signed the deed."
_DAUGHTER = "Daughter of Ruth, signed the deed."


def _schema(label: str, description: str) -> GraphSchema:
    """Return a schema with one person type and two person-to-person relations."""
    return GraphSchema(
        name="same-name-in-passage",
        version="1",
        entities=[
            EntityType(
                label=label,
                description=description,
                properties={"description": PropertySpec(type="string")},
            )
        ],
        relations=[
            RelationType(
                label="PARENT_OF",
                description="The source is a parent of the target.",
                patterns=[(label, label)],
            ),
            RelationType(
                label="TAUGHT",
                description="The source taught the target.",
                patterns=[(label, label)],
            ),
        ],
    )


class _ReplyExtractor(LLMExtractor):
    """Server LLM slot that reads each passage through the reply it holds."""

    def __init__(self, reply: ExtractionReply) -> None:
        """Hold the reply that the next extraction returns."""
        self.reply = reply

    async def extract(
        self,
        chunk: Chunk,
        schema: GraphSchema,
        candidates: object = None,
        *,
        source_name: object = None,
    ) -> ExtractionResult:
        """Return the held reply converted for this passage."""
        return convert_reply(self.reply, chunk, schema, source_name=source_name)


async def _open(store: GraphStore, label: str, extractor: _ReplyExtractor) -> Graph:
    """Open a server-mode graph whose extraction is the held reply."""
    return await Graph.open(
        schema=_schema(label, "A person."),
        graph_store=store,
        embedder=FamilyEmbedder(["Mara", "Lee"]),
        extraction_settings=ExtractionSettings(mode="llm"),
        llm_extractor=extractor,
    )


def _reply(
    entities: list[dict[str, object]], relations: list[dict[str, object]]
) -> ExtractionReply:
    """Return one extraction reply built from the entity and relation dicts."""
    return ExtractionReply.model_validate(
        {"entities": entities, "relations": relations}
    )


def _entity(
    label: str, name: str, description: str, *, ref: str = ""
) -> dict[str, object]:
    """Return one entity in the shape of an extraction reply."""
    item: dict[str, object] = {
        "label": label,
        "text": name,
        "description": description,
    }
    if ref:
        item["ref"] = ref
    return item


def _relation(
    label: str,
    source: str,
    *,
    source_ref: str = "",
    target: str,
    target_ref: str = "",
    quote: str = "",
) -> dict[str, object]:
    """Return one relation in the shape of an extraction reply."""
    item: dict[str, object] = {
        "label": label,
        "source_text": source,
        "target_text": target,
        "quote": quote,
    }
    if source_ref:
        item["source_ref"] = source_ref
    if target_ref:
        item["target_ref"] = target_ref
    return item


async def _pending(graph: Graph) -> list[PendingWorkItem]:
    """Return the pending match work."""
    batch = await graph.list_pending_work(PendingWorkKind.MATCH_VERIFICATION, limit=50)
    return batch.items


async def _count_relations(store: GraphStore, relation_type: str) -> int:
    """Return the number of stated relations of one type."""
    rows = await store.execute_read(
        f"MATCH ()-[r:{relation_type}]->() RETURN count(r) AS count", {}
    )
    return int(str(rows[0]["count"]))


async def _descriptions_of_ends(store: GraphStore, label: str) -> tuple[str, str]:
    """Return the descriptions of the source and target of PARENT_OF."""
    rows = await store.execute_read(
        f"MATCH (a:{label})-[r:PARENT_OF]->(b:{label}) "
        "RETURN a.id AS source, b.id AS target",
        {},
    )
    assert len(rows) == 1
    source_id = UUID(str(rows[0]["source"]))
    target_id = UUID(str(rows[0]["target"]))
    ends = await load_entities(store, [source_id, target_id])
    return (
        str(ends[source_id].properties["description"]),
        str(ends[target_id].properties["description"]),
    )


async def test_mention_without_extraction_id_needs_a_rebuild() -> None:
    """A mention with no extraction id refuses to open, even with no stored schema."""
    async with isolated_test_store() as (store, _):
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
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

        with pytest.raises(GraphNeedsRebuildError):
            await _open(store, label, _ReplyExtractor(_reply([], [])))
