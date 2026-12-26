"""Keep one caller's view of the graph, and the short ids of what it has shown.

A view is bound to a graph, a document scope and the state of the documents in that
scope. It gives each record that it shows a handle such as ``E1``, and a handle names
the same record for as long as the view is open. Every read checks the scope and the
state again. Only what the caller may see decides the state, so a change elsewhere
in the graph does not show.
"""

import json
import re
from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.record_view import HandleKind, RecordAddress
from agrag.cypher.documents import visible_documents_query
from agrag.cypher.entity_groups import visible_group_members_query
from agrag.evidence._shared import ResolvedScope, resolve_document_scope
from agrag.evidence.cursors import SearchCursorError, digest
from agrag.graphdb.base import GraphStore
from agrag.schema.stored import require_stored_schema, stored_schema_fingerprint


_HANDLE = re.compile(r"([ERCSPD])([1-9][0-9]{0,8})([a-z]{0,8})")
_CURSOR = re.compile(r"([0-9a-f]{12}):[0-9a-f]{16}")


class ViewChangedError(ValueError):
    """The view cannot be used for this call. Open a new one.

    The message is the same for another view, another scope and changed documents, so
    it does not tell what changed.
    """

    def __init__(self) -> None:
        """Set the message."""
        super().__init__(
            "These ids belong to another view, or what is open to you changed. "
            "Search again to get current ids."
        )


@dataclass(frozen=True)
class ViewDocument:
    """The current version of one document in the view.

    Attributes:
        node_id: The id of the document node.
        key: The key of the document.
        title: The stored title, or the key when there is none.
        uri: The stored address of the source.
        published_at: The stored publication date.
        metadata: The stored metadata of the source.
        content_hash: The content hash of the current version.
    """

    node_id: str
    key: str
    title: str
    uri: str | None
    published_at: str | None
    metadata: dict[str, str]
    content_hash: str


@dataclass(frozen=True)
class Continuation:
    """What a cursor of a view continues.

    Attributes:
        operation: The operation that gave the cursor.
        arguments: The arguments that the operation runs again with.
        item: The number of items that were delivered whole.
        offset: The number of characters of the next item that were delivered.
        content: The digest of what the rest depends on, to see that it did not
            change.
    """

    operation: str
    arguments: tuple[Any, ...]
    item: int
    offset: int
    content: str


@dataclass(frozen=True)
class EvidenceView:
    """One caller's view. ``open_view`` makes it, and only the host may hold it.

    Attributes:
        view_id: The id that ties a handle to this view.
        store: The graph store to read.
        scope: Keys of the documents that the caller may read.
        timeout: Timeout in seconds for each store read.
        revision: The digest of what the caller could see when the view was opened.
        schema: The stored schema.
        resolved: The documents that the scope matched, and the entries that matched
            none.
        documents: The documents in scope, by key.
        tag: The letters at the end of every handle of this caller.
    """

    view_id: str
    store: GraphStore
    scope: frozenset[str]
    timeout: float | None
    revision: str
    schema: GraphSchema
    resolved: ResolvedScope
    documents: Mapping[str, ViewDocument]
    tag: str = ""
    _given: dict[HandleKind, int] = field(default_factory=lambda: defaultdict(int))
    _addresses: dict[str, RecordAddress] = field(default_factory=dict)
    _handles: dict[tuple[HandleKind, str], str] = field(default_factory=dict)
    _continuations: dict[str, Continuation] = field(default_factory=dict)
    _earlier: Mapping[HandleKind, int] = field(default_factory=dict)
    _shown_as: dict[str, str] = field(default_factory=dict)

    def require(self, view_id: str, scope: frozenset[str]) -> None:
        """Raise ``ViewChangedError`` for another view id or another scope."""
        if view_id != self.view_id or scope != self.scope:
            raise ViewChangedError

    def handle(
        self, kind: HandleKind, record_id: str, passage_id: str | None = None
    ) -> str:
        """Return the handle of a visible record, and give it one the first time.

        Args:
            kind: The kind of the record.
            record_id: Its stored id, as in ``RecordAddress``.
            passage_id: For a span, the passage that holds it.

        Returns:
            The handle. Handles are numbered by kind in the order they are given.
        """
        if kind is HandleKind.ENTITY:
            record_id = self._shown_as.get(record_id, record_id)
        key = (kind, record_id)
        if key not in self._handles:
            self._given[kind] += 1
            handle = f"{kind.value}{self._given[kind]}{self.tag}"
            self._handles[key] = handle
            self._addresses[handle] = RecordAddress(kind, record_id, passage_id)
        return self._handles[key]

    def show_as(self, shown: Mapping[str, str]) -> None:
        """Give some entity ids the handle of the id that shows their group.

        A read in a part of the scope can show a matched group by another member
        than this view does. Both are the same entity here.
        """
        self._shown_as.update(shown)

    def address(self, handle: str) -> RecordAddress | None:
        """Return the stored record behind a handle, or None when it has none here."""
        return self._addresses.get(handle)

    def is_earlier(self, handle: str) -> bool:
        """Return whether a handle was given out by another view of a caller.

        That is a view that this one follows, or one with another tag.
        """
        parsed = _HANDLE.fullmatch(handle)
        return parsed is not None and (
            parsed[3] != self.tag
            or int(parsed[2]) <= self._earlier.get(HandleKind(parsed[1]), 0)
        )

    def keep(self, continuation: Continuation) -> str:
        """Return the cursor of a continuation. It is valid while the view is open.

        No cursor is dropped before that, so memory grows with the number of different
        places that replies stopped at. Each one holds its request and never an
        answer, and the same place gives the same cursor. All of it goes with the
        view.
        """
        place = digest([self.view_id, repr(continuation)])
        cursor = f"{self.view_id}:{place}"
        self._continuations[cursor] = continuation
        return cursor

    def resume(self, operation: str, cursor: str) -> Continuation:
        """Return what a cursor continues.

        Raises:
            SearchCursorError: The cursor is not of this view or of this operation.
        """
        found = self._continuations.get(cursor)
        if found is None:
            known = _CURSOR.fullmatch(cursor)
            raise SearchCursorError("stale" if known else "malformed", listing=True)
        if found.operation != operation:
            raise SearchCursorError("different_search", listing=True)
        return found


