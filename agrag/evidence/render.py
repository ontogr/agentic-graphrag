"""Render validated evidence citations without changing their fetched provenance."""

import re
from collections.abc import Sequence
from pathlib import PurePath
from urllib.parse import quote, urlsplit

from agrag.common.data_models.evidence import (
    CitationSource,
    EvidenceKind,
    FetchOutcome,
    FetchStatus,
    VersionStatus,
    _source_reference,
    _source_uri,
)
from agrag.evidence.citation import mask_code_spans, parse_citations
from agrag.evidence.ids import MalformedEvidenceIdError, decode_evidence_id


_INLINE = re.compile(r"\[[^\[\]\n]+\]")


def render_citations(
    answer: str,
    valid_ids: Sequence[str],
    fetched: Sequence[FetchOutcome],
    *,
    source_link_roots: dict[str, str] | None = None,
) -> tuple[str, list[FetchOutcome]]:
    """Replace validated inline IDs with numbered citations and a source list.

    Call after ``check_citations`` with only its valid IDs and complete fetches
    from the same scope. This function formats references, not claim support.
    Mixed invalid groups and existing Markdown links are left unchanged. Local
    sources display as text references. Numbers follow first appearance and
    group passages from the same document version. A narrower valid span keeps
    its fetched parent's metadata in the returned evidence.

    Args:
        answer: Answer containing square-bracket evidence IDs, alone or grouped.
        valid_ids: IDs accepted by the final citation validation pass.
        fetched: Actual fetch outcomes from that run or session.
        source_link_roots: Local directories mapped to HTTP(S) URL prefixes.

    Returns:
        Markdown answer and deduplicated fetched sources in citation order.
    """
    rendered, numbered, sources = render_citation_parts(
        answer, valid_ids, fetched, source_link_roots=source_link_roots
    )
    return append_sources(rendered, numbered), sources


def render_citation_parts(
    answer: str,
    valid_ids: Sequence[str],
    fetched: Sequence[FetchOutcome],
    *,
    source_link_roots: dict[str, str] | None = None,
    max_sources: int | None = None,
) -> tuple[str, list[CitationSource], list[FetchOutcome]]:
    """Number citations and collect sources before applying a response budget.

    A citation is replaced only when every id in its group resolves to a complete
    fetch. Each citation links to its own passage lines when the source has a
    link root. Code spans and existing Markdown links stay unchanged.

    Args:
        answer: Answer containing square-bracket evidence IDs, alone or grouped.
        valid_ids: IDs accepted by the final citation validation pass.
        fetched: Fetch outcomes from the same session or run.
        source_link_roots: Local directories mapped to HTTP(S) URL prefixes.
        max_sources: The most source numbers to keep. Markers for later sources
            are removed. None keeps every source.

    Returns:
        The answer with numbered markers, the numbered sources in citation order,
        and the deduplicated fetched sources.
    """
    complete = {
        item.evidence_id: item
        for item in fetched
        if item.status is FetchStatus.OK and not item.partial
    }
    resolved: dict[str, FetchOutcome] = {}
    sources: dict[str, FetchOutcome] = {}
    for evidence_id in valid_ids:
        source = _source_for(evidence_id, complete)
        if source is None:
            continue
        if source.citation_markdown is not None:
            resolved[evidence_id] = source
            sources.setdefault(source.evidence_id, source)
    numbered: dict[tuple[str, str], CitationSource] = {}

    def replace(match: re.Match[str]) -> str:
        original = answer[match.start() : match.end()]
        if answer.startswith("(", match.end()):
            return original
        parsed = parse_citations(original)
        if (
            not parsed.ids
            or parsed.malformed_tokens
            or any(evidence_id not in resolved for evidence_id in parsed.ids)
        ):
            return original
        markers: dict[int, str] = {}
        for evidence_id in parsed.ids:
            source = resolved[evidence_id]
            reference = decode_evidence_id(evidence_id)
            key = (str(reference.document_node_id), reference.content_hash_prefix)
            if key not in numbered:
                numbered[key] = _citation_source(
                    len(numbered) + 1, source, source_link_roots or {}
                )
            entry = numbered[key]
            if max_sources is not None and entry.number > max_sources:
                continue
            marker = f"[{entry.number}]"
            link = entry.link
            if source_link_roots and source.evidence_id != entry.evidence_id:
                link = _citation_source(entry.number, source, source_link_roots).link
            if (destination := _source_uri(link)) is not None:
                destination = quote(destination, safe=":/?#@!$&*+,;=%~.-_")
                marker = f"[{marker}]({destination})"
            markers.setdefault(entry.number, marker)
        return " ".join(markers.values())

    rendered_parts: list[str] = []
    cursor = 0
    for match in _INLINE.finditer(mask_code_spans(answer)):
        rendered_parts.extend((answer[cursor : match.start()], replace(match)))
        cursor = match.end()
    rendered_parts.append(answer[cursor:])
    rendered = "".join(rendered_parts)
    return rendered, list(numbered.values())[:max_sources], list(sources.values())


