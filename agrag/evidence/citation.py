"""Check that cited evidence ids trace to evidence the caller fetched.

The check confirms traceability only. A ``valid`` verdict means the citation names
text that was fetched in scope. It does not show that the text supports a claim.
"""

import logging
import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from uuid import UUID

from agrag.common.data_models.evidence import (
    CitationCheck,
    CitationResult,
    CitationVerdict,
    EvidenceKind,
    EvidenceReference,
)
from agrag.evidence._shared import ResolvedScope, resolve_document_scope
from agrag.evidence.ids import MalformedEvidenceIdError, decode_evidence_id
from agrag.graphdb.base import GraphStore


_LOGGER = logging.getLogger(__name__)
_BRACKET = re.compile(r"\[([^\[\]\n]*)(\]|(?=\[|\n|$))")
_CITATION_LIKE = re.compile(
    r"ev\w*:"
    r"|(?-i:\b[ERCSPD]\d+[a-z]{4}\b)"
    r"|(?:^|[,;])\s*(?-i:[ERCSPD]\d+[a-z]*)\s*(?=[,;]|$)"
    r"|^\d+$",
    re.I,
)
_CITATION_WORD_LIKE = re.compile(r"ev\w*:\S*|[ERCSPD]\d+[a-z]*|\d+", re.I)
_CITATION_TOKEN = re.compile(r"[^,;\s]+")


@dataclass(frozen=True)
class ParsedCitations:
    """Evidence ids and malformed citation-like tokens found in text."""

    ids: tuple[str, ...]
    malformed_tokens: tuple[str, ...]


def mask_code_spans(text: str) -> str:
    """Mask balanced backtick spans while keeping text offsets and line breaks."""
    runs = list(re.finditer(r"`+", text))
    next_run: dict[int, re.Match[str]] = {}
    closing: dict[int, re.Match[str]] = {}
    for match in reversed(runs):
        length = len(match.group())
        if length in next_run:
            closing[match.start()] = next_run[length]
        next_run[length] = match
    parts: list[str] = []
    cursor = 0
    for match in runs:
        if match.start() < cursor:
            continue
        end = closing.get(match.start())
        if end is None:
            continue
        parts.append(text[cursor : match.start()])
        parts.append(re.sub(r"[^\r\n]", " ", text[match.start() : end.end()]))
        cursor = end.end()
    parts.append(text[cursor:])
    return "".join(parts)


def parse_citations(text: str) -> ParsedCitations:
    """Extract canonical evidence ids and malformed citation-like tokens.

    IDs may appear alone or grouped in brackets with comma or semicolon
    separators. Code spans and existing Markdown links are ignored.
    """
    ids: list[str] = []
    malformed: list[str] = []
    for match in _BRACKET.finditer(mask_code_spans(text)):
        body, close = match.groups()
        if not _CITATION_LIKE.search(body.strip()):
            continue
        if text.startswith("(", match.end()):
            continue
        invalid = close != "]"
        for token in re.split(r"[,;\s]+", body):
            try:
                decode_evidence_id(token)
            except MalformedEvidenceIdError:
                if _CITATION_WORD_LIKE.fullmatch(token.strip(".:!?")):
                    invalid = True
            else:
                ids.append(token)
        if invalid:
            malformed.append(text[match.start() : match.end()].rstrip())
    return ParsedCitations(
        ids=tuple(dict.fromkeys(ids)), malformed_tokens=tuple(malformed)
    )


def resolve_citation_handles(
    text: str, evidence_id_of: Callable[[str], str | None]
) -> str:
    """Replace each handle inside citation brackets with the evidence id it names.

    A token that ``evidence_id_of`` does not resolve stays as written, so the
    citation check reports it. Code spans and Markdown links stay unchanged.

    Args:
        text: The answer text.
        evidence_id_of: Returns the evidence id of a handle, or None.

    Returns:
        The text with the resolved handles replaced.
    """
    parts: list[str] = []
    cursor = 0
    for match in _BRACKET.finditer(mask_code_spans(text)):
        body, close = match.groups()
        if (
            close != "]"
            or not _CITATION_LIKE.search(body.strip())
            or text.startswith("(", match.end())
        ):
            continue
        start, end = match.span(1)
        parts.append(text[cursor:start])
        parts.append(
            _CITATION_TOKEN.sub(
                lambda token: evidence_id_of(token.group()) or token.group(),
                text[start:end],
            )
        )
        cursor = end
    parts.append(text[cursor:])
    return "".join(parts)


