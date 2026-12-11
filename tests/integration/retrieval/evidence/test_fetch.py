"""Integration tests for exact evidence fetch over the authored corpus.

Each test builds span or chunk ids from authored text and offsets, then checks
what the store returns. Text is compared with slices of the authored strings,
so the expected values do not depend on the code under test.
"""

import json
from uuid import UUID, uuid4

from agrag.common.data_models.document import (
    Document,
    DocumentFamily,
    DocumentSection,
    SourceFormat,
    Unit,
    UnitKind,
)
from agrag.common.data_models.evidence import (
    CitationVerdict,
    EvidenceKind,
    EvidenceReference,
    EvidenceSearchMode,
    FetchOutcome,
    FetchStatus,
    VersionStatus,
)
from agrag.common.data_models.navigation import NavigationRelation, NavigationStatus
from agrag.evidence import (
    check_citations,
    fetch_evidence,
    navigate_document_tree,
    search_evidence,
)
from agrag.evidence.ids import encode_evidence_id
from tests.integration.retrieval.evidence._corpus import (
    GOLD_SENTENCE,
    HARBOR_SENTENCE,
    HARBOR_TEXT,
    HARBOR_TEXT_V2,
    HEADED_BODY,
    HEADED_HEADING,
    HEADED_TEXT,
    KEEP_TEXT,
    BagOfWordsEmbedder,
    locate,
    make_headed_document,
    make_sectioned_document,
    sha256_of,
    span_evidence_id,
)
from tests.integration.retrieval.evidence.conftest import EvidenceEnv


_GOLD_START, _GOLD_END = locate(KEEP_TEXT, GOLD_SENTENCE)
_SALT_SENTENCE = (
    "Salt air had worn the iron railings on the gallery, so painters stripped them "
    "back to bare metal."
)


async def _open_chunk_ranges(
    env: EvidenceEnv, document_key: str
) -> list[tuple[int, int]]:
    """Return the text ranges of the open chunks of one document.

    Used only to check that a test range really crosses chunk boundaries.
    """
    rows = await env.store.execute_read(
        "MATCH (:Document {document_key: $key})-[r:HAS_PART]->(c:Chunk) "
        "WHERE r.invalid_at IS NULL "
        "RETURN c.provenance AS provenance",
        {"key": document_key},
    )
    ranges: list[tuple[int, int]] = []
    for row in rows:
        provenance = json.loads(row["provenance"])
        if provenance["kind"] == "text":
            ranges.append((provenance["char_start"], provenance["char_end"]))
    return ranges


async def _fetch_one(
    env: EvidenceEnv,
    evidence_id: str,
    *,
    scope_keys: frozenset[str] | None = None,
    max_chars: int = 8000,
) -> FetchOutcome:
    """Fetch one id with the given scope, defaulting to every corpus document."""
    scope = (
        scope_keys
        if scope_keys is not None
        else frozenset({env.keep, env.viber, env.harbor})
    )
    result = await fetch_evidence(
        env.store, [evidence_id], scope=scope, max_chars=max_chars
    )
    assert len(result.outcomes) == 1
    return result.outcomes[0]


