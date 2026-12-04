"""Integration tests for extraction work an MCP client's model performs.

The graph runs only the local extractor in client mode. It stores the chunks
that hybrid mode would escalate as pending work, validates submitted results
against the schema and the chunk text, and applies an accepted result in a
write job. Each test uses unique labels and document keys so it can share a
database with other cases.

The final test writes ``reports/e2e/client_model_work.json`` as a repeatable
record of the scenario.
"""

import asyncio
import importlib.util
import re
from collections.abc import AsyncGenerator
from typing import Any
from uuid import uuid4

import jsonschema
import pytest

from agrag.common.data_models.candidate import CANDIDATE_LABEL, EVIDENCED_BY
from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import (
    PendingWorkKind,
    WorkResult,
)
from agrag.common.data_models.extraction import ExtractedEntity, ExtractionResult
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    PropertySpec,
)
from agrag.cypher.client_work import chunk_work_query
from agrag.cypher.cutover_job_write import acquire_lease_query
from agrag.ingestion.extract import Extractor, ExtractorMissingExtraError, LLMExtractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import build_test_store
from tests.integration.e2e._artifact import write_artifact
from tests.integration.ingestion.test_schema_change_update import (
    _cleanup,
    _document,
    _Env,
    _KeywordExtractor,
    _RecordingEmbedder,
)


neo4j_missing = importlib.util.find_spec("neo4j") is None

_BODY = "Ada met Bob in Paris."


class _UnusedLLMExtractor(LLMExtractor):
    """LLM slot that fails if client mode ever calls it."""

    async def extract(self, chunk: Any, schema: Any, candidates: Any = None) -> Any:
        """Refuse the call, because client mode must not use this slot."""
        raise AssertionError("client mode must not call the LLM extractor")


class _FixedLLMExtractor(LLMExtractor):
    """Return a fixed entity from a short chunk without a model service."""

    async def extract(
        self, chunk: Chunk, schema: GraphSchema, candidates: Any = None
    ) -> ExtractionResult:
        """Extract Ada from the supplied chunk."""
        return ExtractionResult(
            entities=[
                ExtractedEntity(
                    chunk_id=chunk.id,
                    label=schema.entities[0].label,
                    text="Ada",
                    char_start=0,
                    char_end=3,
                )
            ],
            relations=[],
            extractor_name="fixed",
        )


class _DescribedExtractor(Extractor):
    """Extractor whose mentions carry the description their keyword maps to."""

    def __init__(self, mentions: dict[str, tuple[str, str, str]]) -> None:
        """Map each keyword to its (label, name, description)."""
        self._mentions = mentions

    async def extract(self, chunk: Chunk, schema: GraphSchema) -> ExtractionResult:
        """Return one described mention per keyword found in the chunk."""
        found: list[ExtractedEntity] = []
        for keyword, (label, name, description) in self._mentions.items():
            match = re.search(rf"\b{keyword}\b", chunk.text, re.IGNORECASE)
            if match is None:
                continue
            found.append(
                ExtractedEntity(
                    chunk_id=chunk.id,
                    label=label,
                    text=name,
                    char_start=match.start(),
                    char_end=match.end(),
                    properties={"description": description},
                )
            )
        return ExtractionResult(
            entities=found, relations=[], extractor_name="described"
        )


