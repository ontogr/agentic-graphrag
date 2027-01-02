"""Integration tests for match questions asked after each job commits."""

from collections.abc import Sequence
from itertools import combinations
from typing import cast
from uuid import uuid4

import pytest

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import (
    PendingWorkItem,
    PendingWorkKind,
    SubmitOutcome,
    WorkResult,
)
from agrag.common.data_models.document_run import DocumentRunState
from agrag.common.data_models.extraction import ExtractionResult
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.common.data_models.resolved_entity import RESOLVED_ENTITY_LABEL
from agrag.cypher.entities import validate_identifier
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entity_groups import read_entity_groups
from agrag.ingestion import name_groups
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import isolated_test_store
from tests.integration._matching import configure_server_model, join_first_two
from tests.integration.ingestion._name_answers import (
    SIMILAR_PREFIX,
    card_names,
    cards,
    raw_ids,
    sorted_together,
    submit_groups,
)
from tests.integration.ingestion.test_schema_change_update import (
    _document,
    _KeywordExtractor,
)


FAKE_EMBEDDING_DIMENSIONS = 4

_NAME_VECTORS: dict[str, list[float]] = {
    "Linus Torvalds": [0.0, 0.0, 0.0, 1.0],
    "Ada Lovelace": [0.96, 0.28, 0.0, 0.0],
    "Dr. Ada Lovelace": [1.0, 0.0, 0.0, 0.0],
    "Lady Ada Lovelace": [0.96, 0.0, 0.28, 0.0],
    "Grace Hopper": [0.0, 0.0, 1.0, 0.0],
    "Dr. Grace Hopper": [0.0, 0.28, 0.96, 0.0],
    "Nadia Okafor": [1.0, 0.0, 0.0, 0.0],
    "Marta Quill": [0.88, 0.475, 0.0, 0.0],
    "Hugo Pemberton": [0.88, 0.0, 0.475, 0.0],
    "Iris Varela": [0.88, 0.0, 0.0, 0.475],
    "Tobias Wren": [0.82, -0.33, -0.33, -0.33],
}


def _schema(label: str) -> GraphSchema:
    """Build the schema used by one isolated test graph."""
    return GraphSchema(
        name="resolution-questions",
        version="1",
        entities=[EntityType(label=label, description="A person")],
        relations=[
            RelationType(
                label="KNOWS",
                description="A known relation",
                patterns=[(label, label)],
            )
        ],
    )


