"""Models for evidence references, search results, fetch outcomes and citations.

Evidence is passage text from a Document, named by an evidence id. The models
here are the values that the evidence operations exchange with callers.
"""

import html
import re
import unicodedata
from datetime import date
from enum import StrEnum
from typing import Literal
from urllib.parse import quote, urlsplit
from uuid import UUID

from pydantic import BaseModel, Field, computed_field, field_validator, model_validator

from agrag.common.data_models.document_run import DocumentRunStatus
from agrag.common.data_models.mcp_job import McpJobState
from agrag.common.data_models.owner_readiness import OwnerReadinessState


CONTENT_HASH_PREFIX_LENGTH = 16


def _source_uri(uri: str | None) -> str | None:
    """Keep absolute HTTP(S) source URLs with valid, credential-free authorities."""
    if not uri or any(unicodedata.category(c).startswith("C") for c in uri):
        return None
    try:
        parsed = urlsplit(uri)
        if (
            parsed.scheme.lower() not in {"http", "https"}
            or not parsed.hostname
            or any(c.isspace() for c in parsed.netloc)
            or "\\" in parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
        ):
            return None
        _ = parsed.port
    except ValueError:
        return None
    return uri


def _source_reference(label: str, uri: str | None) -> str:
    """Escape a source label and link only absolute HTTP(S) source URIs."""
    label = " ".join(
        "".join(
            " " if unicodedata.category(c).startswith("C") else c for c in label
        ).split()
    )
    label = html.escape(re.sub(r"([\\`*_{\[\]}()!|#])", r"\\\1", label))
    uri = _source_uri(uri)
    if uri is None:
        return label
    destination = quote(uri, safe=":/?#@!$&*+,;=%~.-_")
    return f"[{label}]({destination})"


class EvidenceKind(StrEnum):
    """The two forms of evidence reference.

    Attributes:
        SPAN: A character range of the document text of one version. The range
            is resolved from the chunks of that version.
        CHUNK: One chunk node, for chunks that carry no text offsets.
    """

    SPAN = "span"
    CHUNK = "chunk"


class EvidenceReference(BaseModel):
    """A stable pointer to passage text of one version of a document.

    The reference holds only the first 16 hex characters of the content hash,
    because that is what the evidence id carries. Fetch results give the full
    hash.

    Attributes:
        kind: Whether the reference names a span or a chunk.
        document_node_id: The id of the Document graph node.
        content_hash_prefix: The first 16 lowercase hex characters of the
            sha256 content hash of the version.
        char_start: The start offset of a span, in the document text.
        char_end: The exclusive end offset of a span, in the document text.
        chunk_id: The id of the chunk node of a chunk reference.
    """

    kind: EvidenceKind
    document_node_id: UUID
    content_hash_prefix: str = Field(pattern=r"^[0-9a-f]{16}$")
    char_start: int | None = None
    char_end: int | None = None
    chunk_id: UUID | None = None

    @model_validator(mode="after")
    def _check_fields_match_kind(self) -> "EvidenceReference":
        if self.kind is EvidenceKind.SPAN:
            if self.char_start is None or self.char_end is None:
                raise ValueError("a span reference needs char_start and char_end")
            if not 0 <= self.char_start < self.char_end:
                raise ValueError("a span needs 0 <= char_start < char_end")
            if self.chunk_id is not None:
                raise ValueError("a span reference does not carry a chunk_id")
        else:
            if self.chunk_id is None:
                raise ValueError("a chunk reference needs a chunk_id")
            if self.char_start is not None or self.char_end is not None:
                raise ValueError("a chunk reference does not carry offsets")
        return self


class EvidenceLocation(BaseModel):
    """Where a passage sits in its source.

    Attributes:
        char_start: The start offset of the passage text, or None for a passage
            with page provenance.
        char_end: The exclusive end offset, or None for a passage with page
            provenance.
        line_start: First source line, 1-based, when known.
        line_end: Last source line, inclusive, when known.
        page_numbers: The pages of a passage with page provenance. Empty for a
            text passage.
    """

    char_start: int | None = None
    char_end: int | None = None
    line_start: int | None = None
    line_end: int | None = None
    page_numbers: list[int] = Field(default_factory=list)


