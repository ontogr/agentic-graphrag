"""Integration tests for extraction work an MCP client's model performs.

The graph runs only the local extractor in client mode. It stores the chunks
that hybrid mode would escalate as pending work, parses submitted results,
drops the items the schema or chunk cannot support, and applies each readable
result in a write job. Each test uses unique labels and document keys so it can
share a database with other cases.

The final test writes ``reports/e2e/client_model_work.json`` as a repeatable
record of the scenario.
"""

import asyncio
import importlib.util
import json
import re
from collections.abc import AsyncGenerator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.client_work import (
    PendingWorkBatch,
    PendingWorkItem,
    PendingWorkKind,
    WorkResult,
)
from agrag.common.data_models.document import Document, SourceName
from agrag.common.data_models.extraction import ExtractedEntity, ExtractionResult
from agrag.common.data_models.graph_schema import (
    EntityType,
    GraphSchema,
    PropertySpec,
    RelationType,
)
from agrag.cypher.client_work import chunk_work_query
from agrag.cypher.cutover_job_write import acquire_lease_query
from agrag.ingestion.extract import Extractor, ExtractorMissingExtraError, LLMExtractor
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import build_test_store
from tests.integration.e2e._artifact import write_artifact
from tests.integration.ingestion._name_answers import (
    card_names,
    sorted_together,
    submit_groups,
)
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

    async def extract(
        self,
        chunk: Any,
        schema: Any,
        candidates: Any = None,
        *,
        source_name: SourceName | None = None,
    ) -> Any:
        """Refuse the call, because client mode must not use this slot."""
        raise AssertionError("client mode must not call the LLM extractor")