class _NameEmbedder(Embedder):
    """Embedder with fixed name vectors, so similarity between names is known."""

    model = "question-names"

    async def dimensions(self) -> int:
        """Return the fixed test dimension."""
        return FAKE_EMBEDDING_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Return the fixed vectors, and an unrelated vector for any other text."""
        return [_NAME_VECTORS.get(text, [0.0, 0.0, 0.0, 1.0]) for text in texts]


async def _fail_write(*args: object, **kwargs: object) -> None:
    """Stand in for a match write that the store rejects."""
    raise RuntimeError("write failed")


async def _open(
    store: GraphStore, label: str, keyword_names: list[str], *, client_work: bool
) -> Graph:
    """Open a graph whose keyword ``k<i>`` yields the i-th name of one label."""
    return await Graph.open(
        schema=_schema(label),
        graph_store=store,
        embedder=_NameEmbedder(),
        extractor=_KeywordExtractor(
            {f"k{index}": (label, name) for index, name in enumerate(keyword_names)}
        ),
        extraction_settings=ExtractionSettings(mode="gliner", client_work=client_work),
    )


async def _ingest(graph: Graph, document_key: str, text: str) -> None:
    """Add one document whose text holds keywords such as ``k0``."""
    await graph.add(documents=[_document(document_key, text)])


async def _pending(graph: Graph) -> list[PendingWorkItem]:
    """Return the pending match questions."""
    batch = await graph.list_pending_work(PendingWorkKind.MATCH_VERIFICATION, limit=20)
    return batch.items


async def _answer(graph: Graph, item: PendingWorkItem, same: Sequence[str]) -> None:
    """Submit one answer that joins the named cards and keeps the others apart."""
    outcome = await submit_groups(graph, item, sorted_together(item, same))
    assert outcome.accepted == 1


async def _same(
    graph: Graph, item: PendingWorkItem, same: Sequence[str]
) -> SubmitOutcome:
    """Submit a re-evaluation answer that names the candidates that are the same."""
    candidates = cast(list[dict[str, object]], item.input["candidates"])
    numbers = {str(card["name"]): int(str(card["number"])) for card in candidates}
    return await graph.submit_work_results(
        PendingWorkKind.MATCH_VERIFICATION,
        [
            WorkResult(
                item_id=item.item_id,
                content_version=item.content_version,
                output={"same": [numbers[name] for name in same]},
            )
        ],
    )


async def _reevaluated_fair(
    store: GraphStore, label: str
) -> tuple[Graph, PendingWorkItem]:
    """Join "Fair" with "Fair of 1837", then re-evaluate it beside two later forms.

    The later forms are answered as not joined, so no keep apart block holds back
    a join in the test.
    """
    names = ["Fair", "Fair of 1837", "Fair of 1838", "Fair of 1839"]
    graph = await _open(store, label, names, client_work=True)
    await _ingest(graph, "doc-fair", "k0")
    await _ingest(graph, "doc-1837", "k1")
    await _answer(graph, (await _pending(graph))[0], names[:2])
    await _ingest(graph, "doc-1838", "k2")
    await _ingest(graph, "doc-1839", "k3")
    for item in await _pending(graph):
        uncertain = [int(str(card["number"])) for card in cards(item)]
        outcome = await submit_groups(graph, item, [], uncertain=uncertain)
        assert outcome.accepted == 1
    entities = [
        entity for name in names for entity in await raw_ids(store, label, name)
    ]
    await graph.reevaluate(entities)
    (item,) = await _pending(graph)
    return graph, item


def _asked_pairs(items: list[PendingWorkItem]) -> set[frozenset[str]]:
    """Return the name pairs on the pending questions about similar names."""
    return {
        frozenset(pair)
        for item in items
        if item.item_id.startswith(SIMILAR_PREFIX)
        for pair in combinations(card_names(item), 2)
    }


def _question_with(items: list[PendingWorkItem], *names: str) -> PendingWorkItem:
    """Return the pending question whose cards hold every one of the names."""
    return next(item for item in items if set(names) <= card_names(item))


async def _match_total(store: GraphStore, label: str) -> int:
    """Count the active match edges of one label."""
    rows = await store.execute_read(
        f"MATCH (a:{label})-[m:MATCHES]-(b:{label}) WHERE m.active = true "
        "RETURN count(DISTINCT m) AS count",
        {},
    )
    return int(rows[0]["count"])


async def _active_matches(
    store: GraphStore, label: str, first: str, second: str
) -> int:
    """Count the active match edges between two entities by name."""
    rows = await store.execute_read(
        f"MATCH (a:{label} {{name: $first}})-[m:MATCHES]-"
        f"(b:{label} {{name: $second}}) WHERE m.active = true "
        "RETURN count(m) AS count",
        {"first": first, "second": second},
    )
    return int(rows[0]["count"])


async def _keep_apart(store: GraphStore, label: str, first: str, second: str) -> int:
    """Count the keep apart blocks between two entities by name."""
    rows = await store.execute_read(
        f"MATCH (a:{label} {{name: $first}})-[k:KEEP_APART]-"
        f"(b:{label} {{name: $second}}) RETURN count(k) AS count",
        {"first": first, "second": second},
    )
    return int(rows[0]["count"])


class _DescribedExtractor(_KeywordExtractor):
    """Keyword extractor that gives each mention the description of its name."""

    def __init__(
        self, mentions: dict[str, tuple[str, str]], descriptions: dict[str, str]
    ) -> None:
        """Map each keyword to (label, name) and each name to its description."""
        super().__init__(mentions)
        self._descriptions = descriptions

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return the keyword mentions, each with its name's description."""
        result = await super().extract(chunk, schema)
        entities = [
            entity.model_copy(
                update={"properties": {"description": self._descriptions[entity.text]}}
            )
            for entity in result.entities
        ]
        return result.model_copy(update={"entities": entities})