class EvidenceSearchMode(StrEnum):
    """Which search legs search runs.

    Attributes:
        LEXICAL: Full-text search over chunk text and the full heading path.
        SEMANTIC: Vector search over chunk embeddings.
        HYBRID: Both legs, fused with reciprocal rank fusion.
    """

    LEXICAL = "lexical"
    SEMANTIC = "semantic"
    HYBRID = "hybrid"


class EvidenceSearchLeg(StrEnum):
    """One search leg that can find a passage.

    Attributes:
        LEXICAL: Full-text search over stored text.
        SEMANTIC: Vector search over stored embeddings.
        RERANK: The cross-encoder stage that reorders fused hits; it appears
            in failures, never in a hit's legs.
        RUN_STATUS: The read of the runs that save the documents of the hits. It
            appears in failures, never in a hit's legs.
    """

    LEXICAL = "lexical"
    SEMANTIC = "semantic"
    RERANK = "rerank"
    RUN_STATUS = "run_status"


class EvidenceSearchStatus(StrEnum):
    """The overall outcome of a search call.

    Attributes:
        OK: Every leg ran and returned hits.
        PARTIAL: At least one leg failed, and the other leg returned hits. Read
            ``EvidenceSearchResult.failures`` before treating the list as complete.
        NO_MATCH: Every leg ran and no visible passage matched.
        EMPTY_SCOPE: The scope named no documents, so nothing was searched.
        INDEX_NOT_READY: A search index the mode needs is missing or not ONLINE.
        FAILED: Every leg that ran failed.
    """

    OK = "ok"
    PARTIAL = "partial"
    NO_MATCH = "no_match"
    EMPTY_SCOPE = "empty_scope"
    INDEX_NOT_READY = "index_not_ready"
    FAILED = "failed"


class EvidenceCoverage(StrEnum):
    """How far a search read the candidates of its indexes.

    It does not say whether more passages follow the returned hits. See
    ``EvidenceSearchResult.has_more`` for that.

    Attributes:
        EXHAUSTED: Every leg ran, and each index returned fewer candidates than
            the search asked for. The semantic leg covers only passages with a
            stored embedding, and an approximate vector index can still miss one.
        CEILING: Every leg ran, and at least one index returned as many
            candidates as the search may ask for. More passages may match.
            Nothing shows whether they do.
        INTERRUPTED: A leg failed or could not run, so its passages are unknown.
            ``EvidenceSearchResult.failures`` names it.
        UNKNOWN: The search stopped before it read an index, or the query had no
            terms for a lexical search. The result says nothing about the
            passages.
    """

    EXHAUSTED = "exhausted"
    CEILING = "ceiling"
    INTERRUPTED = "interrupted"
    UNKNOWN = "unknown"


class IndexState(StrEnum):
    """Whether the search indexes a mode needs are ready.

    Attributes:
        READY: Every needed index exists and is ONLINE.
        NOT_READY: At least one needed index is missing or not ONLINE.
    """

    READY = "ready"
    NOT_READY = "not_ready"


class SourceState(StrEnum):
    """The lifecycle state of one document source."""

    CURRENT = "current"
    PENDING = "pending"
    FAILED = "failed"
    DELETED = "deleted"
    UNKNOWN = "unknown"


class SourceIndexStatus(BaseModel):
    """The state and population progress of one search index.

    Attributes:
        name: Database index name.
        state: Database state such as ``ONLINE``, ``POPULATING``, or ``FAILED``.
        population_percent: Population progress, or None when unavailable.
    """

    name: str
    state: str
    population_percent: float | None = None


