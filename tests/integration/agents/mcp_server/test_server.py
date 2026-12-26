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
from agrag.common.data_models.default_schema import DEFAULT_SCHEMA
from agrag.common.data_models.evidence import (
    CheckedAnswer,
    CitationVerdict,
    EvidenceSearchMode,
    FetchOutcome,
    FetchResult,
    FetchStatus,
)
from agrag.common.data_models.theme_search import ThemeResult
from agrag.embedding.base import Embedder
from agrag.evidence import check_citations, fetch_evidence, search_evidence
from agrag.graphdb.neo4j import Neo4jGraphStore
from agrag.graphdb.settings import Neo4jSettings
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from agrag.mcp_server.server import build_server
from agrag.mcp_server.settings import McpServerSettings
from tests.integration._backend import isolated_test_store
from tests.integration.e2e._artifact import write_artifact
from tests.integration.retrieval.evidence._corpus import (
    GOLD_SENTENCE,
    HARBOR_TEXT,
    KEEP_TEXT,
    VIBER_TEXT,
    BagOfWordsEmbedder,
    NoEntityExtractor,
    locate,
    make_document,
    span_evidence_id,
)
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_LEXICAL_QUERY = "keep upload activity database"
_COUNT_QUERY = (
    "MATCH (d:Document) WHERE d.document_key STARTS WITH $prefix "
    "OPTIONAL MATCH (d)-[r]->(c) "
    "RETURN count(DISTINCT d) AS documents, count(DISTINCT c) AS targets, "
    "count(r) AS edges"
)
_STORE_UNAVAILABLE = "evidence store unavailable"
_GOLD_START, _GOLD_END = locate(KEEP_TEXT, GOLD_SENTENCE)


class _HookedStore(Neo4jGraphStore):
    """A Neo4j store whose reads can be delayed or failed.

    Reads, writes and connections go through the wrapped store, which the test
    corpus was written with. The server's startup job recovery writes through
    this store, so it must reach the same live driver as the reads.

    Args:
        inner: The store that answers the reads.

    Attributes:
        before_read: Awaited before each read. It can block or raise. Tests set
            it after the server connects, so the startup reads still succeed.
    """

    def __init__(self, inner: Neo4jGraphStore) -> None:
        super().__init__(settings=Neo4jSettings())
        self._inner = inner
        self.before_read: Callable[[], Awaitable[None]] | None = None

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
        return await self._inner.execute_read(query, parameters, timeout=timeout)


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
            "agrag_fetch_evidence",
            "agrag_get_schema",
            "agrag_list_matches",
            "agrag_preview_communities",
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

    async def test_wrong_argument_type_is_reported_as_a_tool_error(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A schema argument error reaches the client and names the argument."""
        async with Client(_server(evidence_env.store, evidence_env)) as client:
            response = await client.call_tool(
                "agrag_fetch_evidence", {"evidence_ids": "not-a-list"}
            )

        assert response.is_error
        assert "evidence_ids" in str(response.content)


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
        assert "fetch" in problem.next_step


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
        assert "at most 2" in _text(result)

    async def test_passage_too_large_for_the_budget_is_a_named_error(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Name the id of a passage too big for the budget, and keep small ones."""
        env = evidence_env
        passage = "The observatory records calibration measurements. " * 40
        await env.graph.add(documents=[make_document(env.keep, passage)])
        found = await search_evidence(
            env.store,
            BagOfWordsEmbedder(),
            "observatory",
            mode=EvidenceSearchMode.LEXICAL,
            scope=_settings(env).scope,
        )
        first_id = found.hits[0].evidence_id
        second_id = span_evidence_id(env.harbor, HARBOR_TEXT, 0, 10)
        async with Client(_server(env.store, env)) as client:
            small = await _structured(
                client, "agrag_fetch_evidence", {"evidence_ids": [second_id]}
            )
        budget = 2 * len(FetchResult.model_validate(small).model_dump_json())

        async with Client(_server(env.store, env, max_response_chars=budget)) as client:
            fetched = await client.call_tool(
                "agrag_fetch_evidence", {"evidence_ids": [first_id, second_id]}
            )
            kept = await _structured(
                client, "agrag_fetch_evidence", {"evidence_ids": [second_id]}
            )

        assert fetched.is_error is True
        assert first_id in _text(fetched)
        assert "MCP_MAX_RESPONSE_CHARS" in _text(fetched)
        assert FetchResult.model_validate(kept).outcomes[0].status is FetchStatus.OK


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
                "agrag_fetch_evidence", {"evidence_ids": [_gold_span_id(env)]}
            )

        assert result.is_error is True
        assert _STORE_UNAVAILABLE in _text(result)
        assert "leaked" not in str(result.content)
        assert "leaked" not in str(result.structured_content)


@pytest.mark.neo4j_only
class TestCancellation:
    """A cancelled read leaves the graph and the next call unaffected."""

    async def test_cancelled_read_changes_no_counts_and_the_next_call_answers(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Keep the graph unchanged and keep serving after a cancelled read."""
        env = evidence_env
        block = _BlockFirstRead()
        store = _HookedStore(env.store)
        arguments = {"evidence_ids": [_gold_span_id(env)]}
        before = await _counts(env)

        async with Client(_server(store, env, embedder=BagOfWordsEmbedder())) as client:
            store.before_read = block
            call = asyncio.create_task(
                client.call_tool("agrag_fetch_evidence", arguments)
            )
            await asyncio.wait_for(block.entered.wait(), timeout=30)
            call.cancel()
            with suppress(asyncio.CancelledError):
                await call

            assert await _counts(env) == before
            structured = await _structured(client, "agrag_fetch_evidence", arguments)

        outcome = FetchResult.model_validate(structured).outcomes[0]
        assert outcome.status is FetchStatus.OK
        assert outcome.text == GOLD_SENTENCE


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

        assert any(
            record.levelno == logging.WARNING
            and "scope" in record.getMessage()
            and "1" in record.getMessage().split()
            for record in caplog.records
        )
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
        assert "agrag_fetch_evidence" in tool_names
        assert any(
            record.levelno >= logging.WARNING and "scope" in record.getMessage()
            for record in caplog.records
        )
        assert "leaked" not in caplog.text

    async def test_theme_result_lists_unmatched_scope_entries(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A theme search through the server carries the unmatched scope key."""
        unmatched_key = evidence_env.key("missing")
        settings = McpServerSettings(
            scope_document_keys=f"{evidence_env.keep},{unmatched_key}", _env_file=None
        )
        server = build_server(evidence_env.store, BagOfWordsEmbedder(), settings)
        async with Client(server) as client:
            structured = await _structured(
                client, "agrag_search_themes", {"query": _LEXICAL_QUERY}
            )

        assert ThemeResult.model_validate(structured).unmatched_scope == [unmatched_key]


@pytest.mark.parametrize("map_path", [False, True])
async def test_renders_checked_draft_with_source_references(  # noqa: PLR0915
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
            listed = await _structured(client, "agrag_list_documents", {})
            scope = frozenset(row["document_key"] for row in listed["documents"])
            ids = []
            for query in ("connector", "rotate", "Friday"):
                found = await search_evidence(
                    store,
                    embedder,
                    query,
                    mode=EvidenceSearchMode.LEXICAL,
                    scope=scope,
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
            [unfetched] = rejected.problems
            assert (unfetched.evidence_id, unfetched.verdict) == (
                ids[2],
                CitationVerdict.NOT_FETCHED,
            )
            assert "agrag_fetch_evidence" in unfetched.next_step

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