class _FixedLLMExtractor(LLMExtractor):
    """Return a fixed entity from a short chunk without a model service."""

    async def extract(
        self,
        chunk: Chunk,
        schema: GraphSchema,
        candidates: Any = None,
        *,
        source_name: SourceName | None = None,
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


def _item_for(batch: PendingWorkBatch, text: str) -> PendingWorkItem:
    """Return the pending item whose prompt holds ``text``."""
    return next(item for item in batch.items if text in str(item.input["text"]))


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
        )
        text = f"Ada met Bob in Paris {env.run}"
        await graph.add(documents=[_document(env.key("short"), text)])
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        assert len(batch.items) == 1
        assert text in str(batch.items[0].input["text"])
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

    async def test_failed_match_question_after_commit_is_reported(
        self, env: _Env, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A candidate search failure after the commit keeps the extraction saved."""

        async def _fail_questions(*args: Any, **kwargs: Any) -> None:
            raise RuntimeError("candidate search unavailable")

        monkeypatch.setattr(
            "agrag.ingestion._resolution_maintenance.ask_about_entities",
            _fail_questions,
        )
        graph = await Graph.open(
            schema=_schema(env),
            graph_store=env.store,
            embedder=_RecordingEmbedder(),
            extraction_settings=ExtractionSettings(mode="llm", client_work=True),
        )
        text = f"Ada met Bob in Paris {env.run}"
        await graph.add(documents=[_document(env.key("short"), text)])
        item = (
            await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        ).items[0]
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
        assert len(outcome.post_commit_failures) == 1
        failure = outcome.post_commit_failures[0]
        assert failure.item_id == item.item_id
        assert failure.failure.error_type == "RuntimeError"
        assert failure.failure.error_message == "candidate search unavailable"

    async def test_python_llm_extracts_short_chunk(self, env: _Env) -> None:
        """The configured language model sees text below the escalation minimum."""
        graph = await Graph.open(
            schema=_schema(env),
            graph_store=env.store,
            embedder=_RecordingEmbedder(),
            extraction_settings=ExtractionSettings(mode="llm"),
            llm_extractor=_FixedLLMExtractor(),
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
        states = await _states(env)
        pending = [str(row["text"]) for row in states if row["state"] == "pending"]
        assert len(pending) == 2
        assert all(any(text in item_text for item_text in texts) for text in pending)
        assert any(
            row["state"] is None and "Strong" in str(row["text"]) for row in states
        )

    async def test_list_pending_work_returns_instructions_and_versions(
        self, env: _Env
    ) -> None:
        """The batch carries instructions and versions."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        await graph.add(documents=[_document(env.key("list"), f"Ada. {env.run}")])

        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        assert "Extract entities and relations from the passage." in batch.instructions
        assert env.person in batch.instructions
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

    @pytest.fixture
    async def policy_graph(self, env: _Env) -> Graph:
        """Open a client graph for policies that replace other policies."""
        schema = GraphSchema(
            name="client_work",
            version="1",
            entities=[EntityType(label=env.person, description="A record.")],
            relations=[
                RelationType(
                    label=env.knows,
                    description="One record replaces another.",
                    patterns=[(env.person, env.person)],
                )
            ],
        )
        return await Graph.open(
            schema=schema,
            graph_store=env.store,
            embedder=_RecordingEmbedder(),
            extraction_settings=ExtractionSettings(mode="llm", client_work=True),
        )

    async def test_source_document_entity_is_written_with_chunk_evidence(
        self, env: _Env, policy_graph: Graph, tmp_path: Path
    ) -> None:
        """A marked title entity can be the source of a grounded relation."""
        graph = policy_graph
        title = "HR-56"
        text = f"This policy replaces HR-12. {env.run}"
        source = tmp_path / "HR-56-policy.txt"
        renamed_source = tmp_path / "HR-57-policy.txt"
        source.write_text(text)
        renamed_source.write_text(text)
        await graph.add(sources=str(source))

        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        item = _item_for(batch, text)
        assert source.name in str(item.input["text"])
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={
                        "entities": [
                            {
                                "label": env.person,
                                "text": title,
                                "is_source_document": True,
                            },
                            {"label": env.person, "text": "HR-12"},
                        ],
                        "relations": [
                            {
                                "label": env.knows,
                                "source_text": title,
                                "target_text": "HR-12",
                            }
                        ],
                    },
                )
            ],
        )

        assert outcome.accepted == 1
        assert outcome.report is not None
        assert outcome.report.relations_saved == 1
        rows = await env.store.execute_read(
            f"MATCH (source:{env.person})-[relation:{env.knows}]->"
            f"(target:{env.person}) WHERE source.name = $title "
            "RETURN target.name AS target, relation.source_chunk_ids AS chunks",
            {"title": title},
        )
        assert len(rows) == 1
        assert rows[0]["target"] == "HR-12"
        assert [str(chunk_id) for chunk_id in rows[0]["chunks"]] == [item.item_id]
        await graph.update(str(source), sources=str(renamed_source))

        refreshed = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        renamed_item = _item_for(refreshed, text)
        prompt = str(renamed_item.input["text"])
        assert "HR-57" in prompt
        assert "HR-56" not in prompt
        active_relations = await env.store.execute_read(
            f"MATCH (source:{env.person})-[relation:{env.knows}]->"
            f"(target:{env.person}) WHERE source.name = $title "
            "RETURN relation.source_chunk_ids AS chunks",
            {"title": title},
        )
        assert all(not relation["chunks"] for relation in active_relations)

    @pytest.mark.parametrize(
        ("source_text", "kept"),
        [("HR-56", True), ("HR-57", False)],
    )
    async def test_file_name_grounds_source_document_identifier(
        self,
        env: _Env,
        policy_graph: Graph,
        tmp_path: Path,
        source_text: str,
        kept: bool,
    ) -> None:
        """A file identifier grounds a source entity when its heading lacks it."""
        graph = policy_graph
        text = f"This policy replaces HR-55. {env.run}"
        source = tmp_path / "HR-56-policy.md"
        source.write_text(
            "# Current policy\n\n" + text,
            encoding="utf-8",
        )
        await graph.add(sources=str(source))

        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        item = _item_for(batch, text)
        prompt = str(item.input["text"])
        assert "BEGIN DOCUMENT SOURCE" in prompt
        assert "Title: Current policy" in prompt
        assert "File name: HR-56-policy.md" in prompt
        assert str(tmp_path) not in prompt
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={
                        "entities": [
                            {
                                "label": env.person,
                                "text": source_text,
                                "is_source_document": True,
                            },
                            {"label": env.person, "text": "HR-55"},
                        ],
                        "relations": [
                            {
                                "label": env.knows,
                                "source_text": source_text,
                                "target_text": "HR-55",
                            }
                        ],
                    },
                )
            ],
        )

        assert outcome.accepted == 1
        assert outcome.report is not None
        assert outcome.report.relations_saved == int(kept)
        assert outcome.report.entities_removed == int(not kept)
        if not kept:
            assert outcome.report.removed_by_reason["not_in_text"] >= 1
        rows = await env.store.execute_read(
            f"MATCH (source:{env.person})-[relation:{env.knows}]->"
            f"(target:{env.person}) WHERE source.name = $source "
            "RETURN target.name AS target",
            {"source": "HR-56"},
        )
        assert [row["target"] for row in rows] == (["HR-55"] if kept else [])

    async def test_file_rename_refreshes_source_name_when_title_is_unchanged(
        self, env: _Env, policy_graph: Graph, tmp_path: Path
    ) -> None:
        """A renamed file refreshes pending work while its heading stays fixed."""
        graph = policy_graph
        text = f"HR-56 replaces HR-55. {env.run}"
        source = tmp_path / "HR-56-policy.md"
        renamed_source = tmp_path / "HR-57-policy.md"
        content = "# Current policy\n\n" + text
        source.write_text(content, encoding="utf-8")
        renamed_source.write_text(content, encoding="utf-8")
        await graph.add(sources=str(source))

        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        initial_item = _item_for(batch, text)
        initial_prompt = str(initial_item.input["text"])
        assert "Title: Current policy" in initial_prompt
        assert "File name: HR-56-policy.md" in initial_prompt

        await graph.update(str(source), sources=str(renamed_source))

        refreshed = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        renamed_item = _item_for(refreshed, text)
        renamed_prompt = str(renamed_item.input["text"])
        assert "Title: Current policy" in renamed_prompt
        assert "File name: HR-57-policy.md" in renamed_prompt
        assert "HR-56-policy.md" not in renamed_prompt
        assert renamed_item.content_version != initial_item.content_version

    async def test_file_name_is_omitted_for_record_and_inline_documents(
        self, env: _Env, policy_graph: Graph, tmp_path: Path
    ) -> None:
        """Shared file names do not identify records or inline documents."""
        graph = policy_graph
        source = tmp_path / "policies.csv"
        record_text = f"Record policy {env.run}"
        source.write_text(
            f"text\n{record_text}\nAnother record {env.run}\n", encoding="utf-8"
        )
        await graph.add(sources=str(source))
        replacement = tmp_path / "new-policies.csv"
        replacement_text = f"Replacement policy {env.run}"
        replacement.write_text(f"text\n{replacement_text}\n", encoding="utf-8")
        await graph.update(env.key("stable-record"), sources=str(replacement))
        inline_text = f"Inline policy {env.run}"
        key = env.key("inline-policy")
        await graph.update(key, text=inline_text)
        repeated = await graph.update(key, text=inline_text)
        assert repeated.no_op
        rows = await env.store.execute_read(
            "MATCH (d:Document {document_key: $key}) RETURN d.id AS id", {"key": key}
        )
        assert str(rows[0]["id"]) == str(Document.node_id_for(document_key=key))

        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        record_prompt = str(_item_for(batch, record_text).input["text"])
        inline_prompt = str(_item_for(batch, inline_text).input["text"])
        assert "new-policies.csv" not in str(
            _item_for(batch, replacement_text).input["text"]
        )
        assert "File name:" not in record_prompt
        assert "File name:" not in inline_prompt
        assert "BEGIN DOCUMENT SOURCE" not in inline_prompt

    @pytest.mark.parametrize(
        ("force", "change_content"), [(False, True), (True, False)]
    )
    async def test_refresh_keeps_stored_title_in_pending_prompt(
        self, env: _Env, policy_graph: Graph, force: bool, change_content: bool
    ) -> None:
        """Content updates and forced refreshes keep the stored extraction title."""
        graph = policy_graph
        key = env.key("stored-title")
        title = "HR-56"
        text = f"This policy replaces HR-12. {env.run}"
        await graph.add(
            documents=[_document(key, text).model_copy(update={"title": title})]
        )

        refreshed_text = (
            f"This policy replaces HR-13. {env.run}" if change_content else text
        )
        await graph.update(key, text=refreshed_text, force=force)

        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        prompt = str(_item_for(batch, refreshed_text).input["text"])
        assert title in prompt
        assert "BEGIN DOCUMENT SOURCE" in prompt

    async def test_unverified_source_document_entities_are_counted_as_not_in_text(
        self, env: _Env, policy_graph: Graph
    ) -> None:
        """Unverified, unmarked, or ambiguous title entities are discarded."""
        graph = policy_graph
        marked = {"label": env.person, "text": "HR-56", "is_source_document": True}
        cases = [
            ("HR-57", [marked]),
            ("HR-56", [{"label": env.person, "text": "HR-56"}]),
            ("HR-56", [marked, {**marked, "text": "Policy 56"}]),
            ("inline", [{**marked, "text": "inline"}]),
            ("Handbook", [{**marked, "text": "Book"}]),
        ]
        documents = [
            _document(
                env.key(str(index)), f"This replaces HR-{index}. {env.run}"
            ).model_copy(
                update={
                    "title": title,
                    "uri": (
                        f"inline://{index}"
                        if title == "inline"
                        else env.key(str(index))
                    ),
                }
            )
            for index, (title, _) in enumerate(cases)
        ]
        await graph.add(documents=documents)
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        results = []
        for document, (_, entities) in zip(documents, cases, strict=True):
            item = _item_for(batch, document.text)
            if document.title == "inline":
                assert "File name:" not in str(item.input["text"])
            results.append(
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={"entities": entities},
                )
            )

        outcome = await graph.submit_work_results(PendingWorkKind.EXTRACTION, results)
        assert outcome.accepted == 5
        assert outcome.report is not None
        assert outcome.report.entities_removed == 6
        assert outcome.report.removed_by_reason == {"not_in_text": 6}
        assert await _names(env) == []

    @pytest.mark.parametrize("force", [False, True])
    async def test_reingesting_applied_reply_without_source_flag_stays_current(
        self, env: _Env, policy_graph: Graph, force: bool
    ) -> None:
        """Re-ingestion retains applied relations between two located entities."""
        graph = policy_graph
        key = env.key("located-policies")
        text = f"HR-56 replaces HR-12. {env.run}"
        await graph.add(
            documents=[_document(key, text).model_copy(update={"title": "HR-56"})]
        )
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        item = _item_for(batch, text)
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={
                        "entities": [
                            {"label": env.person, "text": "HR-56"},
                            {"label": env.person, "text": "HR-12"},
                        ],
                        "relations": [
                            {
                                "label": env.knows,
                                "source_text": "HR-56",
                                "target_text": "HR-12",
                            }
                        ],
                    },
                )
            ],
        )
        assert outcome.accepted == 1
        before_names = await _names(env)
        before_relations = await env.store.execute_read(
            f"MATCH (source:{env.person})-[relation:{env.knows}]->"
            f"(target:{env.person}) RETURN source.name AS source, "
            "target.name AS target, relation.source_chunk_ids AS chunks"
        )

        assert before_names == ["HR-12", "HR-56"]
        assert len(before_relations) == 1
        await graph.update(key, text=text, force=force)

        assert await _names(env) == before_names
        assert not (
            await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        ).items
        after_relations = await env.store.execute_read(
            f"MATCH (source:{env.person})-[relation:{env.knows}]->"
            f"(target:{env.person}) RETURN source.name AS source, "
            "target.name AS target, relation.source_chunk_ids AS chunks"
        )
        assert after_relations == before_relations

    async def test_undeclared_type_is_refused_and_stored_answer_is_not_reused(
        self, env: _Env
    ) -> None:
        """Refuse an undeclared type; do not reuse a stored answer that has one."""
        embedder = _RecordingEmbedder()
        extractor = _KeywordExtractor({"ada": (env.person, "Ada")}, confidence=0.5)
        graph = await _open(env, embedder, extractor)
        first_key = env.key("undeclared-first")
        first_text = f"Ada. {env.run}"
        second_text = f"Ada sails. {env.run}"
        await graph.add(
            documents=[
                _document(first_key, first_text),
                _document(env.key("undeclared-second"), second_text),
            ]
        )
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=10)
        first = _item_for(batch, first_text)
        second = _item_for(batch, second_text)

        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=first.item_id,
                    content_version=first.content_version,
                    output={"entities": [{"label": "Vendr", "text": "Ada"}]},
                ),
                WorkResult(
                    item_id=second.item_id,
                    content_version=second.content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                ),
            ],
        )
        assert outcome.accepted == 1
        assert [error.item_id for error in outcome.errors] == [first.item_id]
        assert env.person in outcome.errors[0].message
        pending = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
        assert [item.item_id for item in pending.items] == [first.item_id]

        corrected = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=first.item_id,
                    content_version=first.content_version,
                    output={"entities": [{"label": env.person, "text": "Ada"}]},
                )
            ],
        )
        assert corrected.accepted == 1
        assert not corrected.errors

        # An answer stored by an earlier release, with a type the schema lacks.
        await env.store.execute_write(
            "MATCH (c:Chunk {id: $id}) SET c.client_result = $value",
            {
                "id": first.item_id,
                "value": json.dumps(
                    {"entities": [{"label": "Vendr", "text": "Ada"}]}, sort_keys=True
                ),
            },
        )
        await graph.update(first_key, text=first_text, force=True)

        pending = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=50)
        assert [item.item_id for item in pending.items] == [first.item_id]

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
                {
                    "first": (env.person, "Nova Quasar Prime"),
                    "second": (env.person, "Prime Nova Quasar"),
                },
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
            documents=[
                _document(env.key("extend"), f"Bob met Quasar Prime Nova. {env.run}")
            ]
        )
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        item = batch.items[0]
        outcome = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={
                        "entities": [{"label": env.person, "text": "Quasar Prime Nova"}]
                    },
                )
            ],
        )
        assert outcome.accepted == 1
        questions = await graph.list_pending_work(
            PendingWorkKind.MATCH_VERIFICATION, limit=5
        )
        assert len(questions.items) == 1
        match_outcome = await submit_groups(
            graph,
            questions.items[0],
            sorted_together(questions.items[0], sorted(card_names(questions.items[0]))),
        )
        assert match_outcome.accepted == 1
        rows = await env.store.execute_read(
            f"MATCH (e:{env.person})-[:RESOLVED_AS]->(r:ResolvedEntity) "
            "WHERE e.name IN $names "
            "RETURN collect(DISTINCT e.name) AS names, "
            "collect(DISTINCT e.id) AS entity_ids",
            {"names": ["Nova Quasar Prime", "Prime Nova Quasar", "Quasar Prime Nova"]},
        )
        assert len(rows) == 1
        assert set(rows[0]["names"]) == {
            "Nova Quasar Prime",
            "Prime Nova Quasar",
            "Quasar Prime Nova",
        }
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
        # Hybrid mode leaves both chunks for the client, so the names wait for
        # the client's extraction before they are asked.
        batch = await graph.list_pending_work(PendingWorkKind.EXTRACTION, limit=5)
        extraction = await graph.submit_work_results(
            PendingWorkKind.EXTRACTION,
            [
                WorkResult(
                    item_id=item.item_id,
                    content_version=item.content_version,
                    output={
                        "entities": [
                            {
                                "label": env.person,
                                "text": name,
                                "description": description,
                            }
                        ],
                        "relations": [],
                    },
                )
                for item, name, description in (
                    (
                        _item_for(batch, f"Ada Bartholomew Lovelace. {env.run}"),
                        "Ada Bartholomew Lovelace",
                        "A mathematician.",
                    ),
                    (
                        _item_for(batch, f"Ada Bartholomew Lovelac. {env.run}"),
                        "Ada Bartholomew Lovelac",
                        "A poet.",
                    ),
                )
            ],
        )
        assert extraction.accepted == 2
        questions = await graph.list_pending_work(
            PendingWorkKind.MATCH_VERIFICATION, limit=5
        )
        assert len(questions.items) == 1
        outcome = await submit_groups(
            graph,
            questions.items[0],
            sorted_together(questions.items[0], sorted(card_names(questions.items[0]))),
        )
        assert outcome.accepted == 1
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

    async def test_results_with_bad_items_are_saved_and_counted(
        self, env: _Env
    ) -> None:
        """Every readable result applies; items outside the chunk are not saved."""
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
        items = {text: _item_for(batch, text) for text in (met, lives, sails)}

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

        assert outcome.accepted == 3
        assert outcome.errors == []
        states = await _states(env)
        assert sorted(row["text"] for row in states if row["state"] == "applied") == [
            lives,
            met,
            sails,
        ]
        assert not [row for row in states if row["state"] == "pending"]
        names = await _names(env)
        assert "Bob" in names
        assert "Zed" not in names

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
        items = {text: _item_for(batch, text) for text in (met, sails)}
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