def is_handle(value: str) -> bool:
    """Return whether a text has the form of a handle."""
    return _HANDLE.fullmatch(value) is not None


async def open_view(
    store: GraphStore,
    *,
    scope: frozenset[str],
    after: EvidenceView | None = None,
    tag: str = "",
    timeout: float | None = None,
) -> EvidenceView:
    """Open a view of the graph for one caller.

    Args:
        store: The graph store to read.
        scope: Keys of the documents that the caller may read.
        after: The view that this one replaces for the same caller. Its handles are
            never given to other records, and are reported as stale. Its tag is
            kept.
        tag: Up to eight lowercase letters at the end of every handle. Callers
            whose views do not follow each other, such as the sessions of a server
            that restarts, use different tags so that an old handle is refused
            and never names another record.
        timeout: Timeout in seconds for each store read of the view.

    Returns:
        The view. It has given out no handle yet.

    Raises:
        ValueError: The tag has other characters than lowercase letters.
        StoredSchemaMissingError: The graph has no stored schema.
    """
    if not is_handle(f"E1{tag}"):
        raise ValueError("a tag has at most eight lowercase letters")
    state = await _read_state(store, scope, timeout)
    # The numbers are shared, so a call that still uses the earlier view gives no
    # handle that this one gives as well.
    given = after._given if after is not None else defaultdict(int)
    return EvidenceView(
        view_id=uuid4().hex[:12],
        store=store,
        scope=scope,
        timeout=timeout,
        revision=state.revision,
        schema=state.schema,
        resolved=state.resolved,
        documents=state.documents,
        tag=after.tag if after is not None else tag,
        _given=given,
        _earlier=dict(given),
    )


async def check_view(
    view: EvidenceView, *, view_id: str, scope: frozenset[str]
) -> None:
    """Check that a view is the one a caller means and still shows the present state.

    Call it after the reads of an operation and before their result is used. A change
    during the reads is then found as well.

    Args:
        view: The view.
        view_id: The view id that came with the handles or the cursor.
        scope: Keys of the documents that the caller may read now.

    Raises:
        ViewChangedError: The view id, the scope, or a document, match or schema that
            the caller can see is not the one of the view.
    """
    view.require(view_id, scope)
    state = await _read_state(view.store, view.scope, view.timeout)
    if state.revision != view.revision:
        raise ViewChangedError


@dataclass(frozen=True)
class _State:
    """What a scope shows now, with its digest."""

    revision: str
    schema: GraphSchema
    resolved: ResolvedScope
    documents: dict[str, ViewDocument]


async def _read_state(
    store: GraphStore, scope: frozenset[str], timeout: float | None
) -> _State:
    """Read what a scope shows now."""
    # This reads one row for each document in scope and each matched entity.
    schema = await require_stored_schema(store, timeout=timeout)
    resolved = (
        await resolve_document_scope(store, scope, timeout=timeout)
        if scope
        else ResolvedScope(False, frozenset(), ())
    )
    parameters = {
        "scope_ids": sorted(resolved.node_ids),
        "all_documents": resolved.all_documents,
    }
    rows = await store.execute_read(
        visible_documents_query(), parameters, timeout=timeout
    )
    groups: dict[str, list[str]] = defaultdict(list)
    for row in await store.execute_read(
        visible_group_members_query(), parameters, timeout=timeout
    ):
        groups[str(row["group_id"])].append(str(row["entity_id"]))
    revision = digest(
        [
            stored_schema_fingerprint(schema),
            [[row[key] for key in sorted(row)] for row in rows],
            # A group with one visible member looks like an entity without a match.
            sorted(members for members in groups.values() if len(members) > 1),
        ]
    )
    documents = {
        row["document_key"]: ViewDocument(
            node_id=str(row["id"]),
            key=row["document_key"],
            title=row["title"] or row["document_key"],
            uri=row["uri"],
            published_at=row["published_at"],
            metadata=json.loads(row["metadata"] or "{}"),
            content_hash=row["content_hash"],
        )
        for row in rows
    }
    return _State(revision, schema, resolved, documents)
