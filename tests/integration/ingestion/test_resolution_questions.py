"""Integration tests for match questions asked after each job commits."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from typing import cast
from uuid import uuid4

import pytest

from agrag.common.data_models.client_work import (
    PendingWorkItem,
    PendingWorkKind,
    WorkResult,
)
from agrag.common.data_models.document_run import DocumentRunState
from agrag.common.data_models.graph_schema import EntityType, GraphSchema, RelationType
from agrag.cypher.entities import validate_identifier
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore
from agrag.ingestion import _resolution_maintenance
from agrag.ingestion.client_work.enrichment import source_document_keys
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.llm import baml_client
from tests.integration._backend import isolated_test_store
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
    "Ines Varela": [0.88, 0.0, 0.0, 0.475],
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


@dataclass
class _Reply:
    """One answer in the shape the BAML client returns."""

    question_id: str
    same: list[int]


class _FakeSelectSameEntities:
    """Stands in for the generated BAML client and answers the first candidate."""

    def __init__(self) -> None:
        self.fail = False

    async def SelectSameEntities(  # noqa: N802
        self, inputs: list[dict[str, object]], descriptions: object, options: object
    ) -> list[_Reply]:
        """Answer every question with its first candidate, or raise when failing."""
        if self.fail:
            raise RuntimeError("model unavailable")
        return [
            _Reply(question_id=str(item["question_id"]), same=[1]) for item in inputs
        ]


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


def _asking_name(item: PendingWorkItem) -> str:
    """Return the name of the entity that a pending question asks about."""
    entity = cast(dict[str, object], item.input["entity"])
    return str(entity["name"])


def _candidate_names(item: PendingWorkItem) -> set[str]:
    """Return the names on a pending question's list."""
    candidates = cast(list[dict[str, object]], item.input["candidates"])
    return {str(candidate["name"]) for candidate in candidates}


def _item_for(items: list[PendingWorkItem], entity_name: str) -> PendingWorkItem:
    """Return the pending question that one entity asks."""
    return next(item for item in items if _asking_name(item) == entity_name)


def _asked_pairs(items: list[PendingWorkItem]) -> set[frozenset[str]]:
    """Return the name pairs of the pending questions, whichever side asks."""
    return {
        frozenset((_asking_name(item), name))
        for item in items
        for name in _candidate_names(item)
    }


def _number_of(item: PendingWorkItem, candidate_name: str) -> int:
    """Return the list number that one candidate has on a question."""
    candidates = cast(list[dict[str, object]], item.input["candidates"])
    return next(
        cast(int, candidate["number"])
        for candidate in candidates
        if candidate["name"] == candidate_name
    )