class TestExactFetch:
    """Span and chunk references return exact text with version status."""

    async def test_gold_span_returns_the_gold_sentence_exactly(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """The span over the gold sentence returns that sentence and nothing else."""
        evidence_id = span_evidence_id(
            evidence_env.keep, KEEP_TEXT, _GOLD_START, _GOLD_END
        )

        outcome = await _fetch_one(evidence_env, evidence_id)

        assert outcome.status is FetchStatus.OK
        assert outcome.text == GOLD_SENTENCE
        assert outcome.document_key == evidence_env.keep
        assert outcome.content_hash == sha256_of(KEEP_TEXT)
        assert outcome.covered_range == (_GOLD_START, _GOLD_END)
        assert outcome.partial is False
        assert outcome.version_status is VersionStatus.LATEST_INGEST

    async def test_span_across_chunk_boundaries_is_exact(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A range that crosses several chunks returns the exact authored slice."""
        start, _ = locate(HARBOR_TEXT, HARBOR_SENTENCE)
        _, end = locate(HARBOR_TEXT, _SALT_SENTENCE)
        ranges = await _open_chunk_ranges(evidence_env, evidence_env.harbor)
        crossed = [chunk for chunk in ranges if chunk[0] < end and start < chunk[1]]
        assert len(crossed) >= 2

        outcome = await _fetch_one(
            evidence_env, span_evidence_id(evidence_env.harbor, HARBOR_TEXT, start, end)
        )

        assert outcome.status is FetchStatus.OK
        assert outcome.text == HARBOR_TEXT[start:end]
        assert outcome.partial is False

    async def test_range_over_uncovered_tail_returns_the_covered_part(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Text past the last chunk is cut to the covered part and marked partial."""
        await evidence_env.graph.update(evidence_env.harbor, text=HARBOR_TEXT_V2)
        content_end = len(HARBOR_TEXT_V2.rstrip())
        start = content_end - 40

        outcome = await _fetch_one(
            evidence_env,
            span_evidence_id(
                evidence_env.harbor, HARBOR_TEXT_V2, start, len(HARBOR_TEXT_V2)
            ),
        )

        assert outcome.status is FetchStatus.PARTIAL
        assert outcome.text == HARBOR_TEXT_V2[start:content_end]
        assert outcome.covered_range == (start, content_end)
        assert outcome.partial is True

    async def test_range_starting_in_uncovered_lead_in_returns_the_covered_part(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Skip text no chunk holds at the start, and mark the range partial."""
        text = "\n\n" + HARBOR_TEXT
        await evidence_env.graph.update(evidence_env.harbor, text=text)
        lead = len(text) - len(text.lstrip())
        end = lead + 60

        outcome = await _fetch_one(
            evidence_env,
            span_evidence_id(evidence_env.harbor, text, 0, end),
        )

        assert outcome.status is FetchStatus.PARTIAL
        assert outcome.text == text[lead:end]
        assert outcome.covered_range == (lead, end)
        assert outcome.partial is True

    async def test_both_versions_remain_fetchable_after_update(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Old and new ids return their exact text and respective version status."""
        start, end = locate(HARBOR_TEXT, HARBOR_SENTENCE)
        old_id = span_evidence_id(evidence_env.harbor, HARBOR_TEXT, start, end)
        await evidence_env.graph.update(evidence_env.harbor, text=HARBOR_TEXT_V2)

        outcome = await _fetch_one(evidence_env, old_id)

        assert outcome.status is FetchStatus.OK
        assert outcome.text == HARBOR_TEXT[start:end]
        assert outcome.version_status is VersionStatus.EARLIER_INGEST
        assert outcome.content_hash == sha256_of(HARBOR_TEXT)

        new_sentence = "The crew replaced the brass lantern gasket on the third landing"
        start = HARBOR_TEXT_V2.index(new_sentence)
        end = start + len(new_sentence)

        outcome = await _fetch_one(
            evidence_env,
            span_evidence_id(evidence_env.harbor, HARBOR_TEXT_V2, start, end),
        )

        assert outcome.status is FetchStatus.OK
        assert outcome.text == HARBOR_TEXT_V2[start:end]
        assert outcome.version_status is VersionStatus.LATEST_INGEST

    async def test_chunk_reference_returns_the_chunk_text(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A chunk reference returns the stored text of that chunk."""
        rows = await evidence_env.store.execute_read(
            "MATCH (:Document {document_key: $key})-[r:HAS_PART]->(c:Chunk) "
            "WHERE r.invalid_at IS NULL RETURN c.id AS id, c.text AS text "
            "ORDER BY c.index LIMIT 1",
            {"key": evidence_env.keep},
        )
        chunk_id, chunk_text = rows[0]["id"], rows[0]["text"]
        reference = EvidenceReference(
            kind=EvidenceKind.CHUNK,
            document_node_id=Document.node_id_for(document_key=evidence_env.keep),
            content_hash_prefix=sha256_of(KEEP_TEXT)[:16],
            chunk_id=UUID(chunk_id),
        )

        outcome = await _fetch_one(evidence_env, encode_evidence_id(reference))

        assert outcome.status is FetchStatus.OK
        assert outcome.text == chunk_text
        assert outcome.version_status is VersionStatus.LATEST_INGEST

    async def test_wrong_content_hash_is_unavailable(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A reference whose hash matches no stored version is unavailable."""
        reference = EvidenceReference(
            kind=EvidenceKind.SPAN,
            document_node_id=Document.node_id_for(document_key=evidence_env.keep),
            content_hash_prefix="0" * 16,
            char_start=_GOLD_START,
            char_end=_GOLD_END,
        )

        outcome = await _fetch_one(evidence_env, encode_evidence_id(reference))

        assert outcome.status is FetchStatus.UNAVAILABLE
        assert outcome.text is None


class TestCollidingPrefixes:
    """Two stored versions that share a 16-character hash prefix are not joined."""

    async def test_span_is_unavailable_when_two_hashes_share_the_prefix(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A second full hash under the same prefix makes the id unreadable."""
        await evidence_env.store.execute_write(
            "MATCH (:Document {document_key: $key})-[:HAS_PART]->(c:Chunk) "
            "WITH c ORDER BY c.index LIMIT 1 SET c.content_hash = $tampered",
            {
                "key": evidence_env.keep,
                "tampered": sha256_of(KEEP_TEXT)[:16] + "0" * 48,
            },
        )

        outcome = await _fetch_one(
            evidence_env,
            span_evidence_id(evidence_env.keep, KEEP_TEXT, _GOLD_START, _GOLD_END),
        )

        assert outcome.status is FetchStatus.UNAVAILABLE
        assert outcome.text is None


class TestHeadedChunkSpans:
    """A packed heading stays out of the source-aligned span text."""

    async def test_span_over_headed_body_returns_the_exact_source_text(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A span under a heading fetches the body without the heading line."""
        key = evidence_env.key("headed")
        await evidence_env.graph.add(documents=[make_headed_document(key)])
        start = HEADED_TEXT.index(HEADED_BODY[0])
        end = start + len(HEADED_BODY[0])

        outcome = await _fetch_one(
            evidence_env,
            span_evidence_id(key, HEADED_TEXT, start, end),
            scope_keys=frozenset({key}),
        )

        assert outcome.status is FetchStatus.OK
        assert outcome.text == HEADED_BODY[0]
        assert outcome.covered_range == (start, end)
        assert outcome.heading_path == [HEADED_HEADING]

    async def test_span_crossing_a_chunk_with_an_inline_heading_is_exact(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A range crossing from a headed chunk to the next returns the source slice."""
        alpha = " ".join(f"alpha{n}" for n in range(60))
        golf = " ".join(f"golf{n}" for n in range(60))
        key = evidence_env.key("headed-boundary")
        document = make_sectioned_document(
            key, [("Alpha Records", [alpha]), ("Golf Notes", [golf])]
        )
        text = document.text
        await evidence_env.graph.add(documents=[document])
        ranges = await _open_chunk_ranges(evidence_env, key)
        golf_start = text.index(golf)
        start, end = golf_start + 20, golf_start + 250
        crossed = [chunk for chunk in ranges if chunk[0] < end and start < chunk[1]]
        assert len(crossed) >= 2

        headed_rows = await evidence_env.store.execute_read(
            "MATCH (:Document {document_key: $key})-[r:HAS_PART]->(c:Chunk) "
            "WHERE r.invalid_at IS NULL AND c.text STARTS WITH $heading "
            "RETURN c.body_text AS body",
            {"key": key, "heading": "Golf Notes\n\n"},
        )
        assert headed_rows
        assert all("Golf Notes" not in row["body"] for row in headed_rows)

        outcome = await _fetch_one(
            evidence_env,
            span_evidence_id(key, text, start, end),
            scope_keys=frozenset({key}),
        )

        assert outcome.status is FetchStatus.OK
        assert outcome.text == text[start:end]
        assert "Golf Notes" not in outcome.text
        assert outcome.covered_range == (start, end)

        narrower = span_evidence_id(key, text, start + 4, end - 4)
        checks = await check_citations(
            evidence_env.store,
            [narrower],
            [outcome.evidence_id],
            scope=frozenset({key}),
        )
        assert checks.checks[0].verdict is CitationVerdict.VALID

    async def test_span_over_a_short_intro_and_a_headed_section_is_exact(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A span over an unheaded intro and the headed text after it is exact."""
        intro = "A short note comes before the first heading."
        golf = "The golf club met on the second Tuesday of each month."
        key = evidence_env.key("intro-then-heading")
        document = make_sectioned_document(key, [("", [intro]), ("Golf Notes", [golf])])
        text = document.text
        await evidence_env.graph.add(documents=[document])
        start, end = text.index(intro), text.index(golf) + len(golf)
        ranges = await _open_chunk_ranges(evidence_env, key)
        assert any(chunk[0] <= start and end <= chunk[1] for chunk in ranges)

        outcome = await _fetch_one(
            evidence_env,
            span_evidence_id(key, text, start, end),
            scope_keys=frozenset({key}),
        )

        assert outcome.status is FetchStatus.OK
        assert outcome.text == text[start:end]

    async def test_headed_chunk_span_navigates_and_cites_its_source_text(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A headed span resolves for navigation and cites a fetched range."""
        key = evidence_env.key("headed-roundtrip")
        await evidence_env.graph.add(documents=[make_headed_document(key)])
        start = HEADED_TEXT.index(HEADED_BODY[0])
        end = start + len(HEADED_BODY[0])
        span_id = span_evidence_id(key, HEADED_TEXT, start, end)
        scope = frozenset({key})

        navigation = await navigate_document_tree(
            evidence_env.store,
            span_id,
            NavigationRelation.PARENT,
            scope=scope,
        )

        assert navigation.status is NavigationStatus.OK
        assert navigation.items[0].heading_path == [HEADED_HEADING]

        fetched = await _fetch_one(evidence_env, span_id, scope_keys=scope)
        assert fetched.status is FetchStatus.OK
        assert fetched.text == HEADED_BODY[0]

        narrower = span_evidence_id(key, HEADED_TEXT, start + 4, end - 4)
        checks = await check_citations(
            evidence_env.store, [narrower], [span_id], scope=scope
        )
        assert checks.checks[0].verdict is CitationVerdict.VALID


class TestHeadingPaths:
    """Fetched passages carry the heading path above them."""

    async def test_chunk_fetch_returns_its_heading_path(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A headed chunk fetched by id reports the heading above its text."""
        key = evidence_env.key("headed")
        await evidence_env.graph.add(documents=[make_headed_document(key)])

        result = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            "lighthouse keeper fog",
            mode=EvidenceSearchMode.LEXICAL,
            limit=5,
            scope=frozenset({key}),
        )
        assert result.status is not None
        assert result.hits

        outcome = await _fetch_one(
            evidence_env, result.hits[0].evidence_id, scope_keys=frozenset({key})
        )

        assert outcome.status is FetchStatus.OK
        assert outcome.heading_path == [HEADED_HEADING]

    async def test_span_fetch_returns_the_heading_path_of_its_first_chunk(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A span reports the heading of the chunk where the covered range starts."""
        alpha = " ".join(f"alpha{n}" for n in range(70))
        golf = " ".join(f"golf{n}" for n in range(70)) + " Golf players practice."
        key = evidence_env.key("sections")
        await evidence_env.graph.add(
            documents=[
                make_sectioned_document(
                    key, [("Alpha Records", [alpha]), ("Golf Notes", [golf])]
                )
            ]
        )

        result = await search_evidence(
            evidence_env.store,
            BagOfWordsEmbedder(),
            "practice",
            mode=EvidenceSearchMode.LEXICAL,
            limit=20,
            scope=frozenset({key}),
        )
        assert result.status is not None
        hits = [hit for hit in result.hits if hit.document_key == key]
        assert hits
        hit = hits[0]
        assert hit.evidence_id.startswith("ev1:s:")

        outcome = await _fetch_one(
            evidence_env, hit.evidence_id, scope_keys=frozenset({key})
        )

        assert outcome.status is FetchStatus.OK
        assert hit.heading_path == ["Golf Notes"]
        assert outcome.heading_path == hit.heading_path


class TestFetchScopeAndLimits:
    """Fetch hides out-of-scope evidence and states truncation."""

    async def test_out_of_scope_id_has_the_same_shape_as_a_missing_id(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """An out-of-scope id and a nonexistent id give the same unavailable outcome."""
        scope = frozenset({evidence_env.viber})
        real_id = span_evidence_id(evidence_env.keep, KEEP_TEXT, _GOLD_START, _GOLD_END)
        missing_reference = EvidenceReference(
            kind=EvidenceKind.SPAN,
            document_node_id=uuid4(),
            content_hash_prefix=sha256_of(KEEP_TEXT)[:16],
            char_start=_GOLD_START,
            char_end=_GOLD_END,
        )
        missing_id = encode_evidence_id(missing_reference)

        out_of_scope = await _fetch_one(evidence_env, real_id, scope_keys=scope)
        missing = await _fetch_one(evidence_env, missing_id, scope_keys=scope)

        assert out_of_scope.status is FetchStatus.UNAVAILABLE
        assert out_of_scope.model_dump(exclude={"evidence_id"}) == missing.model_dump(
            exclude={"evidence_id"}
        )

    async def test_empty_scope_makes_every_id_unavailable(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """An empty scope does not mean everything; every id is unavailable."""
        evidence_id = span_evidence_id(
            evidence_env.keep, KEEP_TEXT, _GOLD_START, _GOLD_END
        )

        outcome = await _fetch_one(evidence_env, evidence_id, scope_keys=frozenset())

        assert outcome.status is FetchStatus.UNAVAILABLE

    async def test_malformed_id_is_reported_as_malformed(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A string that does not decode gives the malformed status."""
        outcome = await _fetch_one(evidence_env, "ev1:s:not-an-id")

        assert outcome.status is FetchStatus.MALFORMED
        assert outcome.text is None

    async def test_text_over_max_chars_is_truncated_and_says_so(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """Text longer than max_chars is cut, and the outcome says it was cut."""
        evidence_id = span_evidence_id(
            evidence_env.keep, KEEP_TEXT, _GOLD_START, _GOLD_END
        )

        outcome = await _fetch_one(evidence_env, evidence_id, max_chars=10)

        assert outcome.status is FetchStatus.TRUNCATED
        assert outcome.text == GOLD_SENTENCE[:10]
        assert outcome.covered_range == (_GOLD_START, _GOLD_START + 10)

    async def test_folder_prefix_allows_fetch_of_documents_under_it(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A fetch succeeds when a folder prefix covers the passage's document."""
        evidence_id = span_evidence_id(
            evidence_env.keep, KEEP_TEXT, _GOLD_START, _GOLD_END
        )

        outcome = await _fetch_one(
            evidence_env, evidence_id, scope_keys=frozenset({evidence_env.key("")})
        )

        assert outcome.status is FetchStatus.OK
        assert outcome.text == GOLD_SENTENCE


_LINE_FIRST = "Alpha words stay on the first line."
_LINE_THIRD = "Golf words sit on the third line."


def make_line_document(key: str) -> Document:
    """Build a two-paragraph document whose units carry source line ranges.

    The first paragraph is on line 1 and the second on line 3. Both fit one chunk.
    """
    text = f"{_LINE_FIRST}\n\n{_LINE_THIRD}"
    units = [
        Unit(
            kind=UnitKind.PARAGRAPH,
            text=_LINE_FIRST,
            char_start=0,
            char_end=len(_LINE_FIRST),
            line_start=1,
            line_end=1,
        ),
        Unit(
            kind=UnitKind.PARAGRAPH,
            text=_LINE_THIRD,
            char_start=len(text) - len(_LINE_THIRD),
            char_end=len(text),
            line_start=3,
            line_end=3,
        ),
    ]
    return Document(
        text=text,
        title=key.rsplit("/", 1)[-1],
        uri=key,
        document_key=key,
        source_format=SourceFormat.MARKDOWN,
        family=DocumentFamily.PROSE,
        content_hash=sha256_of(text),
        loader_name="inline",
        encoding="utf-8",
        char_count=len(text),
        line_count=3,
        sections=[DocumentSection(heading="", depth=0, units=units)],
    )


class TestSpanLines:
    """A span reports source lines only when its text covers those lines."""

    async def test_span_cut_from_a_chunk_reports_no_lines(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A quote cut from the first paragraph does not claim the chunk's lines."""
        key = evidence_env.key("span-lines-cut")
        document = make_line_document(key)
        await evidence_env.graph.add(documents=[document])

        outcome = await _fetch_one(
            evidence_env,
            span_evidence_id(key, document.text, 0, 10),
            scope_keys=frozenset({key}),
        )

        assert outcome.text == document.text[:10]
        assert outcome.location is not None
        assert outcome.location.line_start is None
        assert outcome.location.line_end is None

    async def test_span_over_whole_units_reports_their_lines(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A span over both paragraphs reports the lines they occupy."""
        key = evidence_env.key("span-lines-whole")
        document = make_line_document(key)
        await evidence_env.graph.add(documents=[document])

        outcome = await _fetch_one(
            evidence_env,
            span_evidence_id(key, document.text, 0, len(document.text)),
            scope_keys=frozenset({key}),
        )

        assert outcome.text == document.text
        assert outcome.location is not None
        assert (outcome.location.line_start, outcome.location.line_end) == (1, 3)


class TestChunkLines:
    """A chunk reference reports source lines only for the text it returns."""

    async def test_chunk_cut_by_max_chars_reports_no_lines(
        self, evidence_env: EvidenceEnv
    ) -> None:
        """A chunk cut to max_chars does not claim the lines of the whole chunk."""
        key = evidence_env.key("chunk-lines-cut")
        document = make_line_document(key)
        await evidence_env.graph.add(documents=[document])
        [row] = await evidence_env.store.execute_read(
            "MATCH (:Document {document_key: $key})-[r:HAS_PART]->(c:Chunk) "
            "WHERE r.invalid_at IS NULL RETURN c.id AS id",
            {"key": key},
        )
        reference = EvidenceReference(
            kind=EvidenceKind.CHUNK,
            document_node_id=Document.node_id_for(document_key=key),
            content_hash_prefix=sha256_of(document.text)[:16],
            chunk_id=UUID(row["id"]),
        )

        outcome = await _fetch_one(
            evidence_env,
            encode_evidence_id(reference),
            scope_keys=frozenset({key}),
            max_chars=10,
        )

        assert outcome.status is FetchStatus.TRUNCATED
        assert outcome.text == document.text[:10]
        assert outcome.location is not None
        assert outcome.location.line_start is None
        assert outcome.location.line_end is None