class TestResolutionQuestions:
    """Match questions are listed after commit and answered through client work."""

    async def test_name_with_nothing_similar_asks_no_question(self) -> None:
        """A new name with no similar entity in the graph is not asked about."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await _open(
                store,
                label,
                ["Linus Torvalds", "Grace Hopper"],
                client_work=True,
            )

            await _ingest(graph, "doc-linus", "k0")
            await _ingest(graph, "doc-grace", "k1")

            assert await _pending(graph) == []
            assert await graph.list_matches() == []

    async def test_prefixed_name_is_asked_with_the_plain_name_listed(self) -> None:
        """The later name asks once, and its answer joins the two names.

        A purge and a second add of the same documents ask the same question again
        and give the same entity ids and group description.
        """
        async with isolated_test_store() as (store, _):
            label = validate_identifier("Person")
            names = ["Ada Lovelace", "Dr. Ada Lovelace"]
            graph = await Graph.open(
                schema=_schema(label),
                graph_store=store,
                embedder=_NameEmbedder(),
                extractor=_DescribedExtractor(
                    {"k0": (label, names[0]), "k1": (label, names[1])},
                    {names[0]: "Mathematician.", names[1]: "Writer on engines."},
                ),
                extraction_settings=ExtractionSettings(mode="gliner", client_work=True),
            )
            entities_query = f"MATCH (n:{label}) RETURN n.id AS id ORDER BY id"
            groups_query = (
                f"MATCH (r:{RESOLVED_ENTITY_LABEL}) RETURN r.description AS description"
            )

            await _ingest(graph, "doc-plain", "k0")
            await _ingest(graph, "doc-prefixed", "k1")

            items = await _pending(graph)
            assert len(items) == 1
            assert card_names(items[0]) == set(names)
            asked = [
                (item.item_id, [card["name"] for card in cards(item)]) for item in items
            ]

            await _answer(graph, items[0], names)

            assert await _active_matches(store, label, *names) == 1
            assert await _pending(graph) == []
            first_entities = await store.execute_read(entities_query, {})
            first_groups = await store.execute_read(groups_query, {})
            assert first_groups == [
                {"description": "Mathematician. | Writer on engines."}
            ]

            await graph.purge_document("doc-plain")
            await graph.purge_document("doc-prefixed")
            await _ingest(graph, "doc-plain", "k0")
            await _ingest(graph, "doc-prefixed", "k1")

            again = await _pending(graph)
            assert [
                (item.item_id, [card["name"] for card in cards(item)]) for item in again
            ] == asked
            await _answer(graph, again[0], names)

            assert await store.execute_read(entities_query, {}) == first_entities
            assert await store.execute_read(groups_query, {}) == first_groups
            assert await _active_matches(store, label, *names) == 1

            match = (await graph.list_matches())[0]
            await graph.deactivate_match(match.match_id)

            assert await _active_matches(store, label, *names) == 0
            assert await _keep_apart(store, label, *names) == 1

    async def test_none_answer_keeps_names_apart_without_asking_again(self) -> None:
        """An empty answer writes no block and the pair is not asked again."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            names = ["Ada Lovelace", "Dr. Ada Lovelace"]
            graph = await _open(store, label, names, client_work=True)

            await _ingest(graph, "doc-plain", "k0")
            await _ingest(graph, "doc-prefixed", "k1")
            await _answer(graph, (await _pending(graph))[0], [])

            assert await _keep_apart(store, label, *names) == 0
            assert await _active_matches(store, label, *names) == 0

            await _ingest(graph, "doc-again", "k1")

            # The second mention of the later name is asked as a name first. Once
            # its mentions are one group, the earlier none answer still holds.
            (name_item,) = await _pending(graph)
            assert name_item.item_id.startswith("name:")
            outcome = await submit_groups(graph, name_item, [[1, 2]])
            assert outcome.accepted == 1

            assert await _pending(graph) == []
            assert await _active_matches(store, label, *names) == 0

    async def test_third_form_after_none_is_asked_and_can_match(self) -> None:
        """A new form of the name gets its own question after an earlier none."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            names = ["Ada Lovelace", "Dr. Ada Lovelace", "Lady Ada Lovelace"]
            graph = await _open(store, label, names, client_work=True)

            await _ingest(graph, "doc-plain", "k0")
            await _ingest(graph, "doc-prefixed", "k1")
            await _answer(graph, (await _pending(graph))[0], [])

            await _ingest(graph, "doc-third", "k2")

            items = await _pending(graph)
            assert len(items) == 1
            item = items[0]
            assert card_names(item) == set(names)

            await _answer(graph, item, names[1:])

            assert (
                await _active_matches(
                    store, label, "Lady Ada Lovelace", "Dr. Ada Lovelace"
                )
                == 1
            )
            assert await _pending(graph) == []

    async def test_submitted_extraction_asks_about_a_similar_name(self) -> None:
        """Entities saved from client extraction are asked about on submission."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph = await Graph.open(
                schema=_schema(label),
                graph_store=store,
                embedder=_NameEmbedder(),
                extraction_settings=ExtractionSettings(mode="llm", client_work=True),
            )
            names = ["Ada Lovelace", "Dr. Ada Lovelace"]
            texts = [
                "Ada Lovelace wrote the first program notes.",
                "A letter was signed by Dr. Ada Lovelace.",
            ]
            await graph.add(
                documents=[
                    _document("doc-plain", texts[0]),
                    _document("doc-prefixed", texts[1]),
                ]
            )
            work = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
            results = []
            for name, text in zip(names, texts, strict=True):
                item = next(
                    item for item in work.items if text in str(item.input["text"])
                )
                results.append(
                    WorkResult(
                        item_id=item.item_id,
                        content_version=item.content_version,
                        output={
                            "entities": [{"label": label, "text": name}],
                            "relations": [],
                        },
                    )
                )

            outcome = await graph.submit_work_results(
                PendingWorkKind.EXTRACTION, results
            )

            assert outcome.accepted == 2
            assert _asked_pairs(await _pending(graph)) == {frozenset(names)}

    async def test_update_asks_about_a_name_the_new_version_brings(self) -> None:
        """An entity saved by a document update is asked about."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            names = ["Ada Lovelace", "Dr. Ada Lovelace", "Grace Hopper"]
            graph = await _open(store, label, names, client_work=True)
            await _ingest(graph, "doc-plain", "k0")
            await _ingest(graph, "doc-changing", "k2")
            assert await _pending(graph) == []

            await graph.update("doc-changing", document=_document("doc-changing", "k1"))

            assert _asked_pairs(await _pending(graph)) == {frozenset(names[:2])}

    async def test_update_asks_past_candidates_that_lost_their_evidence(self) -> None:
        """A live candidate is asked about even when retired ones rank above it."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            retired = ["Marta Quill", "Hugo Pemberton", "Iris Varela"]
            kept = "Tobias Wren"
            new = "Nadia Okafor"
            graph = await _open(store, label, [*retired, kept, new], client_work=True)
            await _ingest(graph, "doc-retiring", "k0 k1 k2")
            await _ingest(graph, "doc-keeping", "k3")
            assert await _pending(graph) == []

            await graph.update("doc-retiring", document=_document("doc-retiring", "k4"))

            items = await _pending(graph)
            assert _asked_pairs(items) == {frozenset((new, kept))}
            item = _question_with(items, new, kept)
            await _answer(graph, item, [new, kept])

            assert await _active_matches(store, label, new, kept) == 1

    async def test_two_names_for_one_thing_in_one_document_ask_once(self) -> None:
        """Two new names of one thing in one job share a single question."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            names = ["Ada Lovelace", "Dr. Ada Lovelace"]
            graph = await _open(store, label, names, client_work=True)

            await _ingest(graph, "doc-both", "k0 k1")

            items = await _pending(graph)
            assert len(items) == 1
            item = items[0]
            assert card_names(item) == set(names)

            await _answer(graph, item, names)

            assert await _active_matches(store, label, *names) == 1
            assert await _pending(graph) == []

    async def test_unknown_list_number_is_refused_and_others_are_saved(self) -> None:
        """A bad number or a malformed answer is refused, and a later one is saved."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            names = [
                "Ada Lovelace",
                "Dr. Ada Lovelace",
                "Grace Hopper",
                "Dr. Grace Hopper",
            ]
            graph = await _open(store, label, names, client_work=True)

            await _ingest(graph, "doc-ada", "k0")
            await _ingest(graph, "doc-grace", "k2")
            await _ingest(graph, "doc-dr-ada", "k1")
            await _ingest(graph, "doc-dr-grace", "k3")
            question = (await _pending(graph))[0]

            outcome = await graph.submit_work_results(
                PendingWorkKind.MATCH_VERIFICATION,
                [
                    WorkResult(
                        item_id=question.item_id,
                        content_version=question.content_version,
                        output={"groups": [[1], [5]], "uncertain": []},
                    )
                ],
            )

            assert outcome.accepted == 0
            assert [(error.item_id, error.path) for error in outcome.errors] == [
                (question.item_id, "output")
            ]
            assert [item.item_id for item in await _pending(graph)] == [
                question.item_id
            ]

            outcome = await graph.submit_work_results(
                PendingWorkKind.MATCH_VERIFICATION,
                [
                    WorkResult(
                        item_id=question.item_id,
                        content_version=question.content_version,
                        output={"groups": "1", "uncertain": []},
                    )
                ],
            )

            assert outcome.accepted == 0
            assert [(error.item_id, error.path) for error in outcome.errors] == [
                (question.item_id, "output")
            ]
            assert [item.item_id for item in await _pending(graph)] == [
                question.item_id
            ]

            first_two = sorted(card_names(question))[:2]
            joined = await submit_groups(
                graph, question, sorted_together(question, first_two)
            )
            assert joined.accepted == 1
            assert await _match_total(store, label) == 1

    async def test_server_llm_answers_and_failure_leaves_question_pending(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A server LLM writes its matches, and a failed call leaves the job done."""
        fake = configure_server_model(monkeypatch, join_first_two)
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            names = [
                "Ada Lovelace",
                "Dr. Ada Lovelace",
                "Grace Hopper",
                "Dr. Grace Hopper",
            ]
            graph = await _open(store, label, names, client_work=False)

            await _ingest(graph, "doc-ada", "k0")
            await _ingest(graph, "doc-dr-ada", "k1")

            assert await _active_matches(store, label, *names[:2]) == 1
            assert await _pending(graph) == []

            fake.fail = True
            await _ingest(graph, "doc-grace", "k2")
            await _ingest(graph, "doc-dr-grace", "k3")

            items = await _pending(graph)
            assert len(items) == 1
            assert {"Dr. Grace Hopper", "Grace Hopper"} <= card_names(items[0])
            assert await _active_matches(store, label, *names[2:]) == 0
            status = await graph.document_run_status("doc-dr-grace")
            assert status is not None
            assert status.state is DocumentRunState.COMPLETE

            await graph.consolidate(apply=True)

            (after,) = await _pending(graph)
            assert {"Dr. Grace Hopper", "Grace Hopper"} <= card_names(after)

            fake.fail = False
            with monkeypatch.context() as broken:
                broken.setattr(
                    name_groups,
                    "write_matches_and_rebuild",
                    _fail_write,
                )
                report = await graph.consolidate(apply=True)

            assert report.failures
            assert await _active_matches(store, label, *names[2:]) == 0

            await graph.consolidate(apply=True)

            assert await _active_matches(store, label, *names[2:]) == 1
            assert await _pending(graph) == []

    async def test_reevaluation_answer_moves_a_join_to_another_candidate(
        self,
    ) -> None:
        """A re-evaluation answer that names another candidate replaces the join."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph, item = await _reevaluated_fair(store, label)

            outcome = await _same(graph, item, ["Fair of 1838"])
            assert outcome.accepted == 1

            assert await _pending(graph) == []
            (fair,) = await raw_ids(store, label, "Fair")
            (old,) = await raw_ids(store, label, "Fair of 1837")
            (new,) = await raw_ids(store, label, "Fair of 1838")
            groups = await read_entity_groups(store, [fair, old, new])
            assert set(groups[fair].member_ids) == {fair, new}
            assert groups[old].member_ids == [old]

    async def test_reevaluation_answer_that_cannot_join_saves_nothing(self) -> None:
        """A re-evaluation answer joining forms with different numbers is refused."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            graph, item = await _reevaluated_fair(store, label)
            ids = [
                *await raw_ids(store, label, "Fair"),
                *await raw_ids(store, label, "Fair of 1837"),
                *await raw_ids(store, label, "Fair of 1838"),
                *await raw_ids(store, label, "Fair of 1839"),
            ]
            before = await read_entity_groups(store, ids)

            outcome = await _same(graph, item, ["Fair of 1838", "Fair of 1839"])
            assert outcome.accepted == 0
            assert [error.path for error in outcome.errors] == ["output"]

            listed = await _pending(graph)
            assert [question.item_id for question in listed] == [item.item_id]
            assert await read_entity_groups(store, ids) == before