async def _answer(graph: Graph, item: PendingWorkItem, same: list[int]) -> None:
    """Submit one list answer and check that it was accepted."""
    outcome = await graph.submit_work_results(
        PendingWorkKind.MATCH_VERIFICATION,
        [
            WorkResult(
                item_id=item.item_id,
                content_version=item.content_version,
                output={"same": same},
            )
        ],
    )
    assert outcome.accepted == 1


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
        """The later name asks once, and its answer joins the two names."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            names = ["Ada Lovelace", "Dr. Ada Lovelace"]
            graph = await _open(store, label, names, client_work=True)

            await _ingest(graph, "doc-plain", "k0")
            await _ingest(graph, "doc-prefixed", "k1")

            items = await _pending(graph)
            assert len(items) == 1
            assert _asking_name(items[0]) == "Dr. Ada Lovelace"
            assert _candidate_names(items[0]) == {"Ada Lovelace"}
            assert await source_document_keys(
                "match_verification", store, {"item_id": items[0].item_id}
            ) == {"doc-plain", "doc-prefixed"}

            await _answer(graph, items[0], [1])

            assert await _active_matches(store, label, *names) == 1
            assert await _pending(graph) == []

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
            assert _asking_name(item) == "Lady Ada Lovelace"
            assert _candidate_names(item) == {"Ada Lovelace", "Dr. Ada Lovelace"}

            await _answer(graph, item, [_number_of(item, "Dr. Ada Lovelace")])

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
            retired = ["Marta Quill", "Hugo Pemberton", "Ines Varela"]
            kept = "Tobias Wren"
            new = "Nadia Okafor"
            graph = await _open(store, label, [*retired, kept, new], client_work=True)
            await _ingest(graph, "doc-retiring", "k0 k1 k2")
            await _ingest(graph, "doc-keeping", "k3")
            assert await _pending(graph) == []

            await graph.update("doc-retiring", document=_document("doc-retiring", "k4"))

            items = await _pending(graph)
            assert _asked_pairs(items) == {frozenset((new, kept))}
            item = _item_for(items, new)
            await _answer(graph, item, [_number_of(item, kept)])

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
            assert {_asking_name(item), *_candidate_names(item)} == set(names)

            await _answer(graph, item, [1])

            assert await _active_matches(store, label, *names) == 1
            assert await _pending(graph) == []

    async def test_unknown_list_number_is_refused_and_others_are_saved(self) -> None:
        """A bad number or a malformed answer refuses only its own question."""
        async with isolated_test_store() as (store, _):
            label = validate_identifier(f"Person_{uuid4().hex[:8]}")
            names = [
                "Ada Lovelace",
                "Dr. Ada Lovelace",
                "Grace Hopper",
                "Dr. Grace Hopper",
                "Lady Ada Lovelace",
            ]
            graph = await _open(store, label, names, client_work=True)

            await _ingest(graph, "doc-ada", "k0")
            await _ingest(graph, "doc-grace", "k2")
            await _ingest(graph, "doc-dr-ada", "k1")
            await _ingest(graph, "doc-dr-grace", "k3")
            ada = _item_for(await _pending(graph), "Dr. Ada Lovelace")
            grace = _item_for(await _pending(graph), "Dr. Grace Hopper")

            outcome = await graph.submit_work_results(
                PendingWorkKind.MATCH_VERIFICATION,
                [
                    WorkResult(
                        item_id=ada.item_id,
                        content_version=ada.content_version,
                        output={"same": [5]},
                    ),
                    WorkResult(
                        item_id=grace.item_id,
                        content_version=grace.content_version,
                        output={"same": [1]},
                    ),
                ],
            )

            assert outcome.accepted == 1
            assert [(error.item_id, error.path) for error in outcome.errors] == [
                (ada.item_id, "output")
            ]
            assert (
                await _active_matches(store, label, "Grace Hopper", "Dr. Grace Hopper")
                == 1
            )
            assert [item.item_id for item in await _pending(graph)] == [ada.item_id]

            await _ingest(graph, "doc-lady-ada", "k4")
            lady = _item_for(await _pending(graph), "Lady Ada Lovelace")

            outcome = await graph.submit_work_results(
                PendingWorkKind.MATCH_VERIFICATION,
                [
                    WorkResult(
                        item_id=ada.item_id,
                        content_version=ada.content_version,
                        output={"same": "1"},
                    ),
                    WorkResult(
                        item_id=lady.item_id,
                        content_version=lady.content_version,
                        output={"same": []},
                    ),
                ],
            )

            assert outcome.accepted == 1
            assert [(error.item_id, error.path) for error in outcome.errors] == [
                (ada.item_id, "output")
            ]
            assert [item.item_id for item in await _pending(graph)] == [ada.item_id]

    async def test_server_llm_answers_and_failure_leaves_question_pending(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A server LLM writes its matches, and a failed call leaves the job done."""
        monkeypatch.setenv(
            "EXTRACTION_LLM_CLIENTS",
            json.dumps(
                [
                    {
                        "name": "dummy",
                        "provider": "openai-generic",
                        "model": "dummy-model",
                        "base_url": "http://127.0.0.1:9/v1",
                        "api_key": "dummy",
                    }
                ]
            ),
        )
        fake = _FakeSelectSameEntities()
        monkeypatch.setattr(baml_client, "b", fake)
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
            assert [_asking_name(item) for item in items] == ["Dr. Grace Hopper"]
            assert await _active_matches(store, label, *names[2:]) == 0
            status = await graph.document_run_status("doc-dr-grace")
            assert status is not None
            assert status.state is DocumentRunState.COMPLETE

            await graph.consolidate(apply=True)

            assert _asked_pairs(await _pending(graph)) == _asked_pairs(items)

            fake.fail = False
            with monkeypatch.context() as broken:
                broken.setattr(
                    _resolution_maintenance,
                    "write_matches_and_rebuild",
                    _fail_write,
                )
                report = await graph.consolidate(apply=True)

            assert report.failures
            assert await _active_matches(store, label, *names[2:]) == 0

            await graph.consolidate(apply=True)

            assert await _active_matches(store, label, *names[2:]) == 1
            assert await _pending(graph) == []