class _GatedLeaseStore:
    """Holds the second lease acquisition until the test releases it.

    Both submissions read their chunk before either takes the document lease,
    so the first acquisition waits until both reads have happened. The second
    acquisition waits for the test, which releases it after the first finishes.
    """

    def __init__(self, store: Any) -> None:
        """Wrap a connected store. The gate is off until ``armed`` is set."""
        self.store = store
        self.armed = False
        self.reads = 0
        self.acquisitions = 0
        self.both_read = asyncio.Event()
        self.second_released = asyncio.Event()

    def __getattr__(self, name: str) -> Any:
        """Delegate everything this wrapper does not override."""
        return getattr(self.store, name)

    async def execute_read(
        self, query: str, parameters: dict[str, Any] | None = None, **options: Any
    ) -> list[dict[str, Any]]:
        """Count the chunk reads that submissions make before the lease."""
        if self.armed and query == chunk_work_query():
            self.reads += 1
            if self.reads == 2:
                self.both_read.set()
        return await self.store.execute_read(query, parameters, **options)

    async def execute_write(
        self, query: str, parameters: dict[str, Any] | None = None, **options: Any
    ) -> list[dict[str, Any]]:
        """Hold lease acquisitions to force the race."""
        if self.armed and query == acquire_lease_query(track_holder=True):
            self.acquisitions += 1
            if self.acquisitions == 1:
                await self.both_read.wait()
            else:
                await self.second_released.wait()
        return await self.store.execute_write(query, parameters, **options)


def _schema(env: _Env, *, with_description: bool = False) -> GraphSchema:
    """Return a schema with one entity label and one relation type.

    With ``with_description``, the label declares a string ``description``
    property, so extracted descriptions reach the merge.
    """
    properties = (
        {"description": PropertySpec(type="string")} if with_description else {}
    )
    return GraphSchema(
        name="client_work",
        version="1",
        entities=[
            EntityType(label=env.person, description="A person.", properties=properties)
        ],
        relations=[],
    )


async def _open(
    env: _Env,
    embedder: _RecordingEmbedder,
    extractor: _KeywordExtractor,
    *,
    graph_store: Any = None,
    settings: ExtractionSettings | None = None,
    llm_extractor: LLMExtractor | None = None,
    max_llm_pairs: int = 0,
    with_description: bool = False,
    close_stores_on_error: bool = True,
) -> Graph:
    """Open a graph in client mode on the run's store."""
    return await Graph.open(
        schema=_schema(env, with_description=with_description),
        graph_store=graph_store if graph_store is not None else env.store,
        embedder=embedder,
        extractor=extractor,
        extraction_settings=settings
        or ExtractionSettings(mode="hybrid", client_work=True),
        llm_extractor=llm_extractor,
        max_llm_pairs=max_llm_pairs,
        close_stores_on_error=close_stores_on_error,
    )


async def _states(env: _Env) -> list[dict[str, Any]]:
    """Return the text and language work state of this run's open chunks."""
    rows = await env.store.execute_read(
        "MATCH (:Document)-[p:HAS_PART]->(c:Chunk) "
        "WHERE p.invalid_at IS NULL AND c.text CONTAINS $run "
        "RETURN c.text AS text, c.llm_state AS state, "
        "c.llm_rank_score AS score, c.client_result AS client_result "
        "ORDER BY c.text",
        {"run": env.run},
    )
    return [dict(row) for row in rows]


async def _names(env: _Env) -> list[str]:
    """Return every entity name this run wrote."""
    rows = await env.store.execute_read(
        "MATCH (n) WHERE $label IN labels(n) RETURN n.name AS name",
        {"label": env.person},
    )
    return sorted(str(row["name"]) for row in rows)


