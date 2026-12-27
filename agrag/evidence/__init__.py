"""Evidence search, exact fetch, navigation, entity search and citation checks.

The functions take a graph store and enforce the caller's document scope inside
their queries. Evidence ids name passage text of one version of a document.
"""

from agrag.evidence.citation import check_citations
from agrag.evidence.cursors import SearchCursorError
from agrag.evidence.delivered import keep_delivered_text, shown_document_keys
from agrag.evidence.discovery import discover, find_relations
from agrag.evidence.entities import entity_search, explore_relationships
from agrag.evidence.expand import expand, expand_many
from agrag.evidence.fetch import fetch_evidence
from agrag.evidence.grouped import search_records
from agrag.evidence.inspection import (
    inspect_claim,
    inspect_entity,
    inspect_relationship,
)
from agrag.evidence.links import list_connections
from agrag.evidence.navigate import navigate_document_tree
from agrag.evidence.paths import find_paths
from agrag.evidence.reader import (
    ConnectionKind,
    EvidenceReader,
    GraphReadError,
    PageReply,
    ReadError,
    SearchReply,
    SearchTarget,
    SourceWindow,
)
from agrag.evidence.record_text import record_rows
from agrag.evidence.records import open_records
from agrag.evidence.render import render_citations
from agrag.evidence.rerank import CrossEncoderReranker, Reranker
from agrag.evidence.search import search_evidence
from agrag.evidence.source_status import source_status
from agrag.evidence.themes import search_themes
from agrag.evidence.view import (
    EvidenceView,
    ViewChangedError,
    check_view,
    open_view,
)


__all__ = [
    "ConnectionKind",
    "CrossEncoderReranker",
    "EvidenceReader",
    "EvidenceView",
    "GraphReadError",
    "PageReply",
    "ReadError",
    "Reranker",
    "SearchCursorError",
    "SearchReply",
    "SearchTarget",
    "SourceWindow",
    "ViewChangedError",
    "check_citations",
    "check_view",
    "discover",
    "entity_search",
    "expand",
    "expand_many",
    "explore_relationships",
    "fetch_evidence",
    "find_paths",
    "keep_delivered_text",
    "find_relations",
    "inspect_claim",
    "inspect_entity",
    "inspect_relationship",
    "list_connections",
    "navigate_document_tree",
    "open_records",
    "open_view",
    "record_rows",
    "render_citations",
    "search_evidence",
    "search_records",
    "search_themes",
    "shown_document_keys",
    "source_status",
]