def append_sources(answer: str, sources: Sequence[CitationSource]) -> str:
    """Append a Sources list with one entry for each numbered source.

    A source with an HTTP(S) address links to it. A local source shows its path
    and line or page range once, as plain text.

    Args:
        answer: The rendered answer to extend.
        sources: Numbered sources, listed in the order given.

    Returns:
        The answer, followed by a Sources heading when there is at least one source.
    """
    entries = []
    for source in sources:
        label = " › ".join([source.title, *source.heading_path])
        location = source.location
        local_reference = source.link and _source_uri(source.link) is None
        if location is not None and not local_reference:
            if location.line_start is not None and location.line_end is not None:
                label += f", lines {location.line_start}-{location.line_end}"
            elif location.page_numbers:
                pages = ", ".join(map(str, location.page_numbers))
                label += f", page {pages}"
        if source.published_at is not None:
            label += f", {source.published_at.isoformat()}"
        if source.version_status is VersionStatus.EARLIER_INGEST:
            label += ", earlier ingest"
        if local_reference:
            label += f", {source.link}"
        entries.append(f"[{source.number}] {_source_reference(label, source.link)}")
    if entries:
        return answer + "\n\n### Sources\n\n" + "\n\n".join(entries)
    return answer


def _citation_source(
    number: int, source: FetchOutcome, roots: dict[str, str]
) -> CitationSource:
    """Build a source entry with its best available reference."""
    location = source.location
    link = source.uri
    if path := source.source_path:
        link = path
        if location is not None:
            if location.line_start is not None and location.line_end is not None:
                link += f":{location.line_start}-{location.line_end}"
            elif location.page_numbers:
                pages = ", ".join(map(str, location.page_numbers))
                link += f", page {pages}"
        for root in sorted(roots, key=len, reverse=True):
            prefix = _source_uri(roots[root])
            if prefix is None:
                continue
            try:
                relative = PurePath(path).relative_to(root)
            except ValueError:
                continue
            if ".." in relative.parts:
                continue
            base = urlsplit(prefix)
            mapped_path = (
                f"{base.path.rstrip('/')}/{quote(relative.as_posix(), safe='/')}"
            )
            fragment = base.fragment
            if (
                location is not None
                and location.line_start is not None
                and location.line_end is not None
            ):
                fragment = f"L{location.line_start}-L{location.line_end}"
            link = base._replace(path=mapped_path, fragment=fragment).geturl()
            break
    return CitationSource(
        number=number,
        evidence_id=source.evidence_id,
        title=source.title or source.document_key or "Source",
        heading_path=source.heading_path,
        published_at=source.published_at,
        location=location,
        link=link,
        version_status=source.version_status,
    )


def _source_for(
    evidence_id: str, complete: dict[str, FetchOutcome]
) -> FetchOutcome | None:
    """Resolve an exact fetch or one containing span, never a union of fetches."""
    try:
        cited = decode_evidence_id(evidence_id)
    except MalformedEvidenceIdError:
        return None
    if evidence_id in complete:
        return complete[evidence_id]
    if cited.kind is not EvidenceKind.SPAN:
        return None
    for source in complete.values():
        try:
            parent = decode_evidence_id(source.evidence_id)
        except MalformedEvidenceIdError:
            continue
        if (
            parent.kind is EvidenceKind.SPAN
            and parent.document_node_id == cited.document_node_id
            and parent.content_hash_prefix == cited.content_hash_prefix
            and parent.char_start is not None
            and cited.char_start is not None
            and parent.char_end is not None
            and cited.char_end is not None
            and parent.char_start
            <= cited.char_start
            < cited.char_end
            <= parent.char_end
        ):
            return source
    return None
