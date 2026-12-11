"""Render citations and expose their grouped source metadata."""

import html
import re
from collections.abc import Sequence
from typing import TypedDict
from urllib.parse import quote

from agrag.common.data_models.evidence import EvidenceKind, FetchOutcome, FetchStatus
from agrag.evidence.citation import parse_citations
from agrag.evidence.ids import MalformedEvidenceIdError, decode_evidence_id


_INLINE = re.compile(r"\[[^\[\]\n]+\]")


class CitationSource(TypedDict):
    """Display metadata for one grouped fetched source."""

    number: int
    evidence_id: str
    title: str | None
    heading_path: list[str]
    published_at: str | None
    location: str | None
    link: str | None
    version_status: str | None


def grouped_sources(
    answer: str,
    valid_ids: Sequence[str],
    fetched: Sequence[FetchOutcome],
    *,
    source_link_roots: dict[str, str] | None = None,
) -> list[CitationSource]:
    """Return grouped, numbered source metadata in first-use order."""
    resolved, _ = _resolve(valid_ids, fetched)
    grouped: dict[tuple[str, str], FetchOutcome] = {}
    for match in _INLINE.finditer(answer):
        if answer[match.end() :].startswith("("):
            continue
        parsed = parse_citations(match.group())
        if not parsed.ids or parsed.malformed_tokens:
            continue
        if any(item not in resolved for item in parsed.ids):
            continue
        for evidence_id in parsed.ids:
            source = resolved[evidence_id]
            reference = decode_evidence_id(evidence_id)
            grouped.setdefault(
                (str(reference.document_node_id), reference.content_hash_prefix), source
            )
    return [
        _structured_source(number, source, source_link_roots)
        for number, source in enumerate(grouped.values(), start=1)
    ]


def render_citations(
    answer: str,
    valid_ids: Sequence[str],
    fetched: Sequence[FetchOutcome],
    *,
    source_link_roots: dict[str, str] | None = None,
) -> tuple[str, list[FetchOutcome]]:
    """Replace validated inline IDs with numbered citations and a source list."""
    resolved, sources = _resolve(valid_ids, fetched)
    source_rows = grouped_sources(
        answer, valid_ids, fetched, source_link_roots=source_link_roots
    )
    numbered = {
        (
            str(decode_evidence_id(row["evidence_id"]).document_node_id),
            decode_evidence_id(row["evidence_id"]).content_hash_prefix,
        ): row
        for row in source_rows
    }
    references: list[str] = []

    def replace(match: re.Match[str]) -> str:
        if answer[match.end() :].startswith("("):
            return match.group()
        parsed = parse_citations(match.group())
        if (
            not parsed.ids
            or parsed.malformed_tokens
            or any(i not in resolved for i in parsed.ids)
        ):
            return match.group()
        markers: dict[int, str] = {}
        for evidence_id in parsed.ids:
            reference = decode_evidence_id(evidence_id)
            key = (str(reference.document_node_id), reference.content_hash_prefix)
            row = numbered.get(key)
            if row is None:
                continue
            number = row["number"]
            if number > len(references):
                references.append(f"[{number}] {_source_label(row)}")
            marker = f"[{number}]"
            if row["link"]:
                marker = f"[{marker}]({row['link']})"
            markers[number] = marker
        return " ".join(markers.values())

    rendered = _INLINE.sub(replace, answer)
    if references:
        rendered += "\n\n### Sources\n\n" + "\n\n".join(references)
    return rendered, list(sources.values())


def _resolve(
    valid_ids: Sequence[str], fetched: Sequence[FetchOutcome]
) -> tuple[dict[str, FetchOutcome], dict[str, FetchOutcome]]:
    complete = {
        item.evidence_id: item
        for item in fetched
        if item.status is FetchStatus.OK and not item.partial
    }
    resolved: dict[str, FetchOutcome] = {}
    sources: dict[str, FetchOutcome] = {}
    for evidence_id in valid_ids:
        source = _source_for(evidence_id, complete)
        if source is not None:
            resolved[evidence_id] = source
            sources.setdefault(source.evidence_id, source)
    return resolved, sources


def _structured_source(
    number: int, source: FetchOutcome, roots: dict[str, str] | None
) -> CitationSource:
    location = source.location
    line_start = getattr(location, "line_start", None)
    line_end = getattr(location, "line_end", None)
    page_numbers = location.page_numbers if location else []
    path = getattr(source, "source_path", None)
    link = (
        source.uri
        if source.citation_markdown and source.citation_markdown.startswith("[")
        else None
    )
    rendered_location = None
    if line_start is not None and line_end is not None:
        rendered_location = f"lines {line_start}-{line_end}"
    elif page_numbers:
        rendered_location = "page " + ", ".join(map(str, page_numbers))
    if path:
        if rendered_location and rendered_location.startswith("lines "):
            rendered_location = f"{path}:{line_start}-{line_end}"
        else:
            rendered_location = path
        if roots:
            for prefix, url_prefix in sorted(
                roots.items(), key=lambda item: -len(item[0])
            ):
                if path.startswith(prefix):
                    suffix = path[len(prefix) :].lstrip("/")
                    link = f"{url_prefix.rstrip('/')}/{quote(suffix, safe='/')}"
                    if line_start is not None and line_end is not None:
                        link += f"#L{line_start}-L{line_end}"
                    break
    published_at = getattr(source, "published_at", None)
    if source.version_status and str(source.version_status).endswith("earlier_ingest"):
        rendered_location = (
            f"{rendered_location}, earlier ingest"
            if rendered_location
            else "earlier ingest"
        )
    return {
        "number": number,
        "evidence_id": source.evidence_id,
        "title": source.title,
        "heading_path": list(source.heading_path),
        "published_at": published_at.isoformat()
        if hasattr(published_at, "isoformat")
        else (str(published_at) if published_at else None),
        "location": rendered_location,
        "link": link,
        "version_status": str(source.version_status) if source.version_status else None,
    }


def _source_label(row: CitationSource) -> str:
    parts = [
        part
        for part in [row["title"], " › ".join(row["heading_path"]), row["location"]]
        if part
    ]
    label_text = " › ".join(parts or [row["evidence_id"]])
    label_text += (
        f"{(' · ' if parts else '')}{row['published_at']}"
        if row["published_at"]
        else ""
    )
    label = _escape_markdown(label_text)
    if row["link"]:
        return f"[{label}]({row['link']})"
    return label


def _escape_markdown(value: str) -> str:
    value = html.escape(value, quote=True)
    for character in "\\`*_{}[]()#+-.!|>":
        value = value.replace(character, f"\\{character}")
    return value


def _source_for(
    evidence_id: str, complete: dict[str, FetchOutcome]
) -> FetchOutcome | None:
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
