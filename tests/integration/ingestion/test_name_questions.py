"""Integration tests for name questions, asked before questions about other names.

A client model reads each question and answers it. The extraction replies are
written by hand and submitted through the client work calls, so every result
is known in advance.
"""

from collections.abc import Sequence
from typing import cast
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest

from agrag.common.data_models.client_work import (
    PendingWorkItem,
    PendingWorkKind,
    WorkResult,
)
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    PropertySpec,
)
from agrag.cypher.entities import validate_identifier
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entities import load_entities
from agrag.graphdb.entity_groups import read_entity_groups
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import isolated_test_store
from tests.integration.ingestion._name_answers import (
    SIMILAR_PREFIX,
    FamilyEmbedder,
    card_names,
    cards,
    raw_ids,
    sorted_together,
    submit_groups,
)
from tests.integration.ingestion.test_schema_change_update import _document


_FILLER = "filler words " * 180
_MOTHER = "Mother of Jonah, owns the mill in Harrow."
_DAUGHTER = "Daughter of Ruth, studies in Lisbon."
_FRIEND = "A friend who asked about the mill."
_FAIR = "Seen at the fair in May."
_HARBOUR = "Seen at the harbour in June."
_MARA_MOTHER = "Mother of Jonah, signed the deed."
_MARA_DAUGHTER = "Daughter of Ruth, signed the deed."
_HILL = "Born Mara Hill, before she married into the Voss family."


def _schema(label: str) -> GraphSchema:
    """Return a schema with one person label that has a description."""
    return GraphSchema(
        name="name-questions",
        version="1",
        entities=[
            EntityType(
                label=label,
                description="A person.",
                properties={"description": PropertySpec(type="string")},
            )
        ],
        relations=[],
    )


async def _open(store: GraphStore, label: str, families: Sequence[str]) -> Graph:
    """Open a client-mode graph, where extraction comes from submitted replies."""
    return await Graph.open(
        schema=_schema(label),
        graph_store=store,
        embedder=FamilyEmbedder(families),
        extraction_settings=ExtractionSettings(mode="llm", client_work=True),
    )


def _passage(index: int, sentence: str) -> str:
    """Return one passage, long enough that it is a chunk of its own."""
    return f"Passage {index}: {sentence} {_FILLER}"


def _entity(label: str, name: str, description: str) -> dict[str, object]:
    """Return one entity in the shape of an extraction reply."""
    return {"label": label, "text": name, "description": description}


async def _submit_replies(
    graph: Graph, replies: dict[str, list[dict[str, object]]]
) -> None:
    """Answer each pending passage that holds a marker with its entities."""
    batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
    results = [
        WorkResult(
            item_id=item.item_id,
            content_version=item.content_version,
            output={"entities": entities, "relations": []},
        )
        for item in batch.items
        for marker, entities in replies.items()
        if marker in str(item.input["text"])
    ]
    assert len(results) == len(batch.items)
    # A submission takes at most 20 results.
    for start in range(0, len(results), 20):
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION, results[start : start + 20]
        )
        assert outcome.accepted == len(results[start : start + 20])


async def _pending(graph: Graph) -> list[PendingWorkItem]:
    """Return the pending match work, names first."""
    batch = await graph.list_pending_work(PendingWorkKind.MATCH_VERIFICATION, limit=50)
    return batch.items


async def _similar(graph: Graph) -> list[PendingWorkItem]:
    """Return the pending questions about similar names."""
    return [
        item
        for item in await _pending(graph)
        if item.item_id.startswith(SIMILAR_PREFIX)
    ]


def _numbers(item: PendingWorkItem) -> list[int]:
    """Return the card numbers of a question, in order."""
    return [int(str(card["number"])) for card in cards(item)]


def _numbers_of(item: PendingWorkItem, description: str) -> list[int]:
    """Return the numbers of the cards that carry one description."""
    return [
        int(str(card["number"]))
        for card in cards(item)
        if card["description"] == description
    ]


def _name_item(items: list[PendingWorkItem], name: str) -> PendingWorkItem:
    """Return the question about one name."""
    return next(
        item
        for item in items
        if item.item_id.startswith("name:")
        and item.item_id.endswith(f":{name.lower()}")
    )


async def _ids_by_description(
    store: GraphStore, label: str, names: Sequence[str]
) -> dict[str, list[UUID]]:
    """Return the raw entities of some names, keyed by their description."""
    ids = [item for name in names for item in await raw_ids(store, label, name)]
    entities = await load_entities(store, ids)
    by_description: dict[str, list[UUID]] = {}
    for entity_id, entity in entities.items():
        description = str(entity.properties.get("description"))
        by_description.setdefault(description, []).append(entity_id)
    return by_description