class SourceStatus(BaseModel):
    """The committed version, active job and index state for one source.

    Attributes:
        document_key: Stable source key requested by the caller.
        state: Lifecycle state derived from committed rows and the latest job.
        content_hash: Hash of the committed current version, if any.
        activation_sequence: Sequence number of the latest committed activation.
        version_id: Version id on the current open ``HAS_PART`` edges.
        job_id: Id of the latest incomplete cutover job.
        job_state: Lifecycle state of that job.
        lease_expires_at: Lease expiry timestamp rendered as text.
        job_age_seconds: Age of the latest incomplete job.
        job_error: Stored job error or expired-lease reason.
        indexes: Full-text and vector index states used by search.
        run: The run that saves the document, or None when it has none. A
            complete run keeps its chunk counts.
    """

    document_key: str
    state: SourceState
    content_hash: str | None = None
    activation_sequence: int | None = None
    version_id: str | None = None
    job_id: str | None = None
    job_state: McpJobState | None = None
    lease_expires_at: str | None = None
    job_age_seconds: float | None = None
    job_error: str | None = None
    indexes: list[SourceIndexStatus] = Field(default_factory=list)
    run: DocumentRunStatus | None = None


class EvidenceSearchHit(BaseModel):
    """One visible passage found by search.

    Attributes:
        evidence_id: The evidence id of the passage. Pass it to fetch and
            check_citations.
        document_key: The key of the document the passage belongs to.
        title: The title of that document.
        published_at: The publication date of that document, when available.
        content_hash: The full sha256 content hash of the current version.
        version_id: The id of that version. It also changes when the same content
            is stored with another section structure or schema.
        location: The offsets or pages of the passage. The passage is a whole
            chunk, so the range can be wider than the text that matched.
        heading_path: The headings above the passage, from the outermost to the
            innermost. Empty when the passage has none.
        text: The whole passage text.
        score: An ordering value. Higher scores rank first within one result. A
            score is not a confidence, and it is not a probability that the
            passage supports a claim. Its scale depends on the legs that found
            the passage.
        legs: The legs that found the passage.
        run: The run that saves the document, or None when it has none or when
            ``EvidenceSearchResult.failures`` names ``run_status``. The status
            gives the chunks done, left and failed, so a reader can tell whether
            the document is still being saved.
    """

    evidence_id: str
    document_key: str
    title: str
    published_at: date | None = None
    content_hash: str
    version_id: str | None = None
    location: EvidenceLocation
    heading_path: list[str] = Field(default_factory=list)
    text: str
    score: float
    legs: list[EvidenceSearchLeg]
    run: DocumentRunStatus | None = None


class LegFailure(BaseModel):
    """A search leg that failed during search.

    Attributes:
        leg: The leg that failed.
        message: The error message from the store.
    """

    leg: EvidenceSearchLeg
    message: str


class EvidenceSearchResult(BaseModel):
    """The result of one search call.

    Attributes:
        status: The overall outcome. A failed leg never shows as NO_MATCH.
        hits: The visible passages, best first. Empty unless status is OK or
            PARTIAL.
        has_more: True when the search found visible passages that rank after
            these hits. False does not show that no other passage matches. Read
            ``coverage`` for that.
        next_cursor: Continues directly after the last hit when passed to the
            same search. Set exactly when ``has_more`` is True.
        coverage: How far the candidates of the indexes were read.
        truncated: True when the search reached its candidate ceiling before it
            found ``limit`` visible passages, or when a serving layer capped the
            limit or dropped hits to meet a size limit.
        index_state: Whether the needed indexes were ready. None when no index
            was checked, which happens for an empty scope.
        failures: Failed legs, a failed rerank stage and a failed run status
            read. A failed rerank or run status read does not change the status.
        reranked: True when a reranker reordered the hits. Each hit's score is
            then the cross-encoder score, whose scale differs from the fused
            score.
        unmatched_scope: Scope keys and prefixes that matched no stored
            document. It explains an empty result that is caused by a wrong key.
    """

    status: EvidenceSearchStatus
    hits: list[EvidenceSearchHit] = Field(default_factory=list)
    has_more: bool = False
    next_cursor: str | None = None
    coverage: EvidenceCoverage = EvidenceCoverage.UNKNOWN
    truncated: bool = False
    index_state: IndexState | None = None
    failures: list[LegFailure] = Field(default_factory=list)
    reranked: bool = False
    unmatched_scope: list[str] = Field(default_factory=list)