async def check_citations(
    store: GraphStore,
    evidence_ids: Sequence[str],
    fetched_ids: Iterable[str],
    *,
    scope: frozenset[str],
    timeout: float | None = None,
) -> CitationResult:
    """Return one verdict for each cited evidence id, in the order given.

    A citation is ``valid`` when its document is in scope and it was fetched. A
    span citation is also valid when its range lies inside a fetched span of the
    same document and content hash. A wider range is ``not_fetched``. A chunk
    citation must equal a fetched id. A citation of a document outside the scope
    is ``unavailable``, even when the caller fetched it earlier. A string that
    does not decode is ``malformed``. When the document scope cannot be read,
    every cited id is ``failed``.

    Pass only the ids whose fetch returned ``ok``. An id from a ``partial``
    outcome names more text than the caller received.

    Args:
        store: The graph store holding the documents in scope.
        evidence_ids: Evidence ids the answer cites.
        fetched_ids: Evidence ids the caller fetched. A malformed entry is
            ignored.
        scope: Keys of the documents the caller may read.
        timeout: Server-side transaction timeout in seconds. None uses the
            server's default.

    Returns:
        One check for each cited id, in the same order.
    """
    resolved: ResolvedScope | None = None
    if scope:
        try:
            resolved = await resolve_document_scope(store, scope, timeout=timeout)
        except Exception:
            _LOGGER.exception("Citation document scope read failed")
            return CitationResult(
                checks=[
                    CitationCheck(evidence_id=cited_id, verdict=CitationVerdict.FAILED)
                    for cited_id in evidence_ids
                ],
                truncated=False,
            )
    fetched_exact: set[str] = set()
    fetched_spans: dict[tuple[UUID, str], list[tuple[int, int]]] = defaultdict(list)
    for evidence_id in fetched_ids:
        try:
            reference = decode_evidence_id(evidence_id)
        except MalformedEvidenceIdError:
            continue
        fetched_exact.add(evidence_id)
        if reference.kind is EvidenceKind.SPAN:
            fetched_spans[
                (reference.document_node_id, reference.content_hash_prefix)
            ].append(_span_bounds(reference))

    checks = [
        CitationCheck(
            evidence_id=cited_id,
            verdict=_verdict(cited_id, resolved, fetched_exact, fetched_spans),
        )
        for cited_id in evidence_ids
    ]
    return CitationResult(checks=checks, truncated=False)


def _span_bounds(reference: EvidenceReference) -> tuple[int, int]:
    """Return the offsets of a span reference."""
    if reference.char_start is None or reference.char_end is None:
        raise ValueError("a span reference needs char_start and char_end")
    return reference.char_start, reference.char_end


def _verdict(
    cited_id: str,
    resolved: ResolvedScope | None,
    fetched_exact: set[str],
    fetched_spans: dict[tuple[UUID, str], list[tuple[int, int]]],
) -> CitationVerdict:
    """Return the verdict for one cited id."""
    try:
        reference = decode_evidence_id(cited_id)
    except MalformedEvidenceIdError:
        return CitationVerdict.MALFORMED
    if resolved is None or not resolved.allows(str(reference.document_node_id)):
        return CitationVerdict.UNAVAILABLE
    if cited_id in fetched_exact:
        return CitationVerdict.VALID
    if reference.kind is EvidenceKind.SPAN:
        start, end = _span_bounds(reference)
        key = (reference.document_node_id, reference.content_hash_prefix)
        if any(
            fetched_start <= start and end <= fetched_end
            for fetched_start, fetched_end in fetched_spans.get(key, [])
        ):
            return CitationVerdict.VALID
    return CitationVerdict.NOT_FETCHED