async def _snapshot(store: GraphStore, label: str) -> tuple[int, int, list[list[str]]]:
    """Return the active matches, the keep apart blocks and the groups."""
    rows = await store.execute_read(f"MATCH (n:{label}) RETURN n.id AS id", {})
    groups = await read_entity_groups(store, [UUID(str(row["id"])) for row in rows])
    shape = sorted(
        sorted(str(member) for member in g.member_ids) for g in groups.values()
    )
    return (
        await _count(
            store,
            f"MATCH (a:{label})-[m:MATCHES]-(b:{label}) "
            "WHERE m.active = true RETURN count(DISTINCT m) AS count",
        ),
        await _count(
            store,
            f"MATCH (a:{label})-[k:KEEP_APART]-(b:{label}) "
            "RETURN count(DISTINCT k) AS count",
        ),
        shape,
    )


async def _count(store: GraphStore, query: str) -> int:
    """Run a count query and return its number."""
    rows = await store.execute_read(query, {})
    return int(str(rows[0]["count"]))


async def _blocks_of(store: GraphStore, label: str, entity_id: UUID) -> int:
    """Count the keep apart blocks that one entity holds."""
    rows = await store.execute_read(
        f"MATCH (n:{label} {{id: $id}})-[k:KEEP_APART]-() "
        "RETURN count(DISTINCT k) AS count",
        {"id": str(entity_id)},
    )
    return int(str(rows[0]["count"]))


async def _first_document(graph: Graph, label: str) -> str:
    """Add the first Mara document, answer its name, and return the question's version.

    The version is the one the client saw before the answer was written.
    """
    await graph.add(
        documents=[
            _document(
                "mara-first",
                "\n\n".join(
                    [
                        _passage(1, "Mara Voss, the mother of Jonah, owns the mill."),
                        _passage(2, "Mara Voss, the daughter of Ruth, studies."),
                        _passage(3, "Mara Voss, the mother of Jonah, owns the mill."),
                        _passage(4, "Mara Voss, the daughter of Ruth, and Mara met."),
                    ]
                ),
            )
        ]
    )
    await _submit_replies(
        graph,
        {
            "Passage 1:": [_entity(label, "Mara Voss", _MOTHER)],
            "Passage 2:": [_entity(label, "Mara Voss", _DAUGHTER)],
            "Passage 3:": [_entity(label, "Mara Voss", _MOTHER)],
            "Passage 4:": [
                _entity(label, "Mara Voss", _DAUGHTER),
                _entity(label, "Mara", _FRIEND),
            ],
        },
    )
    (name_item,) = [
        item for item in await _pending(graph) if item.item_id.startswith("name:")
    ]
    outcome = await submit_groups(graph, name_item, [[1, 3], [2, 4]])
    assert outcome.accepted == 1
    return name_item.content_version


async def _answer_passage(
    graph: Graph, marker: str, entities: list[dict[str, object]]
) -> None:
    """Answer the one pending passage that holds a marker, leaving the rest open."""
    batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
    (item,) = [item for item in batch.items if marker in str(item.input["text"])]
    outcome = await graph.submit_work_results(
        PendingWorkKind.EXTRACTION,
        [
            WorkResult(
                item_id=item.item_id,
                content_version=item.content_version,
                output={"entities": entities, "relations": []},
            )
        ],
    )
    assert outcome.accepted == 1


def _apart(item: PendingWorkItem) -> list[list[int]]:
    """Return an answer that keeps every card of a question apart."""
    return [[number] for number in _numbers(item)]