class EvidenceSearchReply(EvidenceSearchResult):
    """A search result as a tool reply, with the owner's embedding readiness.

    Attributes:
        embedding: The embedding readiness of the owner that ran the search.
    """

    embedding: OwnerReadinessState


class FetchStatus(StrEnum):
    """The outcome of fetching one evidence id.

    Attributes:
        OK: The text is returned in full.
        PARTIAL: Part of the requested range is covered by no chunk. Only the covered
            part is returned. An id from this outcome names more text than the
            caller received, so it must not be cited as fetched.
        UNAVAILABLE: The id names no evidence this caller may read. Missing ids
            and ids outside the scope give this same outcome.
        MALFORMED: The id does not decode.
        INDEX_NOT_READY: A search index the operation needs is not ready.
            Fetch uses no index, so it does not return this status.
        FAILED: The store failed while reading the evidence.
    """

    OK = "ok"
    PARTIAL = "partial"
    UNAVAILABLE = "unavailable"
    MALFORMED = "malformed"
    INDEX_NOT_READY = "index_not_ready"
    FAILED = "failed"


class VersionStatus(StrEnum):
    """Whether the fetched text is from the latest ingest of its document.

    Attributes:
        LATEST_INGEST: The passage belongs to the document's latest ingest.
        EARLIER_INGEST: The same document has been re-ingested since this text
            was written. The earlier text can still be fetched by id.
    """

    LATEST_INGEST = "latest_ingest"
    EARLIER_INGEST = "earlier_ingest"


class FetchOutcome(BaseModel):
    """The result of fetching one evidence id.

    Attributes:
        evidence_id: The id that was requested, as given.
        status: The outcome of the fetch.
        text: The returned text, or None when no text is returned.
        reference: The decoded reference, or None for a malformed id.
        document_key: The key of the document, when the document is readable.
        title: Stored document title, when readable.
        published_at: Publication date of the current document record, when
            available. None for an earlier ingest.
        document_metadata: Scalar metadata of the current document record. Empty
            for an earlier ingest.
        uri: Valid HTTP(S) source URL, when available.
        source_path: Local file path, when available.
        location: Passage location, including page provenance when available.
        heading_path: The headings above the passage, from the outermost to the
            innermost. For a span, the headings of the chunk where the range
            starts. Empty when there are none.
        content_hash: The full content hash of the version the text came from.
        version_id: The id of the version the text came from.
        version_status: Whether the text comes from the latest ingest, when text is
            returned.
        observed_activation_sequence: The document activation sequence observed in
            the same read as the text, including for a superseded version.
        covered_range: The offsets of the returned text, when it is a text
            range. A partial range gives the covered part only.
        partial: True when the requested range was not fully covered by chunks.
        detail: A short message for a malformed or failed id. It is None for an
            unavailable id, because the reason stays on the server side.
        citation_markdown: Escaped source reference for a complete fetch, or None.
            Absolute HTTP(S) source URIs become links; other sources display as text.
    """

    evidence_id: str
    status: FetchStatus
    text: str | None = None
    reference: EvidenceReference | None = None
    document_key: str | None = None
    title: str | None = None
    published_at: date | None = None
    document_metadata: dict[str, str] = Field(default_factory=dict)
    uri: str | None = None
    source_path: str | None = None
    location: EvidenceLocation | None = None
    heading_path: list[str] = Field(default_factory=list)
    content_hash: str | None = None
    version_id: str | None = None
    version_status: VersionStatus | None = None
    observed_activation_sequence: int | None = None
    covered_range: tuple[int, int] | None = None
    partial: bool = False
    detail: str | None = None

    @computed_field
    @property
    def citation_markdown(self) -> str | None:
        """Return a readable source reference only for complete fetched evidence."""
        if self.status is not FetchStatus.OK or self.partial:
            return None
        label = self.title or self.document_key or "Source"
        if self.version_status is VersionStatus.EARLIER_INGEST:
            label += ", earlier ingest"
        return _source_reference(label, self.uri)

    @field_validator("uri")
    @classmethod
    def _public_source_uri(cls, uri: str | None) -> str | None:
        """Limit caller-facing source addresses to valid HTTP(S) URLs."""
        return _source_uri(uri)


