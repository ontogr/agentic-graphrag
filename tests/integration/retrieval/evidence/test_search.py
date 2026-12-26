"""Integration tests for evidence search over the authored corpus.

Search runs against a real Neo4j with the authored corpus from ``_corpus``.
The embedder is the bag-of-words fake, so the semantic leg is deterministic.
Gold passages are found by locating authored sentences, and a hit covers a
gold passage when its chunk range contains the gold range.
"""

import itertools
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from agrag.chunking import Chunker
from agrag.common.data_models.chunk import CHUNK_FULLTEXT_PROPERTIES, CHUNK_LABEL
from agrag.common.data_models.evidence import (
    EvidenceCoverage,
    EvidenceSearchHit,
    EvidenceSearchLeg,
    EvidenceSearchMode,
    EvidenceSearchResult,
    EvidenceSearchStatus,
    FetchStatus,
    IndexState,
    LegFailure,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.cypher.document_runs import runs_progress_query
from agrag.cypher.schema import (
    FULLTEXT_COPY_PREFIX,
    fulltext_index_name,
    vector_index_name,
)
from agrag.evidence import SearchCursorError, fetch_evidence, search_evidence
from agrag.graphdb.neo4j import Neo4jGraphStore
from agrag.graphdb.relate import RelateGraphStore
from agrag.ingestion.graph import Graph
from agrag.ingestion.settings import ExtractionSettings
from tests.integration._backend import build_test_store
from tests.integration.retrieval.evidence._corpus import (
    GOLD_SENTENCE,
    HARBOR_TEXT_V2,
    HEADED_HEADING,
    KEEP_TEXT,
    VECTOR_DIMENSIONS,
    BagOfWordsEmbedder,
    NoEntityExtractor,
    locate,
    make_document,
    make_headed_document,
    make_sectioned_document,
    make_table_document,
    sha256_of,
)
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_QUERY = "do you keep and upload my activity to your database"
_GOLD_START, _GOLD_END = locate(KEEP_TEXT, GOLD_SENTENCE)
_EMBEDDING_MISMATCH = (
    "the query embedding model does not match the stored vectors; set the same "
    "EMBEDDING_* settings that ingestion used or use lexical mode"
)


def _covers_gold(hit: EvidenceSearchHit, keep_key: str) -> bool:
    """Return whether a hit's chunk range contains the gold sentence.

    The offsets locate the sentence in the Keep notice, so a chunk of another
    document that spans the same offsets does not cover it.
    """
    if hit.document_key != keep_key:
        return False
    location = hit.location
    if location.char_start is None or location.char_end is None:
        return False
    return location.char_start <= _GOLD_START and location.char_end >= _GOLD_END


def _gold_positions(hits: list[EvidenceSearchHit], keep_key: str) -> list[int]:
    """Return the 0-based positions of hits that cover the gold sentence."""
    return [index for index, hit in enumerate(hits) if _covers_gold(hit, keep_key)]


def _hide_index(
    store: Neo4jGraphStore,
    monkeypatch: pytest.MonkeyPatch,
    *,
    name: str,
    state: str,
    replacement_name: str | None = None,
) -> None:
    """Make SHOW INDEXES report one index in a given state, or leave it out.

    A test database shares one set of indexes across parallel workers, so the
    readiness check is exercised by changing what the store reports for one
    index. The real index is never dropped.
    """
    original_execute_read = store.execute_read

    async def execute_read(
        query: str,
        parameters: Mapping[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> list[dict[str, Any]]:
        rows = await original_execute_read(query, parameters, timeout=timeout)
        if "SHOW INDEXES" not in query:
            return rows
        if state == "missing":
            return [row for row in rows if row["name"] != name]
        return [
            {
                **row,
                "name": replacement_name or row["name"],
                "state": state,
            }
            if row["name"] == name
            else row
            for row in rows
        ]

    monkeypatch.setattr(store, "execute_read", execute_read)


@pytest.fixture
def embedder() -> Iterator[BagOfWordsEmbedder]:
    """Return a fresh bag-of-words embedder."""
    yield BagOfWordsEmbedder()


class TestLexicalSearch:
    """Full-text search finds the gold passage among the authored documents."""

    async def test_finds_the_gold_passage_within_the_top_five(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """The gold chunk ranks in the top five lexical hits from the Keep notice."""
        result = await search_evidence(
            evidence_env.store,
            embedder,
            _QUERY,
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset(
                {evidence_env.keep, evidence_env.viber, evidence_env.harbor}
            ),
        )

        assert result.status is EvidenceSearchStatus.OK
        positions = _gold_positions(result.hits, evidence_env.keep)
        assert positions and positions[0] < 5
        assert result.hits[positions[0]].document_key == evidence_env.keep
        assert result.hits[positions[0]].legs == [EvidenceSearchLeg.LEXICAL]

    async def test_query_with_lucene_operators_is_safe(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """Operator characters and keywords in user text are treated as plain terms."""
        hostile = 'keep AND (upload OR) NOT ~2 "database" +activity -my : ^ \\ [ ] {x}'

        result = await search_evidence(
            evidence_env.store,
            embedder,
            hostile,
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({evidence_env.keep}),
        )

        assert result.status is EvidenceSearchStatus.OK
        assert _gold_positions(result.hits, evidence_env.keep)

    async def test_no_match_gives_an_empty_list_with_a_clear_status(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """A query with no indexed term returns no hits and the no-match status."""
        result = await search_evidence(
            evidence_env.store,
            embedder,
            "xylophone quasar zeppelin",
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({evidence_env.keep, evidence_env.viber}),
        )

        assert result.hits == []
        assert result.status is EvidenceSearchStatus.NO_MATCH
        assert result.failures == []
        assert result.index_state is IndexState.READY
        assert result.has_more is False
        assert result.coverage is EvidenceCoverage.EXHAUSTED

    async def test_query_without_any_term_is_no_match(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """A query made only of symbols has no terms, so it matches nothing."""
        result = await search_evidence(
            evidence_env.store,
            embedder,
            "+++ ((( ]]]",
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({evidence_env.keep}),
        )

        assert result.hits == []
        assert result.status is EvidenceSearchStatus.NO_MATCH
        assert result.failures == []
        assert result.coverage is EvidenceCoverage.UNKNOWN


class TestHeadingPaths:
    """Keyword search finds passages by the headings above them."""

    async def test_keyword_search_finds_a_table_by_its_section_heading(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """A heading word finds the table under it, without being in its text."""
        key = evidence_env.key("pricing")
        await evidence_env.graph.add(
            documents=[
                make_table_document(
                    key, "Bravo Pricing", [["item", "price"], ["lamp", "12"]]
                )
            ]
        )

        result = await search_evidence(
            evidence_env.store,
            embedder,
            "bravo",
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({key}),
        )

        assert result.status is EvidenceSearchStatus.OK
        hit = result.hits[0]
        assert hit.heading_path == ["Bravo Pricing"]
        fetched = await fetch_evidence(
            evidence_env.store, [hit.evidence_id], scope=frozenset({key})
        )
        text = fetched.outcomes[0].text
        assert text is not None
        assert text.startswith("| item | price |")
        assert "Bravo" not in text

        rows = await evidence_env.store.execute_read(
            "MATCH (:Document {document_key: $key})-[:HAS_PART]->(c:Chunk) "
            "WHERE c.text IS NOT NULL RETURN c.text AS text",
            {"key": key},
        )
        assert all(not row["text"].endswith("Bravo Pricing") for row in rows)

    async def test_keyword_search_finds_a_heading_longer_than_the_chunk_size(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """A heading kept only in metadata is still searchable by a word in it."""
        heading = "Foxtrot " + " ".join(f"term{n}" for n in range(70))
        key = evidence_env.key("longheading")
        await evidence_env.graph.add(
            documents=[
                make_sectioned_document(
                    key, [(heading, ["A short body sentence about lanterns."])]
                )
            ]
        )

        result = await search_evidence(
            evidence_env.store,
            embedder,
            "foxtrot",
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({key}),
        )

        assert result.status is EvidenceSearchStatus.OK
        assert result.hits[0].heading_path == [heading]

    async def test_heading_is_in_the_text_of_the_first_chunk_of_its_section(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """A heading stays with the first text of a long section, once."""
        heading = "Charlie Termination"
        filler = " ".join(f"filler{n}" for n in range(150))
        key = evidence_env.key("charlie")
        await evidence_env.graph.add(
            documents=[make_sectioned_document(key, [(heading, [filler])])]
        )

        result = await search_evidence(
            evidence_env.store,
            embedder,
            "charlie",
            mode=EvidenceSearchMode.LEXICAL,
            limit=10,
            scope=frozenset({key}),
        )
        assert result.status is EvidenceSearchStatus.OK

        fetched = await fetch_evidence(
            evidence_env.store,
            [hit.evidence_id for hit in result.hits],
            scope=frozenset({key}),
        )
        texts = [outcome.text or "" for outcome in fetched.outcomes]
        with_heading = [text for text in texts if text.startswith(f"{heading}\n\n")]
        assert len(with_heading) == 1

    async def test_outer_heading_without_body_is_kept_in_the_next_chunk(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """An empty section's heading travels into the next section's chunk."""
        outer = (
            "Juliet alpha bravo delta echo foxtrot golf hotel "
            "india kilo lima mike november oscar"
        )
        key = evidence_env.key("nested")
        document = make_sectioned_document(
            key,
            [(outer, []), ("Clause One", ["The clause sets out the delivery terms."])],
        )
        document.sections[1] = document.sections[1].model_copy(
            update={"depth": 2, "parent": 0}
        )
        await evidence_env.graph.add(documents=[document])

        result = await search_evidence(
            evidence_env.store,
            embedder,
            "juliet",
            mode=EvidenceSearchMode.LEXICAL,
            limit=10,
            scope=frozenset({key}),
        )
        assert result.status is EvidenceSearchStatus.OK

        fetched = await fetch_evidence(
            evidence_env.store,
            [hit.evidence_id for hit in result.hits],
            scope=frozenset({key}),
        )
        assert any(
            outcome.text is not None and outer in outcome.text
            for outcome in fetched.outcomes
        )


class TestSemanticSearch:
    """Vector search finds the gold passage with the bag-of-words embedder."""

    async def test_finds_the_gold_passage_within_the_top_five(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """The gold chunk ranks in the top five semantic hits."""
        result = await search_evidence(
            evidence_env.store,
            embedder,
            _QUERY,
            mode=EvidenceSearchMode.SEMANTIC,
            limit=5,
            scope=frozenset(
                {evidence_env.keep, evidence_env.viber, evidence_env.harbor}
            ),
        )

        assert result.status is EvidenceSearchStatus.OK
        positions = _gold_positions(result.hits, evidence_env.keep)
        assert positions and positions[0] < 5
        assert result.hits[positions[0]].legs == [EvidenceSearchLeg.SEMANTIC]


class TestHeadedChunks:
    """A chunk whose text starts with a heading is addressed by a chunk id."""

    async def test_headed_chunk_hit_fetches_the_chunk_text(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """A hit on a headed chunk has a chunk id, and fetch returns its full text."""
        key = evidence_env.key("headed")
        await evidence_env.graph.add(documents=[make_headed_document(key)])

        result = await search_evidence(
            evidence_env.store,
            embedder,
            "lighthouse keeper fog",
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({key}),
        )

        assert result.status is EvidenceSearchStatus.OK
        hit = result.hits[0]
        assert hit.evidence_id.startswith("ev1:c:")
        fetched = await fetch_evidence(
            evidence_env.store,
            [hit.evidence_id],
            scope=frozenset({key}),
        )
        assert fetched.outcomes[0].status is FetchStatus.OK
        assert fetched.outcomes[0].text is not None
        assert fetched.outcomes[0].text.startswith(HEADED_HEADING)
        assert fetched.outcomes[0].heading_path == [HEADED_HEADING]
        assert hit.text == fetched.outcomes[0].text
        assert hit.version_id
        assert fetched.outcomes[0].version_id == hit.version_id


class _FailingEmbedder(BagOfWordsEmbedder):
    """Embedder whose endpoint is unreachable."""

    async def embed(self, texts: Sequence[str]) -> list[list[float]]:
        """Raise with an error that carries endpoint details."""
        raise RuntimeError("embedding endpoint refused connection at 10.0.0.5")


class TestHybridSearch:
    """Hybrid search fuses both legs and returns each passage once."""

    async def test_failed_semantic_leg_keeps_lexical_hits_with_a_fixed_message(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Lexical hits are returned as partial, and the failure text is generic."""
        result = await search_evidence(
            evidence_env.store,
            _FailingEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=5,
            scope=frozenset(
                {evidence_env.keep, evidence_env.viber, evidence_env.harbor}
            ),
        )

        assert result.status is EvidenceSearchStatus.PARTIAL
        assert result.failures == [
            LegFailure(leg=EvidenceSearchLeg.SEMANTIC, message="search leg failed")
        ]
        positions = _gold_positions(result.hits, evidence_env.keep)
        assert len(positions) == 1
        assert result.hits[positions[0]].legs == [EvidenceSearchLeg.LEXICAL]
        assert result.coverage is EvidenceCoverage.INTERRUPTED
        assert "10.0.0.5" not in result.model_dump_json()


class _FakeLongestFirstReranker:
    """Reranker that prefers long passages, which reverses the fused favourite."""

    async def __call__(self, query: str, texts: Sequence[str]) -> list[float]:
        """Return the length of each text as its score."""
        return [float(len(text)) for text in texts]


class TestHybridSearchFusion:
    """Hybrid search fuses both legs and returns each passage once."""

    @pytest.mark.parametrize(
        ("mode", "reranker"),
        [
            *((mode, None) for mode in EvidenceSearchMode),
            (EvidenceSearchMode.HYBRID, _FakeLongestFirstReranker()),
        ],
    )
    async def test_every_limit_and_page_size_reads_one_ranking(
        self,
        evidence_env: EvidenceEnv,
        embedder: BagOfWordsEmbedder,
        mode: EvidenceSearchMode,
        reranker: _FakeLongestFirstReranker | None,
    ) -> None:
        """A limit gives the start of the ranking and cursor pages give all of it.

        Ties are ordered by evidence id, and pages of changing size neither repeat
        nor skip a passage.
        """
        # Copies of one text get equal scores from both indexes.
        text = "The quasar survey keeps its activity records in the harbor database."
        texts = {evidence_env.key(f"copy-{i}"): text for i in range(12)}
        texts[evidence_env.key("closer")] = "Quasar quasar quasar."
        await evidence_env.graph.add(
            documents=[make_document(key, body) for key, body in texts.items()]
        )

        async def search(limit: int, cursor: str | None = None) -> EvidenceSearchResult:
            result = await search_evidence(
                evidence_env.store,
                embedder,
                "quasar",
                mode=mode,
                scope=frozenset(texts),
                limit=limit,
                cursor=cursor,
                reranker=reranker,
            )
            assert result.status is EvidenceSearchStatus.OK
            assert result.reranked is (reranker is not None)
            return result

        whole = await search(50)
        ranked = whole.hits
        assert len(ranked) == len(texts)
        assert ranked == sorted(ranked, key=lambda hit: (-hit.score, hit.evidence_id))
        assert whole.next_cursor is None
        for limit in (1, 3, 7):
            assert (await search(limit)).hits == ranked[:limit]

        read: list[EvidenceSearchHit] = []
        cursor = None
        for size in itertools.cycle((1, 3, 2)):
            page = await search(size, cursor)
            assert page.hits
            read.extend(page.hits)
            assert len(read) <= len(ranked)
            cursor = page.next_cursor
            assert page.has_more is (cursor is not None)
            assert page.has_more is (len(read) < len(ranked))
            if cursor is None:
                break
        assert read == ranked

    async def test_returns_the_gold_passage_once_with_both_legs(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """The gold chunk appears once and lists lexical and semantic as legs."""
        result = await search_evidence(
            evidence_env.store,
            embedder,
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=5,
            scope=frozenset(
                {evidence_env.keep, evidence_env.viber, evidence_env.harbor}
            ),
        )

        assert result.status is EvidenceSearchStatus.OK
        assert len({hit.evidence_id for hit in result.hits}) == len(result.hits)
        positions = _gold_positions(result.hits, evidence_env.keep)
        assert len(positions) == 1
        assert set(result.hits[positions[0]].legs) == {
            EvidenceSearchLeg.LEXICAL,
            EvidenceSearchLeg.SEMANTIC,
        }


class TestContinuationRefused:
    """A cursor continues only the search and the text that made it."""

    @pytest.mark.parametrize(
        ("change", "reason"),
        [
            ({"cursor": ""}, "malformed"),
            ({"cursor": "not-a-cursor"}, "malformed"),
            ({"query": "lighthouse keeper"}, "different_search"),
            ({"mode": EvidenceSearchMode.SEMANTIC}, "different_search"),
            ({"scope": frozenset({"*"})}, "different_search"),
        ],
    )
    async def test_cursor_that_does_not_fit_the_search_is_refused(
        self,
        evidence_env: EvidenceEnv,
        embedder: BagOfWordsEmbedder,
        change: dict[str, Any],
        reason: str,
    ) -> None:
        """Bad text and another query, mode or scope never restart from the top."""
        search: dict[str, Any] = {
            "query": "lighthouse",
            "mode": EvidenceSearchMode.LEXICAL,
            "scope": frozenset({evidence_env.harbor}),
            "limit": 2,
        }
        first = await search_evidence(evidence_env.store, embedder, **search)

        with pytest.raises(SearchCursorError) as error:
            await search_evidence(
                evidence_env.store,
                embedder,
                **{**search, "cursor": first.next_cursor, **change},
            )

        assert error.value.reason == reason

    async def test_updated_document_makes_the_cursor_stale(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """A page of the new version never follows a page of the old one."""

        async def search(cursor: str | None = None) -> EvidenceSearchResult:
            return await search_evidence(
                evidence_env.store,
                embedder,
                "lighthouse",
                mode=EvidenceSearchMode.LEXICAL,
                scope=frozenset({evidence_env.harbor}),
                limit=2,
                cursor=cursor,
            )

        first = await search()
        await evidence_env.graph.update(evidence_env.harbor, text=HARBOR_TEXT_V2)

        with pytest.raises(SearchCursorError) as error:
            await search(first.next_cursor)

        assert error.value.reason == "stale"

    async def test_later_page_with_every_leg_failed_is_a_failed_result(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """An outage is reported as a failure, not as a changed ranking."""

        async def search(
            using: BagOfWordsEmbedder, cursor: str | None = None
        ) -> EvidenceSearchResult:
            return await search_evidence(
                evidence_env.store,
                using,
                _QUERY,
                mode=EvidenceSearchMode.SEMANTIC,
                scope=frozenset({evidence_env.harbor}),
                limit=2,
                cursor=cursor,
            )

        first = await search(embedder)
        assert first.next_cursor is not None

        later = await search(_FailingEmbedder(), first.next_cursor)

        assert later.status is EvidenceSearchStatus.FAILED
        assert later.hits == []
        assert later.next_cursor is None


class TestScope:
    """Search returns evidence only from the documents in scope."""

    async def test_scope_without_the_document_returns_no_gold_passage(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """With only the Viber notice in scope, no Keep passage is returned."""
        result = await search_evidence(
            evidence_env.store,
            embedder,
            _QUERY,
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({evidence_env.viber}),
        )

        assert result.status is EvidenceSearchStatus.OK
        assert result.hits
        assert {hit.document_key for hit in result.hits} == {evidence_env.viber}

    async def test_empty_scope_returns_no_hits_and_says_so(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """An empty scope is a distinct status, not a search of everything."""
        result = await search_evidence(
            evidence_env.store,
            embedder,
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=5,
            scope=frozenset(),
        )

        assert result.hits == []
        assert result.status is EvidenceSearchStatus.EMPTY_SCOPE
        assert result.coverage is EvidenceCoverage.UNKNOWN

    @pytest.mark.parametrize(
        ("limit", "expected_hits", "has_more"),
        [(3, 3, True), (4, 4, False), (1500, 4, False)],
    )
    async def test_returns_visible_matches_up_to_the_limit_and_says_if_more_follow(
        self,
        evidence_env: EvidenceEnv,
        embedder: BagOfWordsEmbedder,
        limit: int,
        expected_hits: int,
        has_more: bool,
    ) -> None:
        """The document has four lighthouse chunks, and a full page is not cut."""
        result = await search_evidence(
            evidence_env.store,
            embedder,
            "lighthouse",
            mode=EvidenceSearchMode.LEXICAL,
            limit=limit,
            scope=frozenset({evidence_env.harbor}),
        )

        assert result.status is EvidenceSearchStatus.OK
        assert len(result.hits) == expected_hits
        assert {hit.document_key for hit in result.hits} == {evidence_env.harbor}
        assert result.has_more is has_more
        assert result.truncated is False
        assert result.coverage is EvidenceCoverage.EXHAUSTED


@pytest.mark.neo4j_only
class TestIndexReadiness:
    """Search reports index_not_ready instead of an empty list."""

    @pytest.mark.parametrize("state", ["POPULATING", "missing"])
    async def test_lexical_reports_index_not_ready(
        self,
        evidence_env: EvidenceEnv,
        embedder: BagOfWordsEmbedder,
        monkeypatch: pytest.MonkeyPatch,
        state: str,
    ) -> None:
        """A full-text index that is not ONLINE gives the not-ready status."""
        store = evidence_env.store
        assert isinstance(store, Neo4jGraphStore)
        _hide_index(
            store,
            monkeypatch,
            name=fulltext_index_name("Chunk", CHUNK_FULLTEXT_PROPERTIES),
            state=state,
        )

        wrong = evidence_env.key("does-not-exist")

        result = await search_evidence(
            store,
            embedder,
            _QUERY,
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({evidence_env.keep, wrong}),
        )

        assert result.status is EvidenceSearchStatus.INDEX_NOT_READY
        assert result.index_state is IndexState.NOT_READY
        assert result.hits == []
        assert result.unmatched_scope == [wrong]

    @pytest.mark.parametrize(
        ("mode", "index_name"),
        [
            (
                EvidenceSearchMode.LEXICAL,
                fulltext_index_name("Chunk", CHUNK_FULLTEXT_PROPERTIES),
            ),
            (EvidenceSearchMode.SEMANTIC, vector_index_name("Chunk", "embedding")),
        ],
    )
    async def test_reports_renamed_index_not_ready(
        self,
        evidence_env: EvidenceEnv,
        embedder: BagOfWordsEmbedder,
        monkeypatch: pytest.MonkeyPatch,
        mode: EvidenceSearchMode,
        index_name: str,
    ) -> None:
        """A differently named index cannot satisfy the search call."""
        store = evidence_env.store
        assert isinstance(store, Neo4jGraphStore)
        _hide_index(
            store,
            monkeypatch,
            name=index_name,
            state="ONLINE",
            replacement_name="unexpected_index",
        )

        result = await search_evidence(
            store,
            embedder,
            _QUERY,
            mode=mode,
            limit=5,
            scope=frozenset({evidence_env.keep}),
        )

        assert result.status is EvidenceSearchStatus.INDEX_NOT_READY
        assert result.index_state is IndexState.NOT_READY
        assert result.hits == []

    @pytest.mark.parametrize("state", ["POPULATING", "missing"])
    async def test_semantic_reports_index_not_ready(
        self,
        evidence_env: EvidenceEnv,
        embedder: BagOfWordsEmbedder,
        monkeypatch: pytest.MonkeyPatch,
        state: str,
    ) -> None:
        """A vector index that is not ONLINE gives the not-ready status."""
        store = evidence_env.store
        assert isinstance(store, Neo4jGraphStore)
        _hide_index(
            store,
            monkeypatch,
            name=vector_index_name("Chunk", "embedding"),
            state=state,
        )

        result = await search_evidence(
            store,
            embedder,
            _QUERY,
            mode=EvidenceSearchMode.SEMANTIC,
            limit=5,
            scope=frozenset({evidence_env.keep}),
        )

        assert result.status is EvidenceSearchStatus.INDEX_NOT_READY
        assert result.index_state is IndexState.NOT_READY
        assert result.hits == []


class TestLegacyChunkIndex:
    """A real index downgrade blocks search until graph open restores the index."""

    async def test_old_text_index_is_not_ready_until_graph_open_adds_heading_index(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """A text-only index is not ready, and graph open restores both matches."""
        store = evidence_env.store
        if isinstance(store, (Neo4jGraphStore, RelateGraphStore)):
            await store.execute_write(
                "DROP INDEX "
                f"{fulltext_index_name(CHUNK_LABEL, CHUNK_FULLTEXT_PROPERTIES)} "
                "IF EXISTS"
            )
        else:
            await store.execute_write(
                f"DROP FULLTEXT INDEX FOR (n:{CHUNK_LABEL}) "
                f"ON (n.{FULLTEXT_COPY_PREFIX}heading_text)"
            )
        await store.ensure_fulltext_index(label=CHUNK_LABEL, properties=["text"])

        key = evidence_env.key("legacy")
        await evidence_env.graph.add(
            documents=[
                make_table_document(
                    key, "Bravo Pricing", [["item", "price"], ["lamp", "12"]]
                )
            ]
        )

        legacy_result = await search_evidence(
            store,
            embedder,
            "bravo",
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({key}),
        )

        assert legacy_result.status is EvidenceSearchStatus.INDEX_NOT_READY
        assert legacy_result.index_state is IndexState.NOT_READY
        assert legacy_result.hits == []

        await Graph.open(
            schema=GraphSchema(name="evidence", version="1", entities=[], relations=[]),
            graph_store=store,
            embedder=BagOfWordsEmbedder(),
            extractor=NoEntityExtractor(),
            extraction_settings=ExtractionSettings(mode="gliner"),
            chunker=Chunker(size=60),
        )

        body_result = await search_evidence(
            store,
            embedder,
            "lamp",
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({key}),
        )
        heading_result = await search_evidence(
            store,
            embedder,
            "bravo",
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({key}),
        )

        assert body_result.status is EvidenceSearchStatus.OK
        assert heading_result.status is EvidenceSearchStatus.OK
        body_hits = [hit for hit in body_result.hits if hit.document_key == key]
        heading_hits = [hit for hit in heading_result.hits if hit.document_key == key]
        assert body_hits
        assert heading_hits
        assert {hit.evidence_id for hit in body_hits} & {
            hit.evidence_id for hit in heading_hits
        }
        assert all(
            hit.heading_path == ["Bravo Pricing"] for hit in [*body_hits, *heading_hits]
        )


class TestHistory:
    """Search returns only current text after a document update."""

    async def test_after_update_only_new_text_is_found_and_limit_is_filled(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """Superseded chunks do not take result slots; the new chunks fill the limit."""
        await evidence_env.graph.update(evidence_env.harbor, text=HARBOR_TEXT_V2)

        result: EvidenceSearchResult = await search_evidence(
            evidence_env.store,
            embedder,
            "lighthouse",
            mode=EvidenceSearchMode.LEXICAL,
            limit=3,
            scope=frozenset({evidence_env.harbor}),
        )

        assert result.status is EvidenceSearchStatus.OK
        assert len(result.hits) == 3
        current_hash = sha256_of(HARBOR_TEXT_V2)
        assert {hit.content_hash for hit in result.hits} == {current_hash}


class TestSearchFailures:
    """Read errors stay inside search's contract."""

    @pytest.mark.neo4j_only
    async def test_index_state_read_error_returns_a_failed_result(
        self,
        evidence_env: EvidenceEnv,
        embedder: BagOfWordsEmbedder,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A failed index read gives the failed status and no error text."""
        store = evidence_env.store
        original_execute_read = store.execute_read

        async def execute_read(
            query: str,
            parameters: Mapping[str, Any] | None = None,
            *,
            timeout: float | None = None,
        ) -> list[dict[str, Any]]:
            if "SHOW INDEXES" in query:
                raise RuntimeError("connection reset by peer at 10.0.0.9")
            return await original_execute_read(query, parameters, timeout=timeout)

        monkeypatch.setattr(store, "execute_read", execute_read)

        result = await search_evidence(
            store,
            embedder,
            _QUERY,
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({evidence_env.keep}),
        )

        assert result.status is EvidenceSearchStatus.FAILED
        assert result.hits == []
        assert "10.0.0.9" not in result.model_dump_json()

    async def test_failed_run_status_read_keeps_the_hits_and_reports_it(
        self,
        evidence_env: EvidenceEnv,
        embedder: BagOfWordsEmbedder,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Only the run status is lost, so the hits and the status stand."""
        store = evidence_env.store

        async def search() -> EvidenceSearchResult:
            return await search_evidence(
                store,
                embedder,
                _QUERY,
                mode=EvidenceSearchMode.LEXICAL,
                limit=5,
                scope=frozenset({evidence_env.keep}),
            )

        healthy = await search()
        original_execute_read = store.execute_read

        async def execute_read(
            query: str,
            parameters: Mapping[str, Any] | None = None,
            *,
            timeout: float | None = None,
        ) -> list[dict[str, Any]]:
            if query == runs_progress_query():
                raise RuntimeError("connection reset by peer at 10.0.0.9")
            return await original_execute_read(query, parameters, timeout=timeout)

        monkeypatch.setattr(store, "execute_read", execute_read)

        result = await search()

        assert result.status is EvidenceSearchStatus.OK
        assert result.hits
        assert [hit.evidence_id for hit in result.hits] == [
            hit.evidence_id for hit in healthy.hits
        ]
        assert [failure.leg for failure in result.failures] == [
            EvidenceSearchLeg.RUN_STATUS
        ]
        assert "10.0.0.9" not in result.model_dump_json()

    @pytest.mark.neo4j_only
    async def test_index_with_the_right_name_but_another_label_is_not_ready(
        self,
        evidence_env: EvidenceEnv,
        embedder: BagOfWordsEmbedder,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A same-named index on another label is not used for search."""
        store = evidence_env.store
        assert isinstance(store, Neo4jGraphStore)
        original_execute_read = store.execute_read
        name = fulltext_index_name("Chunk", CHUNK_FULLTEXT_PROPERTIES)

        async def execute_read(
            query: str,
            parameters: Mapping[str, Any] | None = None,
            *,
            timeout: float | None = None,
        ) -> list[dict[str, Any]]:
            rows = await original_execute_read(query, parameters, timeout=timeout)
            if "SHOW INDEXES" not in query:
                return rows
            return [
                {**row, "labelsOrTypes": ["Document"]} if row["name"] == name else row
                for row in rows
            ]

        monkeypatch.setattr(store, "execute_read", execute_read)

        result = await search_evidence(
            store,
            embedder,
            _QUERY,
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({evidence_env.keep}),
        )

        assert result.status is EvidenceSearchStatus.INDEX_NOT_READY
        assert result.index_state is IndexState.NOT_READY


class TestReAddedDocument:
    """Adding a key again with new text hides the earlier text from search."""

    async def test_earlier_text_is_not_searchable_after_a_second_add(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """Only the text of the latest add is searchable."""
        replacement = (
            "The orchard ledger lists apples, pears and plums for the autumn fair."
        )
        await evidence_env.graph.add(
            documents=[make_document(evidence_env.keep, replacement)]
        )

        old_result = await search_evidence(
            evidence_env.store,
            embedder,
            _QUERY,
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({evidence_env.keep}),
        )
        new_result = await search_evidence(
            evidence_env.store,
            embedder,
            "orchard ledger apples",
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({evidence_env.keep}),
        )

        assert _gold_positions(old_result.hits, evidence_env.keep) == []
        assert new_result.hits
        assert {hit.content_hash for hit in new_result.hits} == {sha256_of(replacement)}


class TestTelemetry:
    """Full-text search terms do not reach exported span attributes."""

    @pytest.mark.neo4j_only
    async def test_search_terms_are_not_exported_as_span_attributes(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """No span attribute carries the words the user searched for."""
        exporter = InMemorySpanExporter()
        provider = TracerProvider()
        provider.add_span_processor(SimpleSpanProcessor(exporter))
        store = build_test_store(tracer=provider.get_tracer("agrag-test"))
        await store.connect()
        try:
            await search_evidence(
                store,
                embedder,
                "lighthouse",
                mode=EvidenceSearchMode.LEXICAL,
                limit=4,
                scope=frozenset({evidence_env.harbor}),
            )
        finally:
            await store.close()

        values = [
            str(value)
            for span in exporter.get_finished_spans()
            for value in (span.attributes or {}).values()
        ]
        assert values
        assert not any("lighthouse" in value for value in values)


class _MismatchedEmbedder(BagOfWordsEmbedder):
    """The bag-of-words fake reporting one dimension more than the index."""

    async def dimensions(self) -> int:
        """Return one more dimension than the Chunk vector index has."""
        return VECTOR_DIMENSIONS + 1


class TestDimensionMismatch:
    """A query embedder that does not match the stored vectors loses one leg."""

    async def test_hybrid_runs_lexical_only_and_reports_the_mismatch(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Hybrid returns the lexical hits as partial with the mismatch failure."""
        result = await search_evidence(
            evidence_env.store,
            _MismatchedEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.HYBRID,
            limit=5,
            scope=frozenset(
                {evidence_env.keep, evidence_env.viber, evidence_env.harbor}
            ),
        )

        assert result.status is EvidenceSearchStatus.PARTIAL
        assert result.failures == [
            LegFailure(leg=EvidenceSearchLeg.SEMANTIC, message=_EMBEDDING_MISMATCH)
        ]
        positions = _gold_positions(result.hits, evidence_env.keep)
        assert positions
        assert result.hits[positions[0]].legs == [EvidenceSearchLeg.LEXICAL]
        assert result.coverage is EvidenceCoverage.INTERRUPTED

    async def test_semantic_fails_with_the_mismatch_message(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Semantic mode returns the failed status with the mismatch failure."""
        result = await search_evidence(
            evidence_env.store,
            _MismatchedEmbedder(),
            _QUERY,
            mode=EvidenceSearchMode.SEMANTIC,
            limit=5,
            scope=frozenset({evidence_env.keep}),
        )

        assert result.status is EvidenceSearchStatus.FAILED
        assert result.hits == []
        assert result.coverage is EvidenceCoverage.UNKNOWN
        assert result.failures == [
            LegFailure(leg=EvidenceSearchLeg.SEMANTIC, message=_EMBEDDING_MISMATCH)
        ]


class TestStaleHitsFillTheWindow:
    """Hidden full-text hits never stop paging while live hits remain below them."""

    async def test_live_hits_below_out_of_scope_deleted_and_superseded_hits(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """The live passage is found even though many higher-ranked hits are hidden."""
        decoy_text = "keep upload activity database " * 2
        out_of_scope = [evidence_env.key(f"out-{i}") for i in range(30)]
        deleted = [evidence_env.key(f"deleted-{i}") for i in range(30)]
        superseded = [evidence_env.key(f"superseded-{i}") for i in range(30)]
        live = evidence_env.key("live")
        await evidence_env.graph.add(
            documents=[
                make_document(key, decoy_text)
                for key in [*out_of_scope, *deleted, *superseded]
            ]
            + [
                make_document(
                    live,
                    "We keep and upload your activity to our database. The "
                    "lighthouse crew logs the weather in a long ledger of quiet "
                    "nights for the harbor keeper.",
                )
            ]
        )
        for key in deleted:
            await evidence_env.graph.delete_document(key)
        for key in superseded:
            await evidence_env.graph.update(key, text="lighthouse harbor gasket")

        result = await search_evidence(
            evidence_env.store,
            embedder,
            _QUERY,
            mode=EvidenceSearchMode.LEXICAL,
            limit=3,
            scope=frozenset({live, *superseded}),
        )

        assert result.status is EvidenceSearchStatus.OK
        assert result.truncated is False
        assert result.hits
        assert {hit.document_key for hit in result.hits} == {live}


class TestDocumentScopeGrammar:
    """Folder prefixes and ``*`` select documents, and wrong keys are listed."""

    async def test_folder_prefix_and_star_entries_search_matching_documents(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """A prefix selects every document under it, and ``*`` selects all."""
        prefix = evidence_env.key("")
        prefixed = await search_evidence(
            evidence_env.store,
            embedder,
            _QUERY,
            scope=frozenset({prefix}),
        )
        starred = await search_evidence(
            evidence_env.store,
            embedder,
            _QUERY,
            scope=frozenset({"*"}),
        )

        assert prefixed.status is EvidenceSearchStatus.OK
        assert starred.status is EvidenceSearchStatus.OK
        assert prefixed.hits
        assert starred.hits
        assert {hit.document_key for hit in prefixed.hits} <= {
            evidence_env.keep,
            evidence_env.viber,
            evidence_env.harbor,
        }

    async def test_unmatched_scope_entry_is_listed_on_the_result(
        self, evidence_env: EvidenceEnv, embedder: BagOfWordsEmbedder
    ) -> None:
        """A scope key that matches no stored document is reported to the caller."""
        wrong = evidence_env.key("does-not-exist")
        result = await search_evidence(
            evidence_env.store,
            embedder,
            _QUERY,
            scope=frozenset({wrong}),
        )

        assert result.unmatched_scope == [wrong]