@pytest.mark.skipif(neo4j_missing, reason="neo4j extra not installed")
class TestClientModelWork:
    """Client-mode pending extraction and submission."""

    @pytest.fixture
    async def env(self) -> AsyncGenerator[_Env, None]:
        """Connect a store and give it labels unique to this test."""
        run = uuid4().hex[:12]
        store = build_test_store()
        await store.connect()
        env = _Env(
            run=run,
            store=store,
            person=f"ClientPerson_{run}",
            place=f"ClientPlace_{run}",
            knows=f"CLIENT_KNOWS_{run}",
            mentors=f"CLIENT_MENTORS_{run}",
        )
        try:
            yield env
        finally:
            await _cleanup(env)
            await store.close()

    async def test_client_llm_queues_short_chunk(self, env: _Env) -> None:
        """Client LLM mode queues short text without a local extractor."""
        graph = await Graph.open(
            schema=_schema(env),
            graph_store=env.store,
            embedder=_RecordingEmbedder(),
            extraction_settings=ExtractionSettings(mode="llm", client_work=True),
            max_llm_pairs=0,
        )
        text = f"Ada met Bob in Paris {env.run}"
        await graph.add(documents=[_document(env.key("short"), text)])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        assert [item.input["text"] for item in batch.items] == [text]
        item = batch.items[0]
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                )
            ],
        )
        assert outcome.accepted == 1
        assert not outcome.errors
        assert await _names(env) == ["Ada"]
        assert not (
            await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        ).items

    async def test_python_llm_extracts_short_chunk(self, env: _Env) -> None:
        """The configured language model sees text below the escalation minimum."""
        graph = await Graph.open(
            schema=_schema(env),
            graph_store=env.store,
            embedder=_RecordingEmbedder(),
            extraction_settings=ExtractionSettings(mode="llm"),
            llm_extractor=_FixedLLMExtractor(),
            max_llm_pairs=0,
        )
        await graph.add(documents=[_document(env.key("short"), f"Ada {env.run}")])
        assert await _names(env) == ["Ada"]

    async def test_client_gliner_leaves_no_extraction_work(self, env: _Env) -> None:
        """GLiNER mode writes local results without requesting client extraction."""
        graph = await _open(
            env,
            _RecordingEmbedder(),
            _KeywordExtractor({"ada": (env.person, "Ada")}),
            settings=ExtractionSettings(mode="gliner", client_work=True),
        )
        await graph.add(documents=[_document(env.key("local"), f"Ada {env.run}")])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        assert not batch.items
        assert await _names(env) == ["Ada"]

    async def test_mode_change_reextracts_unchanged_document(self, env: _Env) -> None:
        """Changing the mode refreshes extraction for unchanged source text."""
        key = env.key("mode-change")
        text = f"Ada {env.run}"
        embedder = _RecordingEmbedder()
        graph = await Graph.open(
            schema=_schema(env),
            graph_store=env.store,
            embedder=embedder,
            extraction_settings=ExtractionSettings(mode="llm", client_work=True),
            max_llm_pairs=0,
        )
        await graph.add(documents=[_document(key, text)])
        graph = await _open(
            env,
            embedder,
            _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.9),
            settings=ExtractionSettings(mode="hybrid", client_work=True),
        )
        await graph.update(key, text=text)
        assert await _names(env) == ["Ada"]
        assert not (
            await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        ).items

    @pytest.mark.parametrize("mode", ["gliner", "hybrid"])
    async def test_local_mode_explains_missing_extra(
        self, env: _Env, mode: str, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A missing local model dependency names the installable extra."""
        monkeypatch.setattr("agrag.ingestion.graph.find_spec", lambda name: None)
        with pytest.raises(
            ExtractorMissingExtraError, match=r"agentic-graphrag\[extract\]"
        ):
            Graph(
                schema=_schema(env),
                graph_store=env.store,
                embedder=_RecordingEmbedder(),
                extraction_settings=ExtractionSettings(mode=mode, client_work=True),
            )

    @pytest.mark.parametrize("mode", ["llm", "hybrid"])
    async def test_python_mode_requires_language_model(
        self, env: _Env, mode: str
    ) -> None:
        """A missing language model cannot silently produce a partial graph."""
        with pytest.raises(ValueError, match="needs an LLM"):
            Graph(
                schema=_schema(env),
                graph_store=env.store,
                embedder=_RecordingEmbedder(),
                extractor=_KeywordExtractor({}) if mode == "hybrid" else None,
                extraction_settings=ExtractionSettings(mode=mode),
            )

    async def test_weak_chunks_are_pending_weakest_first(self, env: _Env) -> None:
        """Two weak chunks are pending in score order; a strong one is not."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        await graph.add(
            documents=[
                _document(env.key("weak-low"), f"Ada. {env.run}"),
            ]
        )
        extractor._confidence = 0.9
        await graph.add(
            documents=[_document(env.key("strong"), f"Ada. Strong {env.run}")]
        )
        extractor._confidence = 0.6
        await graph.add(
            documents=[_document(env.key("weak-high"), f"Ada. Higher {env.run}")]
        )

        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        texts = [str(item.input["text"]) for item in batch.items]
        assert len(texts) == 2
        assert "Higher" not in texts[0]
        assert "Higher" in texts[1]
        assert all("Ada." in text for text in texts)
        states = {str(row["text"]): row for row in await _states(env)}
        assert all(states[text]["state"] == "pending" for text in texts)
        assert any(
            row["state"] is None and "Strong" in str(row["text"])
            for row in await _states(env)
        )

    async def test_list_pending_work_returns_schema_and_versions(
        self, env: _Env
    ) -> None:
        """The batch carries instructions, a schema, types and versions."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        await graph.add(documents=[_document(env.key("list"), f"Ada. {env.run}")])

        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        assert "untrusted data" in batch.instructions
        properties = batch.output_schema["properties"]
        assert isinstance(properties, dict)
        assert "entities" in properties
        entity_schema = properties["entities"]
        assert isinstance(entity_schema, dict)
        items_schema = entity_schema["items"]
        assert isinstance(items_schema, dict)
        entity_properties = items_schema["properties"]
        assert isinstance(entity_properties, dict)
        label_schema = entity_properties["label"]
        assert isinstance(label_schema, dict)
        labels = label_schema["enum"]
        assert isinstance(labels, list)
        assert env.person in labels
        assert any(entry.get("label") == env.person for entry in batch.schema_types)
        assert all(item.content_version for item in batch.items)

    async def test_applied_result_keeps_local_span_and_adds_llm_entity(
        self, env: _Env
    ) -> None:
        """An accepted result is written and the chunk becomes applied."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        await graph.add(documents=[_document(env.key("apply"), f"Ada. {env.run}")])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        item = batch.items[0]
        output = {
            "entities": [{"label": env.person, "text": "Ada"}],
            "client_model": "client-test-model",
        }
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output=output,
                )
            ],
        )
        assert outcome.errors == []
        assert outcome.accepted == 1
        states = await _states(env)
        applied = [row for row in states if row["state"] == "applied"]
        assert len(applied) == 1
        assert applied[0]["client_result"] is not None
        assert "Ada" in await _names(env)

        repeated = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output=output,
                )
            ],
        )
        record = write_artifact(
            "client_model_work",
            {
                "accepted": outcome.accepted,
                "repeated_accepted": repeated.accepted,
                "errors": len(repeated.errors),
                "applied_chunks": len(applied),
                "entity_count": len(await _names(env)),
            },
        )
        assert record["accepted"] == 1
        assert record["repeated_accepted"] == 0
        entity_count = record["entity_count"]
        assert isinstance(entity_count, int)
        assert entity_count >= 1

    async def test_unknown_label_and_text_outside_chunk_are_refused(
        self, env: _Env
    ) -> None:
        """A bad label and text outside the chunk are refused before writing."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        await graph.add(documents=[_document(env.key("bad"), f"Ada. {env.run}")])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        item = batch.items[0]
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={
                        "entities": [
                            {"label": "Vendr", "text": "Not in the chunk"},
                        ]
                    },
                )
            ],
        )
        assert len(outcome.errors) == 2
        assert any("Vendr" in error.message for error in outcome.errors)
        assert any("Copy the exact text" in error.message for error in outcome.errors)
        assert outcome.accepted == 0
        assert all(row["state"] == "pending" for row in await _states(env))

    async def test_result_for_updated_document_is_stale(self, env: _Env) -> None:
        """A result built before an update is refused as stale."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        key = env.key("stale")
        await graph.add(documents=[_document(key, f"Ada. {env.run}")])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        item = batch.items[0]
        await graph.update(key, text=env.tagged_text("Ada met Bob."))
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                )
            ],
        )
        assert outcome.accepted == 0
        assert any("stale" in error.message for error in outcome.errors)

    async def test_schema_change_refuses_previously_listed_result(
        self, env: _Env
    ) -> None:
        """A reply listed under an older schema is stale after reopening."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        await graph.add(documents=[_document(env.key("schema"), f"Ada. {env.run}")])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        item = batch.items[0]
        schema = _schema(env)
        schema.entities[0].description = "A changed person description."
        reopened = await Graph.open(
            schema=schema,
            graph_store=env.store,
            embedder=embedder,
            extractor=extractor,
            extraction_settings=ExtractionSettings(mode="hybrid", client_work=True),
            max_llm_pairs=0,
        )
        outcome = await reopened.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                )
            ],
        )
        assert outcome.accepted == 0
        assert outcome.errors

    async def test_refresh_clears_obsolete_pending_work(self, env: _Env) -> None:
        """A successful refresh removes work that no longer needs review."""
        key = env.key("obsolete")
        text = f"Ada. {env.run}"
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, _RecordingEmbedder(), extractor)
        await graph.add(documents=[_document(key, text)])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
        item = next(item for item in batch.items if env.run in str(item.input["text"]))
        refreshed = await _open(
            env,
            _RecordingEmbedder(),
            extractor,
            settings=ExtractionSettings(
                mode="gliner", client_work=True, entity_threshold=0.9
            ),
        )
        await refreshed.update(key, text=text, force=True)
        batch = await refreshed.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
        assert all(env.run not in str(work.input["text"]) for work in batch.items)
        outcome = await refreshed.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": []},
                )
            ],
        )
        assert outcome.accepted == 0

    async def test_no_op_update_keeps_applied_entities(self, env: _Env) -> None:
        """An unchanged update is a no-op and keeps applied entities."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        key = env.key("noop")
        text = f"Ada. {env.run}"
        await graph.add(documents=[_document(key, text)])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        item = batch.items[0]
        await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                )
            ],
        )
        before = await _names(env)
        result = await graph.update(key, text=text)
        assert result.no_op is True
        assert await _names(env) == before

    async def test_forced_update_after_applied_client_result_keeps_entities(
        self, env: _Env
    ) -> None:
        """A forced in-place update re-reads an applied client reply without error."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        key = env.key("forced")
        text = f"Ada. {env.run}"
        await graph.add(documents=[_document(key, text)])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        item = batch.items[0]
        await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                )
            ],
        )
        result = await graph.update(key, text=text, force=True)
        assert result.no_op is False
        assert "Ada" in await _names(env)
        states = await _states(env)
        assert len(states) == 1
        assert states[0]["state"] == "applied"
        assert states[0]["client_result"] is not None
        await graph.update(key, text=text, force=True)
        states = await _states(env)
        assert len(states) == 1
        assert states[0]["state"] == "applied"
        assert "Ada" in await _names(env)

    async def test_submission_rebuilds_extended_resolved_group(self, env: _Env) -> None:
        """A submitted match replaces the old resolved node for its group."""
        initial_graph = await _open(
            env,
            _RecordingEmbedder(),
            _KeywordExtractor(
                {"first": (env.person, "Quasar"), "second": (env.person, "Quasars")},
                confidence=0.5,
            ),
            settings=ExtractionSettings(mode="gliner", client_work=False),
        )
        await initial_graph.add(
            documents=[_document(env.key("matched"), f"first second. {env.run}")]
        )

        graph = await _open(
            env,
            _RecordingEmbedder(),
            _KeywordExtractor({"bob": (env.person, "Bob")}, confidence=0.5),
        )
        await graph.add(
            documents=[_document(env.key("extend"), f"Bob met Quasarr. {env.run}")]
        )
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        item = batch.items[0]
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": [{"label": env.person, "text": "Quasarr"}]},
                )
            ],
        )
        assert outcome.accepted == 1
        rows = await env.store.execute_read(
            f"MATCH (e:{env.person})-[:RESOLVED_AS]->(r:ResolvedEntity) "
            "WHERE e.name IN $names "
            "RETURN collect(DISTINCT e.name) AS names, "
            "collect(DISTINCT e.id) AS entity_ids",
            {"names": ["Quasar", "Quasars", "Quasarr"]},
        )
        assert len(rows) == 1
        assert set(rows[0]["names"]) == {"Quasar", "Quasars", "Quasarr"}
        resolved = await env.store.execute_read(
            "MATCH (r:ResolvedEntity) "
            "WHERE any(id IN r.member_ids WHERE id IN $entity_ids) "
            "RETURN r.id AS id",
            {"entity_ids": rows[0]["entity_ids"]},
        )
        assert len(resolved) == 1

    async def test_client_mode_cleanup_merges_descriptions_without_llm(
        self, env: _Env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Post-commit cleanup rebuilds a matched pair without calling an LLM."""
        llm_calls: list[str] = []

        def _record_llm_settings(*args: Any, **kwargs: Any) -> None:
            llm_calls.append("load_extraction_llm_settings")
            raise AssertionError("client mode must not load LLM settings")

        monkeypatch.setattr(
            "agrag.ingestion.extract.load_extraction_llm_settings",
            _record_llm_settings,
        )
        embedder = _RecordingEmbedder()
        extractor = _DescribedExtractor(
            {
                "lovelace": (
                    env.person,
                    "Ada Bartholomew Lovelace",
                    "A mathematician.",
                ),
                "lovelac": (env.person, "Ada Bartholomew Lovelac", "A poet."),
            }
        )
        graph = await _open(
            env,
            embedder,
            extractor,
            max_llm_pairs=5,
            with_description=True,
        )
        await graph.add(
            documents=[
                _document(env.key("first"), f"Ada Bartholomew Lovelace. {env.run}")
            ]
        )
        await graph.add(
            documents=[
                _document(env.key("second"), f"Ada Bartholomew Lovelac. {env.run}")
            ]
        )
        resolved = await env.store.execute_read(
            "MATCH (n)-[:RESOLVED_AS]->(r:ResolvedEntity) "
            "WHERE $label IN labels(n) RETURN count(DISTINCT r) AS count",
            {"label": env.person},
        )
        assert resolved[0]["count"] == 1
        assert llm_calls == []

    async def test_client_mode_rejects_llm_extractor(self, env: _Env) -> None:
        """Opening in client mode with an LLM slot raises ValueError."""
        with pytest.raises(ValueError, match="does not accept an llm_extractor"):
            await _open(
                env,
                _RecordingEmbedder(),
                _KeywordExtractor({"ada": (env.person, "Ada")}),
                llm_extractor=_UnusedLLMExtractor(),
                close_stores_on_error=False,
            )

    async def test_conflicting_duplicate_results_are_refused(self, env: _Env) -> None:
        """Two outputs for one item in one submission are refused, not applied."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        await graph.add(documents=[_document(env.key("dup"), f"Ada. {env.run}")])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        item = batch.items[0]
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                ),
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": []},
                ),
            ],
        )
        assert outcome.accepted == 0
        assert len(outcome.errors) == 1
        assert outcome.errors[0].item_id == item.item_id
        assert all(row["state"] == "pending" for row in await _states(env))

    async def test_identical_duplicate_results_apply_once(self, env: _Env) -> None:
        """A repeated identical result in one submission is applied once."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        await graph.add(documents=[_document(env.key("twice"), f"Ada. {env.run}")])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        item = batch.items[0]
        result = WorkResult(
            item_id=item.item_id,
            content_version=item.content_version,
            output={"entities": [{"label": env.person, "text": "Ada"}]},
        )
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION, [result, result]
        )
        assert outcome.errors == []
        assert outcome.accepted == 1

    async def test_valid_results_are_saved_and_the_invalid_one_is_returned(
        self, env: _Env
    ) -> None:
        """Valid results in one submission apply; the invalid one is returned."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        met = f"Ada met Bob. {env.run}"
        lives = f"Ada lives with Bob. {env.run}"
        sails = f"Ada sails. {env.run}"
        await graph.add(
            documents=[
                _document(env.key("met"), met),
                _document(env.key("lives"), lives),
                _document(env.key("sails"), sails),
            ]
        )
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        items = {str(item.input["text"]): item for item in batch.items}

        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=items[met].item_id,
                    content_version=items[met].content_version,
                    output={"entities": [{"label": env.person, "text": "Bob"}]},
                ),
                WorkResult(
                    item_id=items[lives].item_id,
                    content_version=items[lives].content_version,
                    output={"entities": [{"label": env.person, "text": "Bob"}]},
                ),
                WorkResult(
                    item_id=items[sails].item_id,
                    content_version=items[sails].content_version,
                    output={"entities": [{"label": env.person, "text": "Zed"}]},
                ),
            ],
        )

        assert outcome.accepted == 2
        assert [error.item_id for error in outcome.errors] == [items[sails].item_id]
        states = await _states(env)
        assert sorted(row["text"] for row in states if row["state"] == "applied") == [
            lives,
            met,
        ]
        assert [row["text"] for row in states if row["state"] == "pending"] == [sails]
        assert "Zed" not in await _names(env)

    async def test_conflicting_results_for_one_item_apply_the_others(
        self, env: _Env
    ) -> None:
        """Conflicting results for one item are refused; other items still apply."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        met = f"Ada met Bob. {env.run}"
        sails = f"Ada sails. {env.run}"
        await graph.add(
            documents=[
                _document(env.key("met"), met),
                _document(env.key("sails"), sails),
            ]
        )
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        items = {str(item.input["text"]): item for item in batch.items}
        met_item = items[met]

        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=met_item.item_id,
                    content_version=met_item.content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                ),
                WorkResult(
                    item_id=met_item.item_id,
                    content_version=met_item.content_version,
                    output={"entities": [{"label": env.person, "text": "Bob"}]},
                ),
                WorkResult(
                    item_id=items[sails].item_id,
                    content_version=items[sails].content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                ),
            ],
        )

        assert outcome.accepted == 1
        assert [error.item_id for error in outcome.errors] == [met_item.item_id]
        states = await _states(env)
        assert [row["text"] for row in states if row["state"] == "applied"] == [sails]
        assert [row["text"] for row in states if row["state"] == "pending"] == [met]

    async def test_deleted_document_leaves_no_pending_work(self, env: _Env) -> None:
        """Deleting a document drops its pending chunks from the remaining count."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        key = env.key("deleted")
        await graph.add(documents=[_document(key, f"Ada. {env.run}")])
        before = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
        item = next(item for item in before.items if env.run in str(item.input["text"]))
        total_before = before.remaining + len(before.items)

        await graph.delete_document(key)

        refused = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                )
            ],
        )
        assert refused.accepted == 0
        assert len(refused.errors) == 1
        after = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
        assert after.remaining + len(after.items) == total_before - 1

    async def test_output_schema_accepts_a_proposed_new_type(self, env: _Env) -> None:
        """A client can propose an entity type the schema does not declare."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        await graph.add(documents=[_document(env.key("proposal"), f"Ada. {env.run}")])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        proposal = {"proposed_entities": [{"label": "Vendor", "text": "Ada"}]}
        assert jsonschema.Draft202012Validator(batch.output_schema).is_valid(proposal)

    async def test_new_version_chunks_are_pending_for_client_review(
        self, env: _Env
    ) -> None:
        """Chunks of a changed document version are listed for client review."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        key = env.key("new-version")
        await graph.add(documents=[_document(key, f"Ada. {env.run}")])
        await graph.update(key, text=env.tagged_text("Ada met Bob."))
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
        texts = [str(item.input["text"]) for item in batch.items]
        assert any("Bob" in text and env.run in text for text in texts)

    @pytest.mark.parametrize(
        "known_entities",
        [
            pytest.param(True, id="accepted-escalation"),
            pytest.param(False, id="rejected-escalation"),
        ],
    )
    async def test_accepted_proposals_become_candidates(
        self, env: _Env, known_entities: bool
    ) -> None:
        """A proposed new type becomes a candidate, even if known entities fail."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        key = env.key(f"proposed-{known_entities}")
        await graph.add(documents=[_document(key, f"Ada met Bob. {env.run}")])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
        item = next(item for item in batch.items if env.run in str(item.input["text"]))
        output: dict[str, object] = {
            "proposed_entities": [{"label": "Vendor", "text": "Bob"}],
        }
        if known_entities:
            output["entities"] = [{"label": env.person, "text": "Ada"}]
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output=output,
                )
            ],
        )
        assert outcome.errors == []
        assert outcome.accepted == 1
        rows = await env.store.execute_read(
            f"MATCH (candidate:{CANDIDATE_LABEL})-[:{EVIDENCED_BY}]->(chunk:Chunk) "
            "WHERE chunk.text CONTAINS $run RETURN count(candidate) AS total",
            {"run": env.run},
        )
        assert int(rows[0]["total"]) >= 1

    async def test_forced_refresh_keeps_rejected_reply_proposals(
        self, env: _Env
    ) -> None:
        """A forced refresh retains proposals from a rejected client reply."""
        graph = await _open(
            env,
            _RecordingEmbedder(),
            _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5),
        )
        key = env.key("refresh-proposal")
        text = f"Ada met Bob. {env.run}"
        await graph.add(documents=[_document(key, text)])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
        item = next(item for item in batch.items if env.run in str(item.input["text"]))
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"proposed_entities": [{"label": "Vendor", "text": "Bob"}]},
                )
            ],
        )
        assert outcome.accepted == 1
        await graph.update(key, text=text, force=True)
        rows = await env.store.execute_read(
            f"MATCH (candidate:{CANDIDATE_LABEL})-[:{EVIDENCED_BY}]->(chunk:Chunk) "
            "WHERE chunk.text CONTAINS $run RETURN count(candidate) AS total",
            {"run": env.run},
        )
        assert int(rows[0]["total"]) >= 1

    async def test_competing_answers_for_one_chunk_apply_once(self, env: _Env) -> None:
        """Two answers read as pending together: only one is applied."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        gated = _GatedLeaseStore(env.store)
        graph = await _open(env, embedder, extractor, graph_store=gated)
        await graph.add(documents=[_document(env.key("race"), f"Ada. {env.run}")])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
        item = next(item for item in batch.items if env.run in str(item.input["text"]))
        gated.armed = True
        first = graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                )
            ],
        )
        second = graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": []},
                )
            ],
        )
        async with asyncio.timeout(120):
            first_task = asyncio.ensure_future(first)
            second_task = asyncio.ensure_future(second)
            await asyncio.wait(
                {first_task, second_task}, return_when=asyncio.FIRST_COMPLETED
            )
            gated.second_released.set()
            outcomes = await asyncio.gather(first_task, second_task)
        assert sum(outcome.accepted for outcome in outcomes) == 1
        refusals = [error for outcome in outcomes for error in outcome.errors]
        assert len(refusals) == 1
        assert refusals[0].item_id == item.item_id
