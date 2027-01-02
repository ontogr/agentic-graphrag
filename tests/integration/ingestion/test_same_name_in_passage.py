"""Integration test for two different things that share one name in one passage."""

from uuid import UUID, uuid4

import pytest

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import PendingWorkItem, PendingWorkKind
from agrag.common.data_models.extraction import (
    ExtractedEntity,
    ExtractionResult,
)
from agrag.common.data_models.extraction_reply import ExtractionReply
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    PropertySpec,
    RelationType,
)
from agrag.cypher.entities import validate_identifier
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.graphdb.entity_groups import read_entity_groups
from agrag.ingestion.errors import GraphNeedsRebuildError
from agrag.ingestion.extract import Extractor, LLMExtractor, convert_reply
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import isolated_test_store
from tests.integration.ingestion._name_answers import (
    REBUILD_MESSAGE,
    FamilyEmbedder,
    card_names,
    cards,
    graph_counts,
    raw_ids,
    seed_raw_mention,
    submit_groups,
)
from tests.integration.ingestion.test_schema_change_update import _document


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


class _OccurrenceExtractor(Extractor):
    """First extractor that tells the two Maras apart by occurrence number."""

    def __init__(self, label: str) -> None:
        """Bind the person label that the mentions are extracted as."""
        self._label = label

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return each Mara with its own occurrence number."""
        mother = chunk.text.index("Mara Voss")
        daughter = chunk.text.index("Mara Voss", mother + 1)
        entities = [
            ExtractedEntity(
                chunk_id=chunk.id,
                label=self._label,
                text="Mara Voss",
                char_start=start,
                char_end=start + len("Mara Voss"),
                occurrence=number,
            )
            for number, start in enumerate((mother, daughter), start=1)
        ]
        return ExtractionResult(
            entities=entities, relations=[], extractor_name="occurrence"
        )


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


async def test_two_people_with_one_name_in_one_passage() -> None:
    """Two same-name people stay apart, and a second extraction asks the name again.

    The reply spells the first name with two spaces. The name is still one
    person's name, so it is shown on one line.
    """
    async with isolated_test_store() as (store, _):
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        entities = [
            _entity(label, "Mara  Voss", _MOTHER, ref="m1"),
            _entity(label, "Mara Voss", _DAUGHTER, ref="m2"),
            _entity(label, "Lee", "Taught both Maras."),
        ]
        relations = [
            _relation(
                "PARENT_OF",
                "Mara Voss",
                source_ref="m1",
                target="Mara Voss",
                target_ref="m2",
                quote="mother of Jonah",
            ),
            _relation(
                "TAUGHT",
                "Mara Voss",
                source_ref="m1",
                target="Lee",
                quote="Lee taught both of them",
            ),
            _relation(
                "TAUGHT",
                "Mara Voss",
                source_ref="m2",
                target="Lee",
                quote="Lee taught both of them",
            ),
        ]
        extractor = _ReplyExtractor(_reply(entities, relations))
        graph = await _open(store, label, extractor)
        key = "two-maras"
        await graph.add(documents=[_document(key, _PASSAGE)])
        assert len(await raw_ids(store, label, "Mara Voss")) == 2
        assert await _count_relations(store, "PARENT_OF") == 1
        assert await _count_relations(store, "TAUGHT") == 2

        (question,) = await _pending(graph)
        assert question.item_id.startswith("name:")
        shown = cards(question)
        assert len(shown) == 2
        assert card_names(question) == {"Mara Voss"}
        assert {str(card["description"]) for card in shown} == {_MOTHER, _DAUGHTER}
        assert any("PARENT_OF" in str(card["relations"]) for card in shown)

        answer = await submit_groups(graph, question, [[1], [2]])
        assert answer.accepted == 1
        assert await _descriptions_of_ends(store, label) == (_MOTHER, _DAUGHTER)

        # The same passage is extracted again with the two listed in reverse
        # order. The raw entities of the first reply are retired, with their
        # answers and matches, and the name is asked again for the new ones.
        old_ids = await raw_ids(store, label, "Mara Voss")
        extractor.reply = _reply([entities[1], entities[0], entities[2]], relations)
        await graph.update(key, text=_PASSAGE, force=True)
        new_ids = await raw_ids(store, label, "Mara Voss")
        assert set(new_ids).isdisjoint(old_ids)
        assert await load_entities(store, old_ids) == {}
        assert await _count_relations(store, "PARENT_OF") == 1

        (reopened,) = await _pending(graph)
        assert reopened.item_id.startswith("name:")
        shown = cards(reopened)
        assert len(shown) == 2
        numbers = {str(card["description"]): int(str(card["number"])) for card in shown}
        answer = await submit_groups(
            graph, reopened, [[numbers[_MOTHER]], [numbers[_DAUGHTER]]]
        )
        assert answer.accepted == 1
        assert await _descriptions_of_ends(store, label) == (_MOTHER, _DAUGHTER)

        groups = await read_entity_groups(store, new_ids)
        members = {member for group in groups.values() for member in group.member_ids}
        assert members <= set(new_ids)

        # The same reply extracted again, as a retry does, keeps the same entities.
        await graph.update(key, text=_PASSAGE, force=True)
        assert await raw_ids(store, label, "Mara Voss") == new_ids
        assert await _pending(graph) == []

        await graph.delete_document(key)
        assert await raw_ids(store, label, "Mara Voss") == []


async def test_escalation_returning_one_same_name_mention_keeps_both() -> None:
    """The second extraction returns one of two same-name mentions, and both stay."""
    async with isolated_test_store() as (store, _):
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        escalation = _reply([_entity(label, "Mara Voss", _MOTHER)], [])
        graph = await Graph.open(
            schema=_schema(label, "A person."),
            graph_store=store,
            embedder=FamilyEmbedder(["Mara", "Lee"]),
            extractor=_OccurrenceExtractor(label),
            extraction_settings=ExtractionSettings(mode="hybrid"),
            llm_extractor=_ReplyExtractor(escalation),
        )
        await graph.add(documents=[_document("escalated-maras", _PASSAGE)])
        assert len(await raw_ids(store, label, "Mara Voss")) == 2


async def test_mention_without_extraction_id_needs_a_rebuild() -> None:
    """A mention with no extraction id refuses to open, even with no stored schema."""
    async with isolated_test_store() as (store, _):
        await store.connect()
        label = validate_identifier(f"Person_{uuid4().hex[:8]}")
        await seed_raw_mention(store, label)
        before = await graph_counts(store)

        with pytest.raises(GraphNeedsRebuildError) as refusal:
            await _open(store, label, _ReplyExtractor(_reply([], [])))

        assert str(refusal.value) == REBUILD_MESSAGE
        await store.connect()
        assert await graph_counts(store) == before
