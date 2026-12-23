"""Integration tests for the MCP server tools over an in-memory client.

The tools run against the authored evidence corpus in the shared Neo4j test
database, with the bag-of-words embedder. Each test writes its own corpus under
unique document keys. The expected results come from the direct evidence
functions and from the authored text, never from the server code.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from pathlib import Path
from typing import Any

import pytest
from mcp import Client

from agrag.chunking import Chunker
from agrag.common.data_models.chunk import CHUNK_FULLTEXT_PROPERTIES, CHUNK_LABEL
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.evidence import (
    CheckedAnswer,
    CitationVerdict,
    EvidenceSearchHit,
    EvidenceSearchLeg,
    EvidenceSearchMode,
    EvidenceSearchReply,
    EvidenceSearchResult,
    EvidenceSearchStatus,
    FetchOutcome,
    FetchResult,
    FetchStatus,
    LegFailure,
)
from agrag.common.data_models.graph_schema import EntityType, GraphSchema
from agrag.cypher.document_runs import runs_progress_query
from agrag.cypher.schema import fulltext_index_name, vector_index_name
from agrag.embedding.base import Embedder
from agrag.evidence import check_citations, fetch_evidence, search_evidence
from agrag.graphdb.neo4j import Neo4jGraphStore
from agrag.graphdb.settings import Neo4jSettings
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration._backend import isolated_test_store
from tests.integration._schema_fixtures import publish_fixture_schema
from tests.integration.e2e._artifact import write_artifact
from tests.integration.retrieval.evidence._corpus import (
    GOLD_SENTENCE,
    HARBOR_TEXT,
    KEEP_TEXT,
    VECTOR_DIMENSIONS,
    VIBER_TEXT,
    BagOfWordsEmbedder,
    NoEntityExtractor,
    locate,
    make_document,
    make_table_document,
    span_evidence_id,
)
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_LEXICAL_QUERY = "keep upload activity database"
_HYBRID_QUERY = "do you keep and upload my activity to your database"
_COUNT_QUERY = (
    "MATCH (d:Document) WHERE d.document_key STARTS WITH $prefix "
    "OPTIONAL MATCH (d)-[r]->(c) "
    "RETURN count(DISTINCT d) AS documents, count(DISTINCT c) AS targets, "
    "count(r) AS edges"
)
_STORE_UNAVAILABLE = "evidence store unavailable"
_GOLD_START, _GOLD_END = locate(KEEP_TEXT, GOLD_SENTENCE)


class _HookedStore(Neo4jGraphStore):
    """A Neo4j store whose reads can be delayed, failed or filtered.

    Reads, writes and connections go through the wrapped store, which the test
    corpus was written with. The server's startup job recovery writes through
    this store, so it must reach the same live driver as the reads.

    Args:
        inner: The store that answers the reads.
        hide_lexical_index: When True, SHOW INDEXES omits the chunk full-text
            index, as if it were missing.
        vector_dimensions: The dimension reported by the vector index metadata,
            or None to report that the vector index is absent.

    Attributes:
        before_read: Awaited before each read. It can block or raise. Tests set
            it after the server connects, so the startup reads still succeed.
    """

    def __init__(
        self,
        inner: Neo4jGraphStore,
        *,
        hide_lexical_index: bool = False,
        vector_dimensions: int | None = VECTOR_DIMENSIONS,
    ) -> None:
        super().__init__(settings=Neo4jSettings())
        self._inner = inner
        self.before_read: Callable[[], Awaitable[None]] | None = None
        self.vector_dimensions = vector_dimensions
        self._hidden_index = (
            fulltext_index_name(CHUNK_LABEL, CHUNK_FULLTEXT_PROPERTIES)
            if hide_lexical_index
            else None
        )

    async def connect(self) -> None:
        """Connect the wrapped store."""
        await self._inner.connect()

    async def execute_write(
        self, query: str, parameters: Mapping[str, Any] | None = None
    ) -> list[dict[str, Any]]:
        """Run writes on the wrapped store, which owns the live driver."""
        return await self._inner.execute_write(query, parameters)

    async def execute_read(
        self,
        query: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        """Run a read on the wrapped store, after the hook."""
        if self.before_read is not None:
            await self.before_read()
        rows = await self._inner.execute_read(query, parameters, timeout=timeout)
        if "SHOW INDEXES" not in query:
            return rows
        name = vector_index_name(CHUNK_LABEL, "embedding")
        if self.vector_dimensions is None:
            rows = [row for row in rows if row["name"] != name]
        else:
            rows = [
                {
                    **row,
                    "options": {
                        "indexConfig": {"vector.dimensions": self.vector_dimensions}
                    },
                }
                if row["name"] == name
                else row
                for row in rows
            ]
        return [row for row in rows if row["name"] != self._hidden_index]


class _BlockFirstRead:
    """Blocks the first read until the task is cancelled, then lets reads pass.

    The first read signals ``entered`` before it waits, so a test knows the
    call is in flight without a sleep.
    """

    def __init__(self) -> None:
        self.entered = asyncio.Event()
        self._started = False

    async def __call__(self) -> None:
        """Block the first call forever, and return at once for later calls."""
        if self._started:
            return
        self._started = True
        self.entered.set()
        await asyncio.Event().wait()


def _settings(env: EvidenceEnv, **overrides: int | float) -> McpServerSettings:
    """Return settings whose scope holds the Keep and Harbor documents."""
    return McpServerSettings(
        scope_document_keys=f"{env.keep},{env.harbor}",
        _env_file=None,
        **overrides,
    )


def _server(
    store: Neo4jGraphStore,
    env: EvidenceEnv,
    *,
    embedder: Embedder | None = None,
    **overrides: int | float,
) -> Any:
    """Build the server over a store, with the test scope and an embedder.

    The embedder defaults to the bag-of-words fake, which matches the index.
    """
    return build_server(
        store, embedder or BagOfWordsEmbedder(), _settings(env, **overrides)
    )


_EMBEDDING_MISMATCH = (
    "the query embedding model does not match the stored vectors; set the same "
    "EMBEDDING_* settings that ingestion used or use lexical mode"
)


async def _structured(client: Client, name: str, arguments: dict[str, Any]) -> Any:
    """Call a tool and return its structured content, failing on a tool error."""
    result = await client.call_tool(name, arguments)
    assert not result.is_error, result.content
    return result.structured_content


def _citation_draft(ids: list[str]) -> dict[str, str]:
    """Wrap evidence ids in a draft sentence for the citation tool."""
    return {
        "question": "What does the source say?",
        "draft": f"Claim [{', '.join(ids)}].",
    }


async def _counts(env: EvidenceEnv) -> tuple[int, int, int]:
    """Return the document, target and edge counts of the test corpus."""
    [row] = await env.store.execute_read(_COUNT_QUERY, {"prefix": env.key("")})
    return row["documents"], row["targets"], row["edges"]


def _gold_span_id(env: EvidenceEnv) -> str:
    """Return the span id of the Keep gold sentence."""
    return span_evidence_id(env.keep, KEEP_TEXT, _GOLD_START, _GOLD_END)


class TestToolListing:
    """The server lists scoped evidence tools and their schemas."""

    async def test_lists_evidence_tools_without_a_scope_argument(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """List evidence tools with read-only annotations and no scope argument."""
        async with Client(_server(evidence_env.store, evidence_env)) as client:
            listing = await client.list_tools()

        evidence_names = {
            "agrag_check_citations",
            "agrag_explore_relationships",
            "agrag_fetch_evidence",
            "agrag_entity_search",
            "agrag_get_schema",
            "agrag_navigate_document_tree",
            "agrag_search_evidence",
            "agrag_search_themes",
        }
        names = sorted(tool.name for tool in listing.tools)
        assert evidence_names <= set(names)
        for tool in listing.tools:
            assert tool.input_schema is not None
            assert tool.output_schema is not None
            assert tool.annotations is not None
            if tool.name in evidence_names:
                assert tool.annotations.read_only_hint is True
            assert "scope" not in tool.input_schema["properties"]

    async def test_list_documents_returns_scoped_documents_and_status(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """The document tool validates both its list and its status result."""
        async with Client(_server(evidence_env.store, evidence_env)) as client:
            listed = await _structured(client, "agrag_list_documents", {})
            status = await _structured(
                client, "agrag_list_documents", {"document_key": evidence_env.keep}
            )

        keys = [document["document_key"] for document in listed["documents"]]
        assert evidence_env.keep in keys
        assert evidence_env.harbor in keys
        assert evidence_env.viber not in keys
        assert status["document_key"] == evidence_env.keep

    async def test_get_schema_returns_the_stored_schema(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """get_schema reads the current stored schema on demand."""
        schema = GraphSchema(
            name="mcp-schema",
            version="1",
            entities=[EntityType(label="Company", description="A company.")],
            relations=[],
        )
        await publish_fixture_schema(evidence_env.store, schema)

        async with Client(_server(evidence_env.store, evidence_env)) as client:
            result = await _structured(client, "agrag_get_schema", {})

        assert result is not None
        assert result["schema_format"] == "canonical"
        assert [entity["label"] for entity in result["schema"]["entities"]] == [
            "Company"
        ]

    async def test_unknown_label_is_reported_as_a_tool_error(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A schema argument error reaches the client with the valid names."""
        async with Client(_server(evidence_env.store, evidence_env)) as client:
            response = await client.call_tool(
                "agrag_entity_search", {"query": "harbor", "labels": ["Company"]}
            )

        assert response.is_error
        assert "Company" in str(response.content)

    async def test_registers_every_tool_with_default_settings(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Register history, writes and reads with no enabling settings."""
        settings = _settings(evidence_env).model_copy(
            update={"project_id": "project-a", "agent_id": "assistant-a"}
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            listing = await client.list_tools()

        names = sorted(tool.name for tool in listing.tools)
        assert names == [
            "agrag_add_document",
            "agrag_add_file",
            "agrag_apply_communities",
            "agrag_apply_schema_additions",
            "agrag_cancel_job",
            "agrag_check_citations",
            "agrag_consolidate_entities",
            "agrag_continue_decision_review",
            "agrag_create_task",
            "agrag_deactivate_match",
            "agrag_delete_document",
            "agrag_delete_task",
            "agrag_entity_search",
            "agrag_explore_relationships",
            "agrag_fetch_event",
            "agrag_fetch_evidence",
            "agrag_get_decision",
            "agrag_get_job",
            "agrag_get_schema",
            "agrag_get_task",
            "agrag_guide",
            "agrag_lift_keep_apart",
            "agrag_list_conflicts",
            "agrag_list_decisions",
            "agrag_list_decisions_for_review",
            "agrag_list_documents",
            "agrag_list_events",
            "agrag_list_matches",
            "agrag_list_pending_work",
            "agrag_list_steps",
            "agrag_list_support_history",
            "agrag_navigate_document_tree",
            "agrag_preview_communities",
            "agrag_preview_schema_source",
            "agrag_prune_vectors",
            "agrag_reaffirm_decision",
            "agrag_record_decision",
            "agrag_record_event",
            "agrag_redact_event",
            "agrag_reevaluate_matches",
            "agrag_reject_decision",
            "agrag_repair_vectors",
            "agrag_replace_schema",
            "agrag_search_decisions",
            "agrag_search_evidence",
            "agrag_search_themes",
            "agrag_set_step",
            "agrag_submit_work_results",
            "agrag_supersede_decision",
            "agrag_update_document",
        ]


class TestEquivalenceWithDirectCalls:
    """Tool results equal the direct evidence functions on the same corpus."""

    async def test_fetched_source_links_preserve_ids_and_response_limits(
        self, evidence_env: EvidenceEnv, tmp_path: Path
    ) -> None:
        """Stored source metadata reaches both MCP encodings, not dropped fetches."""
        env = evidence_env
        for key, uri, title in [
            (env.keep, "https://example.org/privacy", "Privacy notice"),
            (env.harbor, "/reports/harbor.txt", "Harbor log"),
        ]:
            text = (KEEP_TEXT if key == env.keep else HARBOR_TEXT) + "\nSource edition."
            document = make_document(key, text).model_copy(
                update={"uri": uri, "title": title}
            )
            await env.graph.add(documents=[document])
        ids = [
            span_evidence_id(
                env.keep, KEEP_TEXT + "\nSource edition.", _GOLD_START, _GOLD_END
            ),
            span_evidence_id(env.harbor, HARBOR_TEXT + "\nSource edition.", 0, 20),
        ]
        async with Client(_server(env.store, env)) as client:
            response = await client.call_tool(
                "agrag_fetch_evidence", {"evidence_ids": ids}
            )
            assert not response.is_error
            structured = response.structured_content
            assert structured is not None
            remote, local = structured["outcomes"]
            assert remote["title"] == "Privacy notice"
            assert remote["uri"] == "https://example.org/privacy"
            assert remote["citation_markdown"] == (
                "[Privacy notice](https://example.org/privacy)"
            )
            assert local["uri"] is None
            assert local["citation_markdown"] == "Harbor log"
            assert local["source_path"] == "/reports/harbor.txt"
            assert remote["citation_markdown"] in _text(response)
            assert remote["evidence_id"] == ids[0]
            (tmp_path / "source-citations.json").write_text(
                response.model_dump_json(by_alias=True, indent=2)
            )

        budget = 2 * len(FetchResult.model_validate(structured).model_dump_json()) - 100
        async with Client(_server(env.store, env, max_response_chars=budget)) as client:
            capped = await _structured(
                client, "agrag_fetch_evidence", {"evidence_ids": ids}
            )
            assert capped["truncated"] is True
            assert len(capped["outcomes"]) == 1
            checked = await _structured(
                client, "agrag_check_citations", _citation_draft(ids)
            )
            assert [item["verdict"] for item in checked["checks"]] == [
                "valid",
                "not_fetched",
            ]

    @pytest.mark.parametrize(
        ("mode", "query"),
        [
            (EvidenceSearchMode.LEXICAL, _LEXICAL_QUERY),
            (EvidenceSearchMode.HYBRID, _HYBRID_QUERY),
        ],
    )
    async def test_search_result_equals_direct_search_evidence(
        self, evidence_env: EvidenceEnv, mode: EvidenceSearchMode, query: str
    ) -> None:
        """Return the same hits and status as a direct search call."""
        env = evidence_env
        scope = _settings(env).scope
        direct = await search_evidence(
            env.store,
            BagOfWordsEmbedder(),
            query,
            mode=mode,
            limit=5,
            scope=scope,
        )

        async with Client(_server(env.store, env)) as client:
            structured = await _structured(
                client,
                "agrag_search_evidence",
                {"query": query, "mode": mode.value, "limit": 5},
            )

        assert direct.status is EvidenceSearchStatus.OK
        result = EvidenceSearchResult.model_validate(structured)
        assert result.hits
        assert all(hit.score > 0 for hit in result.hits)
        # Parallel corpus writes change full-text scores between the two calls.
        exclude = {"hits": {"__all__": {"score"}}}
        assert result.model_dump(exclude=exclude) == direct.model_dump(exclude=exclude)

    async def test_failed_run_status_read_is_not_a_failed_search(
        self, evidence_env: EvidenceEnv, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Return the hits of a good search when only the run status is lost."""
        env = evidence_env
        original_execute_read = env.store.execute_read

        async def execute_read(
            query: str,
            parameters: Mapping[str, Any] | None = None,
            *,
            timeout: float | None = None,
        ) -> list[dict[str, Any]]:
            if query == runs_progress_query():
                raise TimeoutError("run status read timed out")
            return await original_execute_read(query, parameters, timeout=timeout)

        async with Client(_server(env.store, env)) as client:
            monkeypatch.setattr(env.store, "execute_read", execute_read)
            structured = await _structured(
                client,
                "agrag_search_evidence",
                {"query": _LEXICAL_QUERY, "mode": "lexical"},
            )

        result = EvidenceSearchResult.model_validate(structured)
        assert result.status is EvidenceSearchStatus.OK
        assert result.hits
        assert all(hit.run is None for hit in result.hits)
        assert [failure.leg for failure in result.failures] == [
            EvidenceSearchLeg.RUN_STATUS
        ]

    async def test_search_result_carries_heading_path(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """MCP search results carry the heading path above a table passage."""
        env = evidence_env
        key = env.harbor
        await env.graph.add(
            documents=[
                make_table_document(
                    key, "Bravo Pricing", [["item", "price"], ["lamp", "12"]]
                )
            ]
        )

        async with Client(_server(env.store, env)) as client:
            structured = await _structured(
                client, "agrag_search_evidence", {"query": "lamp", "mode": "lexical"}
            )

        result = EvidenceSearchResult.model_validate(structured)
        assert result.status is EvidenceSearchStatus.OK
        priced = [hit for hit in result.hits if hit.document_key == key]
        assert priced
        assert priced[0].heading_path == ["Bravo Pricing"]

    async def test_fetch_returns_gold_text_and_treats_out_of_scope_like_missing(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Return the gold text, and treat an out-of-scope id like a missing one."""
        env = evidence_env
        scope = _settings(env).scope
        viber_id = span_evidence_id(env.viber, VIBER_TEXT, 0, 40)
        missing_id = span_evidence_id(env.key("missing"), KEEP_TEXT, 0, 40)
        ids = [_gold_span_id(env), viber_id, missing_id]
        direct = await fetch_evidence(env.store, ids, scope=scope)

        async with Client(_server(env.store, env)) as client:
            structured = await _structured(
                client, "agrag_fetch_evidence", {"evidence_ids": ids}
            )

        outcomes = FetchResult.model_validate(structured).outcomes
        assert outcomes == direct.outcomes
        assert outcomes[0].status is FetchStatus.OK
        assert outcomes[0].text == GOLD_SENTENCE
        assert outcomes[1].status is FetchStatus.UNAVAILABLE
        assert outcomes[2].status is FetchStatus.UNAVAILABLE
        assert _without_id(outcomes[1]) == _without_id(outcomes[2])

    async def test_citations_follow_what_this_server_fetched(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Trace citations only against the ids that this server fetched in full."""
        env = evidence_env
        scope = _settings(env).scope
        gold = _gold_span_id(env)
        inner_span = span_evidence_id(
            env.keep, KEEP_TEXT, _GOLD_START + 5, _GOLD_START + 20
        )
        wider_span = span_evidence_id(env.keep, KEEP_TEXT, 0, len(KEEP_TEXT))
        harbor_span = span_evidence_id(env.harbor, HARBOR_TEXT, 0, 10)
        viber_span = span_evidence_id(env.viber, VIBER_TEXT, 0, 40)
        cited = [gold, inner_span, wider_span, harbor_span, viber_span]

        async with Client(_server(env.store, env)) as client:
            await _structured(client, "agrag_fetch_evidence", {"evidence_ids": [gold]})
            structured = await _structured(
                client, "agrag_check_citations", _citation_draft(cited)
            )

        direct = await check_citations(env.store, cited, [gold], scope=scope)
        verdicts = CheckedAnswer.model_validate(structured).checks
        assert verdicts == direct.checks
        assert [check.verdict for check in verdicts] == [
            CitationVerdict.VALID,
            CitationVerdict.VALID,
            CitationVerdict.NOT_FETCHED,
            CitationVerdict.NOT_FETCHED,
            CitationVerdict.UNAVAILABLE,
        ]

    async def test_a_new_server_starts_with_an_empty_fetched_record(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Start a new server process with no fetched ids on record."""
        env = evidence_env
        gold = _gold_span_id(env)
        async with Client(_server(env.store, env)) as client:
            await _structured(client, "agrag_fetch_evidence", {"evidence_ids": [gold]})

        async with Client(_server(env.store, env)) as client:
            structured = await _structured(
                client, "agrag_check_citations", _citation_draft([gold])
            )

        verdicts = CheckedAnswer.model_validate(structured).checks
        assert verdicts[0].verdict is CitationVerdict.NOT_FETCHED

    async def test_citation_like_text_in_code_and_link_labels_is_not_a_citation(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Code spans and link labels with evidence-like text are plain text."""
        env = evidence_env
        gold = _gold_span_id(env)
        draft = (
            f"The gold passage says so [{gold}]. "
            "Code `[ev1:bad]` is literal. "
            "Label [ev1:bad](https://example.org) is text. "
            "A lone tick ` splits this. "
            "Open [bracket splits too."
        )
        async with Client(_server(env.store, env)) as client:
            await _structured(client, "agrag_fetch_evidence", {"evidence_ids": [gold]})
            checked = CheckedAnswer.model_validate(
                await _structured(
                    client,
                    "agrag_check_citations",
                    {"question": "What does the gold passage say?", "draft": draft},
                )
            )

        assert checked.problems == []
        assert checked.summary.answer_status == "partial"
        assert checked.summary.uncited_sentences == [
            "Code `[ev1:bad]` is literal.",
            "Label [ev1:bad](https://example.org) is text.",
            "A lone tick ` splits this.",
            "Open [bracket splits too.",
        ]
        assert checked.answer_markdown is not None
        assert "Code `[ev1:bad]` is literal." in checked.answer_markdown

    async def test_truncated_evidence_id_gets_the_malformed_repair_step(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A bare evidence id in brackets is reported like other malformed ids."""
        env = evidence_env
        async with Client(_server(env.store, env)) as client:
            checked = CheckedAnswer.model_validate(
                await _structured(
                    client,
                    "agrag_check_citations",
                    {"question": "What does the source say?", "draft": "Claim [ev1]."},
                )
            )

        [problem] = checked.problems
        assert checked.answer_markdown is None
        assert problem.evidence_id == "[ev1]"
        assert problem.verdict is CitationVerdict.MALFORMED
        assert problem.next_step == "Copy the id exactly from a search or fetch result."


class TestSharedEvidenceTools:
    """Entity and navigation tools keep all reads inside configured scope."""

    async def test_entity_and_navigation_calls_keep_trusted_scope(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Return scoped entity support and hide a valid out-of-scope passage."""
        env = evidence_env
        outside_id = span_evidence_id(env.viber, VIBER_TEXT, 0, 40)

        async with Client(_server(env.store, env)) as client:
            entities = await client.call_tool(
                "agrag_entity_search",
                {
                    "query": "activity",
                    "mode": "lexical",
                    "limit": 5,
                    "include_derived": False,
                },
            )
            assert not entities.is_error, entities.content
            entity_result = entities.structured_content
            assert all(
                passage["document_key"] in _settings(env).scope
                for hit in entity_result["hits"]
                for passage in hit["support"]
            )

            navigation = await client.call_tool(
                "agrag_navigate_document_tree",
                {"evidence_id": outside_id, "relation": "next", "limit": 5},
            )
            assert not navigation.is_error, navigation.content
            assert navigation.structured_content["status"] == "unavailable"

            exploration = await client.call_tool(
                "agrag_explore_relationships",
                {"entity_id": "not-an-entity-id", "include_derived": False},
            )
            assert not exploration.is_error, exploration.content
            assert exploration.structured_content["status"] == "malformed"


class TestOutputLimits:
    """Server caps apply whatever the caller asks for, and results say so."""

    async def test_citation_sources_fit_the_response_budget(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Drop trailing sources and report the count when the budget is tight."""
        env = evidence_env
        ids = [_gold_span_id(env), span_evidence_id(env.harbor, HARBOR_TEXT, 0, 10)]
        async with Client(_server(env.store, env)) as client:
            for evidence_id in ids:
                await _structured(
                    client, "agrag_fetch_evidence", {"evidence_ids": [evidence_id]}
                )
            complete = CheckedAnswer.model_validate(
                await _structured(client, "agrag_check_citations", _citation_draft(ids))
            )
        assert len(complete.summary.sources) == 2

        budget = 2 * len(complete.model_dump_json()) - 1
        async with Client(_server(env.store, env, max_response_chars=budget)) as client:
            for evidence_id in ids:
                await _structured(
                    client, "agrag_fetch_evidence", {"evidence_ids": [evidence_id]}
                )
            capped = CheckedAnswer.model_validate(
                await _structured(client, "agrag_check_citations", _citation_draft(ids))
            )

        assert capped.answer_markdown is not None
        assert "[2]" not in capped.answer_markdown
        assert capped.truncated == 1
        assert len(capped.summary.sources) == 1
        assert capped.checks == complete.checks
        assert 2 * len(capped.model_dump_json()) <= budget

    @pytest.mark.parametrize(
        ("limit", "expected_truncated"),
        [(None, False), (10, True), (50, True)],
    )
    async def test_only_explicitly_capped_requests_are_marked_truncated(
        self,
        evidence_env: EvidenceEnv,
        limit: int | None,
        expected_truncated: bool,
    ) -> None:
        """Only explicit over-limit requests are marked truncated by the cap."""
        env = evidence_env
        arguments: dict[str, str | int] = {
            "query": GOLD_SENTENCE,
            "mode": "lexical",
        }
        if limit is not None:
            arguments["limit"] = limit
        async with Client(_server(env.store, env, max_hits=2)) as client:
            structured = await _structured(client, "agrag_search_evidence", arguments)

        result = EvidenceSearchResult.model_validate(structured)
        assert len(result.hits) == 2
        assert result.truncated is expected_truncated

    async def test_too_many_ids_is_a_correctable_tool_error(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Reject a fetch with more ids than the maximum with a tool error."""
        env = evidence_env
        ids = [_gold_span_id(env)] * 3
        async with Client(_server(env.store, env, max_fetch_ids=2)) as client:
            result = await client.call_tool(
                "agrag_fetch_evidence", {"evidence_ids": ids}
            )

        assert result.is_error is True
        assert "at most 2 evidence ids per call" in _text(result)

    async def test_result_over_the_size_limit_drops_hits_and_marks_truncated(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Drop hits over the size limit, and reach every one of them by cursor."""
        env = evidence_env
        arguments = {"query": "lighthouse", "mode": "lexical", "limit": 10}
        async with Client(_server(env.store, env)) as client:
            full = EvidenceSearchReply.model_validate(
                await _structured(client, "agrag_search_evidence", arguments)
            )
            one = EvidenceSearchReply.model_validate(
                await _structured(
                    client, "agrag_search_evidence", {**arguments, "limit": 1}
                )
            )

        def size_of_reply_with(hit: EvidenceSearchHit) -> int:
            reply = full.model_copy(
                update={
                    "hits": [hit],
                    "has_more": True,
                    "next_cursor": one.next_cursor,
                    "truncated": False,
                }
            )
            return 2 * len(reply.model_dump_json())

        # The budget fits exactly the first hit, so the rest must be dropped.
        budget = size_of_reply_with(full.hits[0])

        async with Client(_server(env.store, env, max_response_chars=budget)) as client:
            structured = await _structured(client, "agrag_search_evidence", arguments)

        capped = EvidenceSearchReply.model_validate(structured)
        assert [h.evidence_id for h in capped.hits] == [full.hits[0].evidence_id]
        assert capped.hits == full.hits[:1]
        assert capped.truncated is True
        assert full.has_more is False
        assert full.next_cursor is None
        assert capped.has_more is True
        assert capped.next_cursor is not None
        assert 2 * len(capped.model_dump_json()) <= budget

        # Room for any one hit, so every page can be served. The margin covers
        # a cursor that grows with its position.
        budget = max(size_of_reply_with(hit) for hit in full.hits) + 100
        read: list[EvidenceSearchHit] = []
        cursor = None
        dropped = False
        async with Client(_server(env.store, env, max_response_chars=budget)) as client:
            for _ in full.hits:
                page = EvidenceSearchReply.model_validate(
                    await _structured(
                        client,
                        "agrag_search_evidence",
                        {**arguments, "limit": 3, "cursor": cursor},
                    )
                )
                assert 2 * len(page.model_dump_json()) <= budget
                read.extend(page.hits)
                dropped = dropped or page.truncated
                cursor = page.next_cursor
                if cursor is None:
                    break

        assert dropped is True
        assert cursor is None
        assert read == full.hits

    async def test_passage_too_large_for_the_budget_is_a_named_error(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Name the id of a passage too big for the budget; empty results still fit."""
        env = evidence_env
        passage = "The observatory records calibration measurements. " * 40
        await env.graph.add(documents=[make_document(env.keep, passage)])
        search = {"query": "observatory", "mode": "lexical"}
        no_match = {"query": "unknown", "mode": "lexical"}
        async with Client(_server(env.store, env)) as client:
            full = EvidenceSearchResult.model_validate(
                await _structured(client, "agrag_search_evidence", search)
            )
            empty = await _structured(client, "agrag_search_evidence", no_match)
        first_id = full.hits[0].evidence_id
        second_id = span_evidence_id(env.harbor, HARBOR_TEXT, 0, 10)
        budget = 2 * len(EvidenceSearchReply.model_validate(empty).model_dump_json())

        async with Client(_server(env.store, env, max_response_chars=budget)) as client:
            searched = await client.call_tool("agrag_search_evidence", search)
            fetched = await client.call_tool(
                "agrag_fetch_evidence", {"evidence_ids": [first_id, second_id]}
            )
            nothing = await _structured(client, "agrag_search_evidence", no_match)

        for result in (searched, fetched):
            assert result.is_error is True
            assert first_id in _text(result)
            assert "MCP_MAX_RESPONSE_CHARS" in _text(result)
        assert EvidenceSearchResult.model_validate(nothing).hits == []


@pytest.mark.neo4j_only
class TestStoreFailures:
    """Store failures give fixed messages, and index gaps stay data."""

    async def test_store_error_gives_fixed_message_and_no_details(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Report a failed store with the fixed message and no store details."""
        env = evidence_env

        async def fail() -> None:
            raise RuntimeError("bolt password leaked in the driver message")

        store = _HookedStore(env.store)
        async with Client(_server(store, env, embedder=BagOfWordsEmbedder())) as client:
            store.before_read = fail
            result = await client.call_tool(
                "agrag_search_evidence", {"query": _LEXICAL_QUERY, "mode": "lexical"}
            )

        assert result.is_error is True
        assert (
            _text(result)
            == f"Error executing tool agrag_search_evidence: {_STORE_UNAVAILABLE}"
        )
        assert "leaked" not in str(result.structured_content)

    async def test_missing_index_reports_index_not_ready_not_an_empty_list(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Report a missing index as index_not_ready, not as no match."""
        env = evidence_env
        store = _HookedStore(env.store, hide_lexical_index=True)
        async with Client(_server(store, env)) as client:
            structured = await _structured(
                client,
                "agrag_search_evidence",
                {"query": _LEXICAL_QUERY, "mode": "lexical"},
            )

        result = EvidenceSearchResult.model_validate(structured)
        assert result.status is EvidenceSearchStatus.INDEX_NOT_READY


@pytest.mark.neo4j_only
class TestEmbeddingModelMismatch:
    """Placement and index mismatches are refused before vectors are searched."""

    async def test_index_changes_take_effect_without_restarting_the_server(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Observe a missing, created, replaced, and repaired vector index."""
        env = evidence_env
        store = _HookedStore(env.store, vector_dimensions=None)
        async with Client(_server(store, env)) as client:
            for mode in ("semantic", "hybrid"):
                structured = await _structured(
                    client,
                    "agrag_search_evidence",
                    {"query": _HYBRID_QUERY, "mode": mode},
                )
                result = EvidenceSearchResult.model_validate(structured)
                assert result.status is EvidenceSearchStatus.INDEX_NOT_READY
                assert result.failures == []

            store.vector_dimensions = VECTOR_DIMENSIONS
            structured = await _structured(
                client,
                "agrag_search_evidence",
                {"query": _HYBRID_QUERY, "mode": "semantic"},
            )
            assert (
                EvidenceSearchResult.model_validate(structured).status
                is EvidenceSearchStatus.OK
            )

            store.vector_dimensions = VECTOR_DIMENSIONS + 1
            refused = await client.call_tool(
                "agrag_search_evidence", {"query": _HYBRID_QUERY, "mode": "semantic"}
            )
            assert refused.is_error is True
            assert _EMBEDDING_MISMATCH in _text(refused)
            structured = await _structured(
                client,
                "agrag_search_evidence",
                {"query": _LEXICAL_QUERY, "mode": "hybrid"},
            )
            result = EvidenceSearchResult.model_validate(structured)
            assert result.status is EvidenceSearchStatus.PARTIAL
            assert result.hits
            assert all(hit.legs == [EvidenceSearchLeg.LEXICAL] for hit in result.hits)

            store.vector_dimensions = VECTOR_DIMENSIONS
            structured = await _structured(
                client,
                "agrag_search_evidence",
                {"query": _HYBRID_QUERY, "mode": "semantic"},
            )
            result = EvidenceSearchResult.model_validate(structured)
            assert result.status is EvidenceSearchStatus.OK
            assert result.hits
            assert all(hit.legs == [EvidenceSearchLeg.SEMANTIC] for hit in result.hits)

    async def test_semantic_search_refuses_a_mismatched_index(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Refuse a semantic search with a fixed tool error."""
        env = evidence_env
        store = _HookedStore(env.store, vector_dimensions=VECTOR_DIMENSIONS + 1)
        server = _server(store, env, embedder=BagOfWordsEmbedder())
        async with Client(server) as client:
            result = await client.call_tool(
                "agrag_search_evidence", {"query": _HYBRID_QUERY, "mode": "semantic"}
            )

        assert result.is_error is True
        assert _text(result) == (
            f"Error executing tool agrag_search_evidence: {_EMBEDDING_MISMATCH}"
        )

    async def test_hybrid_search_returns_lexical_hits_and_reports_the_leg(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Return the lexical hits with the semantic leg reported as a failure."""
        env = evidence_env
        store = _HookedStore(env.store, vector_dimensions=VECTOR_DIMENSIONS + 1)
        server = _server(store, env, embedder=BagOfWordsEmbedder())
        async with Client(server) as client:
            structured = await _structured(
                client,
                "agrag_search_evidence",
                {"query": _LEXICAL_QUERY, "mode": "hybrid", "limit": 5},
            )
        lexical = await search_evidence(
            env.store,
            BagOfWordsEmbedder(),
            _LEXICAL_QUERY,
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=_settings(env).scope,
        )

        result = EvidenceSearchResult.model_validate(structured)
        assert result.status is EvidenceSearchStatus.PARTIAL
        assert result.failures == [
            LegFailure(leg=EvidenceSearchLeg.SEMANTIC, message=_EMBEDDING_MISMATCH)
        ]
        assert result.hits
        assert [hit.evidence_id for hit in result.hits] == [
            hit.evidence_id for hit in lexical.hits
        ]
        assert all(hit.legs == [EvidenceSearchLeg.LEXICAL] for hit in result.hits)

    async def test_lexical_search_is_unaffected_by_a_mismatched_index(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Answer a lexical search the same as a direct lexical search."""
        env = evidence_env
        store = _HookedStore(env.store, vector_dimensions=VECTOR_DIMENSIONS + 1)
        server = _server(store, env, embedder=BagOfWordsEmbedder())
        async with Client(server) as client:
            structured = await _structured(
                client,
                "agrag_search_evidence",
                {"query": _LEXICAL_QUERY, "mode": "lexical", "limit": 5},
            )
        direct = await search_evidence(
            env.store,
            BagOfWordsEmbedder(),
            _LEXICAL_QUERY,
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=_settings(env).scope,
        )

        result = EvidenceSearchResult.model_validate(structured)
        assert result.hits
        assert all(hit.score > 0 for hit in result.hits)
        # Parallel corpus writes change full-text scores between the two calls.
        exclude = {"hits": {"__all__": {"score"}}}
        assert result.model_dump(exclude=exclude) == direct.model_dump(exclude=exclude)

    async def test_semantic_search_works_with_the_matching_embedder(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Run a semantic search with an embedder that matches the index."""
        env = evidence_env
        async with Client(_server(env.store, env)) as client:
            structured = await _structured(
                client,
                "agrag_search_evidence",
                {"query": _HYBRID_QUERY, "mode": "semantic", "limit": 5},
            )

        result = EvidenceSearchResult.model_validate(structured)
        assert result.status is EvidenceSearchStatus.OK
        assert result.failures == []
        assert result.hits
        assert all(EvidenceSearchLeg.SEMANTIC in hit.legs for hit in result.hits)

    async def test_too_small_response_budget_returns_a_tool_error(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Do not return even an empty result envelope above the configured cap."""
        env = evidence_env
        async with Client(_server(env.store, env, max_response_chars=1)) as client:
            result = await client.call_tool(
                "agrag_search_evidence", {"query": "unknown", "mode": "lexical"}
            )

        assert result.is_error is True
        assert "too small for an empty result" in _text(result)


@pytest.mark.neo4j_only
class TestCancellation:
    """A cancelled search leaves the graph and the next call unaffected."""

    async def test_cancelled_search_changes_no_counts_and_the_next_call_answers(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Keep the graph unchanged and keep serving after a cancelled search."""
        env = evidence_env
        block = _BlockFirstRead()
        store = _HookedStore(env.store)
        arguments = {"query": _LEXICAL_QUERY, "mode": "lexical"}
        before = await _counts(env)

        async with Client(_server(store, env, embedder=BagOfWordsEmbedder())) as client:
            store.before_read = block
            call = asyncio.create_task(
                client.call_tool("agrag_search_evidence", arguments)
            )
            await asyncio.wait_for(block.entered.wait(), timeout=30)
            call.cancel()
            with suppress(asyncio.CancelledError):
                await call

            assert await _counts(env) == before
            structured = await _structured(client, "agrag_search_evidence", arguments)

        assert EvidenceSearchResult.model_validate(structured).hits


def _without_id(outcome: FetchOutcome) -> dict[str, Any]:
    """Return an outcome without its requested id."""
    return outcome.model_dump(exclude={"evidence_id"})


def _text(result: Any) -> str:
    """Return the text of the first content block of a tool result."""
    return result.content[0].text


class TestScopeDiagnostics:
    """The server tells the caller when a scope entry matches no document."""

    async def test_startup_warns_about_a_scope_key_that_matches_no_document(
        self, evidence_env: EvidenceEnv, caplog: pytest.LogCaptureFixture
    ) -> None:
        """Startup counts the wrong keys in its warning and leaves them out."""
        unmatched_key = evidence_env.key("missing")
        settings = McpServerSettings(
            scope_document_keys=f"{evidence_env.keep},{unmatched_key}", _env_file=None
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        with caplog.at_level(logging.WARNING):
            async with Client(server) as client:
                await client.list_tools()

        assert "1 document scope entries match no stored document" in caplog.text
        assert unmatched_key not in caplog.text

    async def test_failed_startup_scope_check_keeps_the_server_running(
        self, evidence_env: EvidenceEnv, caplog: pytest.LogCaptureFixture
    ) -> None:
        """A failed scope check does not stop startup or leak the store error."""
        env = evidence_env

        async def fail() -> None:
            raise RuntimeError("bolt password leaked in the driver message")

        store = _HookedStore(env.store)
        store.before_read = fail
        server = _server(store, env)
        with caplog.at_level(logging.WARNING):
            async with Client(server) as client:
                listing = await client.list_tools()

        tool_names = {tool.name for tool in listing.tools}
        assert "agrag_search_evidence" in tool_names
        assert "Could not check the document scope at startup" in caplog.text
        assert "leaked" not in caplog.text

    async def test_search_result_lists_unmatched_scope_entries(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A search through the server carries the unmatched scope key."""
        unmatched_key = evidence_env.key("missing")
        settings = McpServerSettings(
            scope_document_keys=f"{evidence_env.keep},{unmatched_key}", _env_file=None
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            structured = await _structured(
                client, "agrag_search_evidence", {"query": _LEXICAL_QUERY}
            )

        assert EvidenceSearchResult.model_validate(structured).unmatched_scope == [
            unmatched_key
        ]


__all__ = ["EvidenceSearchHit"]


@pytest.mark.parametrize("map_path", [False, True])
async def test_renders_checked_draft_with_source_references(
    tmp_path: Path, map_path: bool
) -> None:
    """Render local and inline citations and report claims without a source."""
    source = tmp_path / "setup.md"
    source.write_text(
        "---\ntitle: Setup manual\ndate: 2026-11-29\n---\n"
        "# Setup\n\n## Network\n\nEnable the connector.\n\n"
        "## Access\n\nRotate the password.\n"
    )
    roots = {str(tmp_path): "https://example.org/docs?plain=1"} if map_path else {}

    async with isolated_test_store() as (store, _):
        await store.connect()
        embedder = BagOfWordsEmbedder()
        graph = await Graph.open(
            schema=DEFAULT_SCHEMA,
            graph_store=store,
            embedder=embedder,
            extractor=NoEntityExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(min_size=0),
        )
        await graph.add(sources=source)
        await graph.add(text="Migration finishes on Friday.")
        settings = McpServerSettings(source_link_roots=roots, _env_file=None)
        async with Client(build_server(store, embedder, settings)) as client:
            ids = []
            for query in ("connector", "rotate", "Friday"):
                found = EvidenceSearchResult.model_validate(
                    await _structured(
                        client,
                        "agrag_search_evidence",
                        {"query": query, "mode": "lexical"},
                    )
                )
                ids.append(found.hits[0].evidence_id)
            assert len(set(ids)) == 3
            question = "How do I set up and migrate?"
            draft = (
                f"Enable the connector [{ids[0]}]. Rotate the password [{ids[1]}]. "
                f"Migration finishes on Friday [{ids[2]}]. "
                "The downtime is unknown [see notes. "
                "The example uses `[ev1:example]`."
            )
            draft_arguments = {"question": question, "draft": draft}
            await _structured(client, "agrag_fetch_evidence", {"evidence_ids": ids[:2]})
            rejected = CheckedAnswer.model_validate(
                await _structured(client, "agrag_check_citations", draft_arguments)
            )
            assert rejected.answer_markdown is None
            assert [
                problem.model_dump(mode="json") for problem in rejected.problems
            ] == [
                {
                    "evidence_id": ids[2],
                    "verdict": "not_fetched",
                    "next_step": (
                        "Fetch it with agrag_fetch_evidence, then check again."
                    ),
                }
            ]

            await _structured(client, "agrag_fetch_evidence", {"evidence_ids": ids[2:]})
            checked = CheckedAnswer.model_validate(
                await _structured(client, "agrag_check_citations", draft_arguments)
            )
            malformed = CheckedAnswer.model_validate(
                await _structured(
                    client,
                    "agrag_check_citations",
                    {"question": question, "draft": "Claim [ev1:bad]."},
                )
            )
            assert malformed.answer_markdown is None
            assert malformed.summary.answer_status == "not_found"
            assert malformed.problems[0].evidence_id == "[ev1:bad]"
            assert malformed.problems[0].verdict is CitationVerdict.MALFORMED

        assert checked.problems == []
        assert checked.summary.answer_status == "partial"
        assert checked.summary.question == question
        assert checked.summary.uncited_sentences == [
            "The downtime is unknown [see notes.",
            "The example uses `[ev1:example]`.",
        ]
        assert checked.answer_markdown is not None
        assert "### Sources" in checked.answer_markdown
        location = ", lines 9-9" if map_path else ""
        assert f"Setup manual › Setup › Network{location}, 2026-11-29" in (
            checked.answer_markdown
        )
        assert checked.answer_markdown.count("[1]") == 3
        assert "Migration finishes on Friday [2]." in checked.answer_markdown
        assert checked.summary.sources[1].link is None
        expected_link = (
            "https://example.org/docs/setup.md?plain=1#L9-L9"
            if map_path
            else f"{source}:9-9"
        )
        assert checked.summary.sources[0].link == expected_link
        markdown_reference = expected_link if map_path else "setup.md:9-9"
        assert markdown_reference in checked.answer_markdown
        if map_path:
            assert "[[1]](https://example.org/docs/setup.md?plain=1#L13-L13)" in (
                checked.answer_markdown
            )
        write_artifact("checked_answer", checked.model_dump(mode="json"))