class TestNameQuestions:
    """Names are sorted before the questions about different names are asked."""

    async def test_two_people_with_one_name_stay_apart(self) -> None:
        """Two people of one name form two groups, and a third name cannot join both."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Mara"])
            await graph.add(
                documents=[
                    _document(
                        "mara-first",
                        "\n\n".join(
                            [
                                _passage(1, "Mara Voss, the mother of Jonah."),
                                _passage(2, "Mara Voss, the daughter of Ruth."),
                                _passage(3, "Mara Voss, the mother of Jonah."),
                                _passage(4, "Mara Voss, the daughter, and Mara."),
                            ]
                        ),
                    )
                ]
            )
            await _submit_replies(
                graph,
                {
                    "Passage 1:": [_entity(label, "Mara Voss", _MOTHER)],
                    "Passage 2:": [_entity(label, "Mara Voss", _DAUGHTER)],
                    "Passage 3:": [_entity(label, "Mara Voss", _MOTHER)],
                    "Passage 4:": [
                        _entity(label, "Mara Voss", _DAUGHTER),
                        _entity(label, "Mara", _FRIEND),
                    ],
                },
            )
            ids = await raw_ids(store, label, "Mara Voss")
            assert len(ids) == 4

            (name_item,) = await _pending(graph)
            assert name_item.item_id.startswith("name:")
            assert len(name_item.input["mentions"]) == 4

            outcome = await submit_groups(graph, name_item, [[1, 3], [2, 4]])
            assert outcome.accepted == 1

            groups = await read_entity_groups(store, ids)
            shown = {group.shown_id: group for group in groups.values()}
            assert len(shown) == 2
            by_description = await _ids_by_description(store, label, ["Mara Voss"])
            assert {_MOTHER, _DAUGHTER} == set(by_description)
            assert not [
                item
                for item in await _pending(graph)
                if item.item_id.startswith("name:")
            ]

            (question,) = await _similar(graph)
            assert len(cards(question)) == 3
            before = await _snapshot(store, label)
            joined = await submit_groups(
                graph,
                question,
                [
                    [
                        *_numbers_of(question, _FRIEND),
                        *_numbers_of(question, _MOTHER),
                        *_numbers_of(question, _DAUGHTER),
                    ]
                ],
            )
            assert joined.accepted == 0
            assert [error.path for error in joined.errors] == ["output"]
            assert await _snapshot(store, label) == before

            apart = await submit_groups(
                graph,
                question,
                [
                    _numbers_of(question, _FRIEND),
                    _numbers_of(question, _MOTHER),
                    _numbers_of(question, _DAUGHTER),
                ],
            )
            assert apart.accepted == 1
            assert await _pending(graph) == []
            groups = await read_entity_groups(store, ids)
            assert len({group.shown_id for group in groups.values()}) == 2

            repeated = await submit_groups(graph, name_item, [[1, 3], [2, 4]])
            assert repeated.accepted == 0
            assert repeated.errors == []
            groups = await read_entity_groups(store, ids)
            assert len({group.shown_id for group in groups.values()}) == 2

    async def test_new_document_extends_known_people(self) -> None:
        """A later document is asked against known groups; stale answers fail."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Mara"])
            old_version = await _first_document(graph, label)

            await graph.add(
                documents=[
                    _document(
                        "mara-second",
                        "\n\n".join(
                            [
                                _passage(5, "Mara Voss, the mother of Jonah, moved."),
                                _passage(6, "Mara Voss, a cousin of Ruth, works."),
                            ]
                        ),
                    )
                ]
            )
            await _submit_replies(
                graph,
                {
                    "Passage 5:": [
                        _entity(label, "Mara Voss", "Mother of Jonah, lives in Porto.")
                    ],
                    "Passage 6:": [
                        _entity(
                            label, "Mara Voss", "Cousin of Ruth, works at the port."
                        )
                    ],
                },
            )

            (item,) = await _pending(graph)
            assert item.item_id.startswith("name:")
            mentions = cards(item)
            assert len(mentions) == 4
            assert item.input["known_different"] == [[1, 2]]
            assert mentions[0]["description"] == _MOTHER
            assert mentions[1]["description"] == _DAUGHTER
            assert mentions[2]["description"] == "Mother of Jonah, lives in Porto."

            stale = await submit_groups(
                graph,
                item,
                [[1, 3], [2], [4]],
                content_version=old_version,
            )
            assert stale.accepted == 0
            assert [error.path for error in stale.errors] == ["content_version"]

            joined = await submit_groups(graph, item, [[1, 2, 3], [4]])
            assert joined.accepted == 0
            assert [error.path for error in joined.errors] == ["output"]

            correct = await submit_groups(graph, item, [[1, 3], [2], [4]])
            assert correct.accepted == 1
            ids = await raw_ids(store, label, "Mara Voss")
            assert len(ids) == 6
            groups = await read_entity_groups(store, ids)
            assert len({group.shown_id for group in groups.values()}) == 3

            await graph.delete_document("mara-first")

            survivors = await _pending(graph)
            assert len(survivors) == 1
            assert survivors[0].item_id.startswith("name:")
            assert len(survivors[0].input["mentions"]) == 2
            assert survivors[0].input["known_different"] == []
            assert "Harrow" not in str(survivors[0].input)

    async def test_one_name_in_many_passages(self) -> None:
        """Sixty passages of one name are one group in at most three rounds."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Nora"])
            passages = 60
            await graph.add(
                documents=[
                    _document(
                        "nora-book",
                        "\n\n".join(
                            _passage(index, "Nora Vale signs the entry.")
                            for index in range(passages)
                        ),
                    )
                ]
            )
            for _ in range(passages // 20):
                batch = await graph.list_pending_work(
                    PendingWorkKind.EXTRACTION, limit=20
                )
                outcome = await graph.submit_work_results(
                    PendingWorkKind.EXTRACTION,
                    [
                        WorkResult(
                            item_id=item.item_id,
                            content_version=item.content_version,
                            output={
                                "entities": [_entity(label, "Nora Vale", "")],
                                "relations": [],
                            },
                        )
                        for item in batch.items
                    ],
                )
                assert outcome.accepted == 20

            rounds = 0
            while items := await _pending(graph):
                rounds += 1
                assert rounds <= 3
                (item,) = items
                assert item.item_id.startswith("name:")
                outcome = await submit_groups(
                    graph,
                    item,
                    [list(range(1, len(item.input["mentions"]) + 1))],
                )
                assert outcome.accepted == 1

            ids = await raw_ids(store, label, "Nora Vale")
            assert len(ids) == passages
            groups = await read_entity_groups(store, ids)
            shown = {group.shown_id: group for group in groups.values()}
            assert [len(group.member_ids) for group in shown.values()] == [passages]
            resolved = await store.execute_read(
                f"MATCH (e:{label})-[:RESOLVED_AS]->(r:ResolvedEntity) "
                "WHERE e.name = $name RETURN count(DISTINCT r) AS count",
                {"name": "Nora Vale"},
            )
            assert resolved[0]["count"] == 1

    async def test_former_name_is_compared_with_every_entity_of_a_name(self) -> None:
        """A former name is asked against every entity of the name it had."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Mara"])
            await graph.add(
                documents=[
                    _document(
                        "mara-book",
                        "\n\n".join(
                            [
                                _passage(1, "Mara Voss, the mother of Jonah."),
                                _passage(2, "Mara Voss, the daughter of Ruth."),
                                _passage(3, "Mara Voss, the mother of Jonah."),
                                _passage(4, "Mara Voss, the daughter of Ruth."),
                                _passage(5, "Mara Voss, seen at the fair."),
                                _passage(6, "Mara Voss, seen at the harbour."),
                                _passage(7, "Mara, the mother of Jonah."),
                                _passage(8, "Mara, the daughter of Ruth."),
                                _passage(9, "Mara Hill, before the marriage."),
                            ]
                        ),
                    )
                ]
            )
            await _submit_replies(
                graph,
                {
                    "Passage 1:": [_entity(label, "Mara Voss", _MOTHER)],
                    "Passage 2:": [_entity(label, "Mara Voss", _DAUGHTER)],
                    "Passage 3:": [_entity(label, "Mara Voss", _MOTHER)],
                    "Passage 4:": [_entity(label, "Mara Voss", _DAUGHTER)],
                    "Passage 5:": [_entity(label, "Mara Voss", _FAIR)],
                    "Passage 6:": [_entity(label, "Mara Voss", _HARBOUR)],
                    "Passage 7:": [_entity(label, "Mara", _MARA_MOTHER)],
                    "Passage 8:": [_entity(label, "Mara", _MARA_DAUGHTER)],
                    "Passage 9:": [_entity(label, "Mara Hill", _HILL)],
                },
            )

            names = await _pending(graph)
            voss = _name_item(names, "Mara Voss")
            mara = _name_item(names, "Mara")
            assert len(cards(voss)) == 6
            assert len(cards(mara)) == 2
            voss_outcome = await submit_groups(
                graph,
                voss,
                [_numbers_of(voss, _MOTHER), _numbers_of(voss, _DAUGHTER)],
                uncertain=[*_numbers_of(voss, _FAIR), *_numbers_of(voss, _HARBOUR)],
            )
            assert voss_outcome.accepted == 1
            mara_outcome = await submit_groups(
                graph,
                mara,
                [_numbers_of(mara, _MARA_MOTHER), _numbers_of(mara, _MARA_DAUGHTER)],
            )
            assert mara_outcome.accepted == 1

            # One question covers every open pair among its cards, so it is the one
            # that asks about Mara Hill as well.
            (hill,) = await _similar(graph)
            assert len(cards(hill)) == 7
            assert _numbers_of(hill, _HILL)
            known = cast(list[list[int]], hill.input["known_different"])
            known_descriptions = {
                frozenset(
                    str(cards(hill)[number - 1]["description"]) for number in pair
                )
                for pair in known
            }
            assert known_descriptions == {
                frozenset({_MOTHER, _DAUGHTER}),
                frozenset({_MARA_MOTHER, _MARA_DAUGHTER}),
            }

            answer = await submit_groups(
                graph,
                hill,
                [
                    [
                        *_numbers_of(hill, _HILL),
                        *_numbers_of(hill, _MOTHER),
                        *_numbers_of(hill, _MARA_MOTHER),
                    ],
                    [*_numbers_of(hill, _DAUGHTER), *_numbers_of(hill, _MARA_DAUGHTER)],
                ],
                uncertain=[*_numbers_of(hill, _FAIR), *_numbers_of(hill, _HARBOUR)],
            )
            assert answer.accepted == 1

            by_description = await _ids_by_description(
                store, label, ["Mara Voss", "Mara", "Mara Hill"]
            )
            groups = await read_entity_groups(
                store, [item for ids in by_description.values() for item in ids]
            )
            mother_group = groups[by_description[_MOTHER][0]]
            daughter_group = groups[by_description[_DAUGHTER][0]]
            assert {str(entity_id) for entity_id in mother_group.member_ids} == {
                str(entity_id)
                for description in (_MOTHER, _MARA_MOTHER, _HILL)
                for entity_id in by_description[description]
            }
            assert {str(entity_id) for entity_id in daughter_group.member_ids} == {
                str(entity_id)
                for description in (_DAUGHTER, _MARA_DAUGHTER)
                for entity_id in by_description[description]
            }
            for description in (_FAIR, _HARBOUR):
                (unclear,) = by_description[description]
                assert await _blocks_of(store, label, unclear) == 0
                assert len(groups[unclear].member_ids) == 1

            while questions := await _similar(graph):
                for question in questions:
                    descriptions = [
                        str(card["description"]) for card in cards(question)
                    ]
                    assert len(set(descriptions)) == len(descriptions)
                    await submit_groups(
                        graph,
                        question,
                        [],
                        uncertain=_numbers(question),
                    )
            assert await _pending(graph) == []

    async def test_short_name_is_asked_with_every_name_that_found_it(self) -> None:
        """A name is asked with the names that found it, not only with its own finds."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Mara"])
            names = ["Mara", *(f"Mara {name}" for name in ("Voss", "Hill", "Quill"))]
            names += ["Mara Wren", "Mara Cole"]
            passages = [
                _passage(index, f"{name} is named here.")
                for index, name in enumerate(names, 1)
            ]
            await graph.add(documents=[_document("maras", "\n\n".join(passages))])
            await _submit_replies(
                graph,
                {
                    f"Passage {index}:": [_entity(label, name, f"Person {index}.")]
                    for index, name in enumerate(names, 1)
                },
            )

            (question,) = await _similar(graph)
            assert {str(card["name"]) for card in cards(question)} == set(names)

    async def test_names_that_do_not_fit_are_asked_later(self) -> None:
        """Every name is asked with all its entities, until no pair is left open."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Ivo", "Rosa", "Nina"])
            counts = [("Ivo Marsh", 3), ("Rosa Vale", 4), ("Rosa Vales", 4)]
            counts += [("Nina Cole", 6), ("Nina Coles", 6)]
            passages: list[str] = []
            replies: dict[str, list[dict[str, object]]] = {}
            for name, count in counts:
                for _ in range(count):
                    index = len(passages) + 1
                    passages.append(_passage(index, f"{name} is named here."))
                    replies[f"Passage {index}:"] = [
                        _entity(label, name, f"Person {index}.")
                    ]
            await graph.add(documents=[_document("fit-book", "\n\n".join(passages))])
            await _submit_replies(graph, replies)

            names = await _pending(graph)
            assert sorted(len(cards(item)) for item in names) == [3, 4, 4, 6, 6]
            for item in names:
                await submit_groups(graph, item, [], uncertain=_numbers(item))

            questions = await _similar(graph)
            nina = [
                item
                for item in questions
                if any(str(card["name"]).startswith("Nina") for card in cards(item))
            ]
            assert len(nina) == 1
            assert len(cards(nina[0])) == 12

            for _ in range(50):
                questions = await _similar(graph)
                if not questions:
                    break
                for question in questions:
                    shown = [str(card["name"]) for card in cards(question)]
                    for name in set(shown):
                        total = await store.execute_read(
                            f"MATCH (n:{label}) WHERE n.name = $name "
                            "RETURN count(n) AS count",
                            {"name": name},
                        )
                        assert shown.count(name) == int(str(total[0]["count"]))
                    await submit_groups(
                        graph, question, [], uncertain=_numbers(question)
                    )
            assert await _pending(graph) == []

    async def test_settled_pair_is_not_asked_and_recheck_is(self) -> None:
        """A pair joined by an answer is not asked; a re-evaluation is, old form."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Mara"])
            for index, (name, description) in enumerate(
                [("Mara Voss", _MOTHER), ("Mara Hill", _HILL), ("Mara", _FRIEND)],
                start=1,
            ):
                await graph.add(
                    documents=[
                        _document(f"doc-{index}", _passage(index, f"{name} speaks."))
                    ]
                )
                await _submit_replies(
                    graph, {f"Passage {index}:": [_entity(label, name, description)]}
                )

            matches_before = (await _snapshot(store, label))[0]
            while questions := await _similar(graph):
                question = questions[0]
                await submit_groups(graph, question, [_numbers(question)])
                matches_after = (await _snapshot(store, label))[0]
                assert matches_after >= matches_before
                matches_before = matches_after
            assert await _pending(graph) == []
            assert (await _snapshot(store, label))[0] == 2

            ids = await _ids_by_description(store, label, ["Mara Voss", "Mara Hill"])
            voss, hill = ids[_MOTHER][0], ids[_HILL][0]
            await graph.reevaluate([voss, hill])

            (recheck,) = await _pending(graph)
            assert "entity" in recheck.input
            assert recheck.item_id == str(voss)

    async def test_answer_for_other_entities_is_stale(self) -> None:
        """An answer is refused when the cards read the same but the entities differ."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Mara"])
            text = "\n\n".join(
                [
                    _passage(1, "Mara Voss, the mother of Jonah."),
                    _passage(2, "Mara Voss, the daughter of Ruth."),
                ]
            )
            replies = {
                "Passage 1:": [_entity(label, "Mara Voss", _MOTHER)],
                "Passage 2:": [_entity(label, "Mara Voss", _DAUGHTER)],
            }
            await graph.add(documents=[_document("mara-first", text)])
            await _submit_replies(graph, replies)
            (first,) = await _pending(graph)

            await graph.delete_document("mara-first")
            await graph.add(documents=[_document("mara-copy", text)])
            await _submit_replies(graph, replies)
            (copy,) = await _pending(graph)

            assert copy.input == first.input
            assert copy.content_version != first.content_version
            outcome = await submit_groups(
                graph,
                copy,
                [[1], [2]],
                content_version=first.content_version,
            )
            assert outcome.accepted == 0
            assert [error.path for error in outcome.errors] == ["content_version"]

    async def test_card_shows_the_end_of_the_passage_before(self) -> None:
        """A name that starts its passage is shown with the passage before it."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Mara"])
            first = f"Passage 1: {_FILLER}Mara Voss, the daughter, came in."
            second = f"Passage 2: Mara sat down. {_FILLER}"
            await graph.add(
                documents=[_document("mara-before", "\n\n".join([first, second]))]
            )
            await _submit_replies(
                graph,
                {
                    "Passage 1:": [_entity(label, "Mara Voss", _DAUGHTER)],
                    "Passage 2:": [_entity(label, "Mara", _FRIEND)],
                },
            )
            (card,) = [
                card
                for item in await _pending(graph)
                for card in cards(item)
                if card["name"] == "Mara"
            ]
            assert "the daughter" in str(card["passage"])

    async def test_listing_continues_after_a_crash(self) -> None:
        """A crash after a name answer hides similar names until the graph opens."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Mara"])
            await graph.add(
                documents=[
                    _document(
                        "mara-crash",
                        "\n\n".join(
                            [
                                _passage(1, "Mara Voss, the mother of Jonah."),
                                _passage(2, "Mara Quill, seen at the fair."),
                                _passage(3, "Mara Voss, the mother of Jonah, signed."),
                            ]
                        ),
                    )
                ]
            )
            await _submit_replies(
                graph,
                {
                    "Passage 1:": [_entity(label, "Mara Voss", _MOTHER)],
                    "Passage 2:": [_entity(label, "Mara Quill", _FAIR)],
                    "Passage 3:": [_entity(label, "Mara Voss", _MOTHER)],
                },
            )
            (name_item,) = [
                item
                for item in await _pending(graph)
                if item.item_id.startswith("name:")
            ]
            with patch(
                "agrag.ingestion.graph.advance_matching",
                new=AsyncMock(return_value=[]),
            ):
                outcome = await submit_groups(graph, name_item, [_numbers(name_item)])
            assert outcome.accepted == 1

            before = await _snapshot(store, label)
            assert await _similar(graph) == []
            assert await _snapshot(store, label) == before

            reopened = await _open(store, label, ["Mara"])
            similar = await _similar(reopened)
            assert any(
                {"Mara Voss", "Mara Quill"} <= card_names(item) for item in similar
            )

    async def test_later_document_is_compared_again(self) -> None:
        """A later document asks again about a name that an uncertain answer left."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Mara"])
            await graph.add(
                documents=[
                    _document(
                        "mara-a",
                        "\n\n".join(
                            [
                                _passage(1, "Mara Voss, the mother of Jonah."),
                                _passage(2, "Ann Hill, the daughter of Ruth."),
                                _passage(3, "Mara Quill, seen at the fair."),
                            ]
                        ),
                    )
                ]
            )
            await _submit_replies(
                graph,
                {
                    "Passage 1:": [_entity(label, "Mara Voss", _MOTHER)],
                    "Passage 2:": [_entity(label, "Ann Hill", _DAUGHTER)],
                    "Passage 3:": [_entity(label, "Mara Quill", _FAIR)],
                },
            )
            for _ in range(5):
                items = await _similar(graph)
                if not items:
                    break
                for item in items:
                    uncertain = [
                        int(str(card["number"]))
                        for card in cards(item)
                        if card["name"] == "Mara Quill"
                    ]
                    apart = [[n] for n in _numbers(item) if n not in uncertain]
                    outcome = await submit_groups(
                        graph, item, apart, uncertain=uncertain
                    )
                    assert outcome.accepted == 1
            assert await _similar(graph) == []

            await graph.add(
                documents=[
                    _document(
                        "mara-b",
                        _passage(
                            4, "Mara Voss, also known as M. Voss, is the same woman."
                        ),
                    )
                ]
            )
            await _submit_replies(
                graph,
                {
                    "Passage 4:": [
                        _entity(label, "Mara Voss", _MARA_MOTHER),
                        _entity(label, "M. Voss", _MARA_MOTHER),
                    ]
                },
            )
            name_item = _name_item(await _pending(graph), "Mara Voss")
            outcome = await submit_groups(graph, name_item, [_numbers(name_item)])
            assert outcome.accepted == 1

            # One question is listed per page, so the next one follows the answer.
            similar = await _similar(graph)
            (with_voss,) = [
                item for item in similar if {"Mara Voss", "M. Voss"} <= card_names(item)
            ]
            outcome = await submit_groups(graph, with_voss, _apart(with_voss))
            assert outcome.accepted == 1

            similar = await _similar(graph)
            assert any(
                {"Mara Voss", "Mara Quill"} <= card_names(item) for item in similar
            )
            assert not any(
                {"Mara Voss", "Ann Hill"} <= card_names(item) for item in similar
            )

    @pytest.mark.parametrize("alias_first", [True, False])
    async def test_alias_finds_the_other_name(self, alias_first: bool) -> None:
        """An alias names the other entity in either order, whatever the case."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Mara"])
            alias_doc = (
                "alias-mara",
                _passage(1, "Mara Voss, who called herself Ann Straße, owns the mill."),
                {
                    "Passage 1:": [
                        {
                            "label": label,
                            "text": "Mara Voss",
                            "description": _MOTHER,
                            "aliases": ["Ann Straße"],
                        }
                    ]
                },
            )
            name_doc = (
                "alias-ann",
                _passage(2, "Ann STRASSE, seen at the harbour."),
                {"Passage 2:": [_entity(label, "Ann STRASSE", _HARBOUR)]},
            )
            for key, passage, replies in (
                (alias_doc, name_doc) if alias_first else (name_doc, alias_doc)
            ):
                await graph.add(documents=[_document(key, passage)])
                await _submit_replies(graph, replies)

            similar = await _similar(graph)
            assert any(
                {"Mara Voss", "Ann STRASSE"} <= card_names(item) for item in similar
            )

    async def test_name_waiting_for_extraction_is_not_listed(self) -> None:
        """A search hit whose only document still waits for extraction is not listed."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Mara"])
            await graph.add(
                documents=[
                    _document(
                        "waiting-quill",
                        "\n\n".join(
                            [
                                _passage(1, "Mara Quill, seen at the fair."),
                                _passage(2, "Mara Quill, still being read."),
                            ]
                        ),
                    )
                ]
            )
            await _answer_passage(
                graph, "Passage 1:", [_entity(label, "Mara Quill", _FAIR)]
            )
            await graph.add(
                documents=[_document("mara-new", _passage(3, "Mara Voss, the mother."))]
            )
            await _answer_passage(
                graph, "Passage 3:", [_entity(label, "Mara Voss", _MOTHER)]
            )
            await graph.add(
                documents=[_document("mara-hill", _passage(4, "Mara Hill, the aunt."))]
            )
            await _answer_passage(
                graph, "Passage 4:", [_entity(label, "Mara Hill", _DAUGHTER)]
            )

            similar = await _similar(graph)
            assert any(
                {"Mara Voss", "Mara Hill"} <= card_names(item) for item in similar
            )
            assert not any("Mara Quill" in card_names(item) for item in similar)

            await _answer_passage(graph, "Passage 2:", [])

            assert any(
                {"Mara Voss", "Mara Quill"} <= card_names(item)
                for item in await _similar(graph)
            )

    async def test_similar_names_with_different_numbers_are_known_different(
        self,
    ) -> None:
        """Cards whose names carry different numbers are listed as known different."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Ember"])
            await graph.add(
                documents=[
                    _document(
                        "ember-book",
                        "\n\n".join(
                            [
                                _passage(1, "Ember Fair of 1601 opened."),
                                _passage(2, "Ember Fair of 1602 opened."),
                                _passage(3, "Ember, the keeper."),
                            ]
                        ),
                    )
                ]
            )
            await _submit_replies(
                graph,
                {
                    "Passage 1:": [_entity(label, "Ember Fair of 1601", _FAIR)],
                    "Passage 2:": [_entity(label, "Ember Fair of 1602", _HARBOUR)],
                    "Passage 3:": [_entity(label, "Ember", _MOTHER)],
                },
            )

            (question,) = await _similar(graph)
            known = cast(list[list[int]], question.input["known_different"])
            assert [
                {str(cards(question)[number - 1]["description"]) for number in pair}
                for pair in known
            ] == [{_FAIR, _HARBOUR}]

            apart = await submit_groups(graph, question, _apart(question))
            assert apart.accepted == 1
            assert await _pending(graph) == []

    async def test_pair_of_names_with_different_numbers_is_not_asked(self) -> None:
        """A pair whose joined groups would carry two numbers is closed unasked."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Ember"])
            await graph.add(
                documents=[
                    _document(
                        "ember-first",
                        "\n\n".join(
                            [
                                _passage(1, "Ember Fair of 1601 opened."),
                                _passage(2, "Ember, the keeper."),
                            ]
                        ),
                    )
                ]
            )
            await _submit_replies(
                graph,
                {
                    "Passage 1:": [_entity(label, "Ember Fair of 1601", _FAIR)],
                    "Passage 2:": [_entity(label, "Ember", _MOTHER)],
                },
            )
            (question,) = await _similar(graph)
            joined = await submit_groups(
                graph,
                question,
                sorted_together(question, ["Ember", "Ember Fair of 1601"]),
            )
            assert joined.accepted == 1

            await graph.add(
                documents=[
                    _document("ember-second", _passage(3, "Ember Fair of 1602 opened."))
                ]
            )
            await _submit_replies(
                graph, {"Passage 3:": [_entity(label, "Ember Fair of 1602", _HARBOUR)]}
            )

            assert await _similar(graph) == []

    async def test_equal_name_questions_sharing_an_entity_are_listed_one_at_a_time(
        self,
    ) -> None:
        """Equal-name questions that share a group are listed one at a time."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(store, label, ["Oriel"])
            await graph.add(
                documents=[
                    _document(
                        "oriel-first",
                        "\n\n".join(
                            [
                                _passage(1, "Oriel Vance, the mother."),
                                _passage(2, "Oriel, the fair."),
                            ]
                        ),
                    )
                ]
            )
            await _submit_replies(
                graph,
                {
                    "Passage 1:": [_entity(label, "Oriel Vance", _MOTHER)],
                    "Passage 2:": [_entity(label, "Oriel", _FAIR)],
                },
            )
            (similar,) = await _similar(graph)
            joined = await submit_groups(graph, similar, [_numbers(similar)])
            assert joined.accepted == 1

            await graph.add(
                documents=[
                    _document(
                        "oriel-second",
                        "\n\n".join(
                            [
                                _passage(3, "Oriel Vance, the daughter."),
                                _passage(4, "Oriel, the aunt."),
                            ]
                        ),
                    )
                ]
            )
            await _submit_replies(
                graph,
                {
                    "Passage 3:": [_entity(label, "Oriel Vance", _DAUGHTER)],
                    "Passage 4:": [_entity(label, "Oriel", _HARBOUR)],
                },
            )

            batch = await graph.list_pending_work(
                PendingWorkKind.MATCH_VERIFICATION, limit=50
            )
            (first,) = batch.items
            assert batch.remaining == 1
            assert first.item_id.endswith(":oriel")
            answered = await submit_groups(graph, first, _apart(first))
            assert answered.accepted == 1

            (second,) = await _pending(graph)
            assert second.item_id.endswith(":oriel vance")