class CitationVerdict(StrEnum):
    """Whether a citation traces to evidence the caller fetched.

    Attributes:
        VALID: The id decodes, is in scope, and was fetched, or lies inside a
            fetched span of the same version.
        NOT_FETCHED: The id is in scope but was not fetched, or it reaches past
            every fetched span.
        UNAVAILABLE: The id names a document outside the scope.
        MALFORMED: The id does not decode.
        FAILED: The document scope could not be read, so the id could not be
            checked.
    """

    VALID = "valid"
    NOT_FETCHED = "not_fetched"
    UNAVAILABLE = "unavailable"
    MALFORMED = "malformed"
    FAILED = "failed"


class CitationCheck(BaseModel):
    """The verdict for one cited evidence id.

    Attributes:
        evidence_id: The cited evidence id, as given.
        verdict: The verdict for that id.
    """

    evidence_id: str
    verdict: CitationVerdict


class FetchResult(BaseModel):
    """The outcomes of one fetch call.

    Attributes:
        outcomes: One outcome for each fetched id, in the order given. A serving
            layer may drop trailing outcomes to stay within a size limit.
        truncated: True when the serving layer dropped outcomes to stay within
            a size limit.
    """

    outcomes: list[FetchOutcome] = Field(default_factory=list)
    truncated: bool = False


class CitationResult(BaseModel):
    """The verdicts of one citation check call.

    Attributes:
        checks: One verdict for each cited id, in the order given.
        truncated: True when trailing checks were dropped to stay within a
            serving layer's response-size limit.
    """

    checks: list[CitationCheck] = Field(default_factory=list)
    truncated: bool = False


class CitationSource(BaseModel):
    """One numbered source shared by passages of the same document version.

    Attributes:
        number: The marker number in the answer.
        evidence_id: The fetched evidence that supplies the source details.
        title: The document title, when known.
        heading_path: The headings above the first cited passage.
        published_at: Publication date, when known.
        location: Source lines or pages, when known.
        link: A source URL or a plain local file reference.
        version_status: Whether the source belongs to the latest ingest.
    """

    number: int
    evidence_id: str
    title: str
    heading_path: list[str]
    published_at: date | None = None
    location: EvidenceLocation | None = None
    link: str | None = None
    version_status: VersionStatus | None = None


class CitationProblem(BaseModel):
    """A rejected citation and the action a caller can take to fix it.

    Attributes:
        evidence_id: The rejected id or malformed bracket token.
        verdict: Why the citation was rejected.
        next_step: How to repair or retry the citation.
    """

    evidence_id: str
    verdict: CitationVerdict
    next_step: str


class CitationSummary(BaseModel):
    """The answer status, uncited sentences and numbered source details.

    Attributes:
        question: The caller's question, copied verbatim.
        answer_status: Whether all, some or none of the draft has citations.
        uncited_sentences: Draft sentences without a valid citation.
        sources: Source details in the order first cited in the answer.
    """

    question: str
    answer_status: Literal["answered", "partial", "not_found"]
    uncited_sentences: list[str]
    sources: list[CitationSource] = Field(default_factory=list)


class CheckedAnswer(BaseModel):
    """The rendered answer, citation checks and machine-readable summary.

    Attributes:
        answer_markdown: Answer with numbered citations and a source list.
            None when any citation has a problem.
        summary: Question, answer status, uncited sentences and source details.
        checks: Verdicts for the distinct evidence ids in the draft.
        problems: Rejected ids and malformed bracket tokens with repair steps.
        truncated: The number of sources dropped to meet the response limit.
    """

    answer_markdown: str | None = None
    summary: CitationSummary
    checks: list[CitationCheck]
    problems: list[CitationProblem]
    truncated: int = 0
