"""Find entities, relations, claims and passages for one question, independently.

Every route reads its own records from the graph under the caller's scope. No
route takes input from another, so a failed or empty passage search leaves the
graph routes as they are. Lists are never merged, and a score has no meaning
outside its own list.

The graph routes compare the question with every eligible record. Nothing is cut
before ranking, and ``limit`` only bounds how many ranked hits come back. A list that
is cut gives a cursor that continues it.

A relation is returned only when a current passage in scope states it, and its
ends show the matched group of their entities.
"""

import asyncio
import json
import logging
import math
import re
import unicodedata
from collections import Counter, defaultdict
from collections.abc import (
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Mapping,
    Sequence,
)
from dataclasses import dataclass, field
from typing import Any, Generic, Literal, TypeVar
from uuid import UUID

from agrag.common.data_models.claim import ClaimRecord, ClaimSource
from agrag.common.data_models.discovery import (
    DiscoveredEntity,
    DiscoveredRelation,
    DiscoveryHit,
    DiscoveryResult,
    DiscoveryRoute,
    DiscoveryStatus,
    PassageRoute,
    RankedList,
    RelationEndpoint,
    RelationLookup,
    RelationSupport,
    RouteResult,
)
from agrag.common.data_models.evidence import EvidenceSearchStatus
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.relation import (
    QUOTES_PROPERTY,
    TEXTS_PROPERTY,
    quotes_by_chunk,
    relation_text_id,
    vectors_of_stored_texts,
)
from agrag.common.data_models.vector_record import VectorKind
from agrag.cypher.discovery import (
    RelationChoice,
    asserted_relations_query,
    relation_texts_query,
    scoped_entities_query,
)
from agrag.embedding.base import Embedder, EmbeddingUnavailableError
from agrag.embedding.cached import CachedEmbedder
from agrag.evidence._shared import (
    ResolvedScope,
    chunk_from_row,
    resolve_document_scope,
    run_with_timeout,
)
from agrag.evidence.claims import cosine, passage_source, read_visible_claims
from agrag.evidence.contract import DEFAULT_SEARCH_LIMIT
from agrag.evidence.cursors import (
    SearchCursorError,
    cursor_request,
    digest,
    take_page,
)
from agrag.evidence.entities import (
    VisibleGroup,
    supporting_passage,
    visible_groups,
)
from agrag.evidence.rerank import Reranker
from agrag.evidence.search import search_evidence
from agrag.graphdb.base import GraphStore
from agrag.retrieval.settings import RetrievalSettings
from agrag.schema.errors import StoredSchemaMissingError, UnknownSchemaNameError
from agrag.schema.stored import require_stored_schema
from agrag.vectordb.base import VectorStore


_T = TypeVar("_T")
EndReader = Callable[[Collection[str]], Awaitable[Mapping[str, RelationEndpoint]]]
_Method = Literal["exact", "lexical", "semantic"]
_MatchedAs = Literal["name", "group_name", "alias"]

_LOGGER = logging.getLogger(__name__)
_EVERY_PASSAGE = 2**31 - 1
# What the graph keeps about a relation for itself. The passages show the rest of it.
_RELATION_RECORD = frozenset(
    {
        "id",
        "created_at",
        "extraction_id",
        "source_chunk_ids",
        QUOTES_PROPERTY,
        TEXTS_PROPERTY,
    }
)
_BM25_K1 = 1.2
_BM25_B = 0.75
# Chinese and Japanese write no spaces, so each of their characters is one token.
_TOKEN = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]|[^\W_\u3040-\u30ff\u3400-\u9fff]+")
_MATCH_ORDER: list[_MatchedAs | None] = [None, "name", "group_name", "alias"]
# Every ranked list, in the order of the result.
_LISTS: dict[DiscoveryRoute, list[tuple[str, _Method]]] = {
    DiscoveryRoute.ENTITIES: [
        ("name or alias", "exact"),
        ("name and description", "lexical"),
        ("name and description", "semantic"),
    ],
    DiscoveryRoute.RELATIONS: [
        ("endpoints", "lexical"),
        ("endpoints", "semantic"),
        ("typed endpoints", "lexical"),
        ("typed endpoints", "semantic"),
        ("ontology meaning", "lexical"),
        ("ontology meaning", "semantic"),
        ("quote", "lexical"),
        ("quote", "semantic"),
    ],
    DiscoveryRoute.CLAIMS: [("claim text", "lexical"), ("claim text", "semantic")],
}

# The lists that compare the texts of a relation, in the order of the search.
_RELATION_VIEWS = ("endpoints", "typed endpoints", "ontology meaning", "quote")

# The external collection of the records whose texts a list compares by meaning.
_STORED_KIND: dict[DiscoveryRoute, VectorKind] = {
    DiscoveryRoute.ENTITIES: VectorKind.ENTITY,
    DiscoveryRoute.RELATIONS: VectorKind.RELATION,
    DiscoveryRoute.CLAIMS: VectorKind.CLAIM,
}

_PASSAGE_STATUS = {
    EvidenceSearchStatus.OK: DiscoveryStatus.OK,
    EvidenceSearchStatus.PARTIAL: DiscoveryStatus.PARTIAL,
    EvidenceSearchStatus.NO_MATCH: DiscoveryStatus.EMPTY,
    EvidenceSearchStatus.EMPTY_SCOPE: DiscoveryStatus.EMPTY_SCOPE,
    EvidenceSearchStatus.INDEX_NOT_READY: DiscoveryStatus.UNAVAILABLE,
    EvidenceSearchStatus.FAILED: DiscoveryStatus.FAILED,
}


@dataclass(frozen=True)
class _Text:
    """One text of a record, with its stored vector when the graph has one."""

    text: str
    vector: list[float] | None = None
    matched_as: _MatchedAs | None = None
    member_id: str | None = None


@dataclass(frozen=True)
class _Entry(Generic[_T]):
    """One record as a list compares it. Its best text gives its score.

    A repeated entry takes part in the comparison and is left out of the list.
    """

    key: str
    record: _T
    texts: list[_Text] = field(default_factory=list)
    repeated: bool = False


@dataclass(frozen=True)
class Member:
    """The searchable fields of one stored entity."""

    name: str
    description: str
    aliases: list[str]
    vector: list[float] | None

    @property
    def text(self) -> str:
        """Return the text that the stored vector of an entity was made from."""
        return f"{self.name}: {self.description}" if self.description else self.name


@dataclass(frozen=True)
class _Call:
    """The arguments that every graph route needs."""

    store: GraphStore
    embedder: CachedEmbedder
    query: str
    scope: frozenset[str]
    limit: int | None
    cursor: str | None
    timeout: float | None
    vector_store: VectorStore | None

    def continues(self, request: str) -> bool:
        """Return whether the call reads a list: the one of its cursor, or any."""
        return self.cursor is None or cursor_request(self.cursor) == request


async def discover(
    store: GraphStore,
    embedder: Embedder,
    query: str,
    *,
    scope: frozenset[str],
    routes: Collection[DiscoveryRoute] = tuple(DiscoveryRoute),
    limit: int | None = DEFAULT_SEARCH_LIMIT,
    passage_limit: int = DEFAULT_SEARCH_LIMIT,
    cursor: str | None = None,
    vector_store: VectorStore | None = None,
    reranker: Reranker | None = None,
    settings: RetrievalSettings | None = None,
    timeout: float | None = None,
) -> DiscoveryResult:
    """Run the requested routes for one question and return each result separately.

    Entities are ranked by exact name or alias, by words and by meaning. Relations
    are ranked by words and by meaning over four separate texts: the end names, the
    typed ends with their direction, the schema's meaning of the type, and the
    supporting quote. Claims are ranked by words and by meaning over their text.
    Passages come from ``search_evidence`` as it is.

    A stored vector is used only for the text the search needs. Entity, claim and
    relation vectors come from ``vector_store`` when one is given, and from the graph
    otherwise. The embedder makes every other text, so pass a caching embedder that
    holds the texts of the scope, about four for each relation and more for a
    symmetric one.

    Args:
        store: The graph store to read.
        embedder: Embeds the question, and the texts without a stored vector. A
            plain embedder is wrapped in a ``CachedEmbedder``.
        query: The question.
        scope: Keys of the documents whose passages may be used.
        routes: The routes to run.
        limit: The most hits in each graph list. None returns every match.
        passage_limit: The most passages. The passage result says whether more
            follow and gives the cursor for ``search_evidence``.
        cursor: The ``next_cursor`` of a graph list of an earlier result for the same
            question and scope. Only that list is read on, with any limit. A cursor
            of the passage result belongs to ``search_evidence``.
        vector_store: Optional external vector store. It holds the vectors of the
            entities, claims and relation texts, and the passage search reads its
            chunks.
        reranker: Optional reranker of the passage search.
        settings: Settings of the passage search.
        timeout: Timeout in seconds for each store read.

    Returns:
        One result for each requested route. A failure is reported in the route or
        the list it happened in.

    Raises:
        ValueError: The question is blank, or a limit is not positive.
        SearchCursorError: The cursor is malformed, belongs to no list of the call,
            or names a list whose records or order changed.
    """
    if not query.strip():
        raise ValueError("query must not be blank")
    if (limit is not None and limit <= 0) or passage_limit <= 0:
        raise ValueError(f"limits must be positive, got {limit} and {passage_limit}")
    cached = (
        embedder if isinstance(embedder, CachedEmbedder) else CachedEmbedder(embedder)
    )
    call = _Call(store, cached, query, scope, limit, cursor, timeout, vector_store)
    jobs: dict[DiscoveryRoute, Callable[[], Awaitable[Any]]] = {
        DiscoveryRoute.ENTITIES: lambda: _guarded(
            call, DiscoveryRoute.ENTITIES, _entities
        ),
        DiscoveryRoute.RELATIONS: lambda: _guarded(
            call, DiscoveryRoute.RELATIONS, _relations
        ),
        DiscoveryRoute.CLAIMS: lambda: _guarded(call, DiscoveryRoute.CLAIMS, _claims),
        DiscoveryRoute.PASSAGES: lambda: _passages(
            call,
            passage_limit,
            vector_store=vector_store,
            reranker=reranker,
            settings=settings,
        ),
    }
    wanted = [route for route in jobs if route in routes]
    if cursor is not None:
        wanted = [
            route
            for route in wanted
            if any(
                call.continues(_list_request(call, route, *item))
                for item in _LISTS.get(route, [])
            )
        ]
        if not wanted:
            raise SearchCursorError("different_search", listing=True)
    results = await asyncio.gather(*(jobs[route]() for route in wanted))
    return DiscoveryResult(
        query=query,
        scope=sorted(scope),
        **dict(zip((route.value for route in wanted), results, strict=True)),
    )


async def find_relations(  # noqa: PLR0911
    store: GraphStore,
    *,
    scope: frozenset[str],
    source_id: str | None = None,
    target_id: str | None = None,
    source_type: str | None = None,
    target_type: str | None = None,
    relation_types: Sequence[str] = (),
    relation_ids: Sequence[str] = (),
    limit: int | None = None,
    cursor: str | None = None,
    timeout: float | None = None,
) -> RelationLookup:
    """Return the stated relations that fit the given parts. Nothing is ranked.

    Any part may be left out, so either end may be unknown. An entity id stands for
    its whole matched group, and a type also covers its declared subtypes. A
    symmetric relation fits in both directions. When the graph stores it once each way
    with the same fields, it is returned once, and both ids find it.

    Args:
        store: The graph store to read.
        scope: Keys of the documents whose passages may be used.
        source_id: An entity id at the start of the relation.
        target_id: An entity id at the end of the relation.
        source_type: The entity type at the start.
        target_type: The entity type at the end.
        relation_types: The relation types to keep. Empty keeps every type.
        relation_ids: The relation ids to keep. Empty keeps every relation.
        limit: The most relations to return. None returns all of them.
        cursor: The ``next_cursor`` of an earlier result for the same parts and
            scope, with any limit.
        timeout: Timeout in seconds for each store read.

    Returns:
        The relations, ordered by id.

    Raises:
        ValueError: No part was given, or the limit is not positive.
        UnknownSchemaNameError: A type is not declared in the stored schema.
        SearchCursorError: The cursor is malformed, belongs to another lookup, or
            names relations that changed.
    """
    ends = (source_id, target_id, source_type, target_type)
    if not (any(ends) or relation_types or relation_ids):
        raise ValueError("give at least one end, type or relation id")
    if limit is not None and limit <= 0:
        raise ValueError(f"limit must be positive, got {limit}")
    request = digest(
        [
            "relations",
            ends,
            sorted(set(relation_types)),
            sorted(set(relation_ids)),
            sorted(scope),
        ]
    )
    if cursor is not None and cursor_request(cursor) != request:
        raise SearchCursorError("different_search", listing=True)
    if not scope:
        return RelationLookup(status=DiscoveryStatus.EMPTY_SCOPE)
    try:
        schema = await require_stored_schema(store, timeout=timeout)
        check_types(schema, [source_type, target_type], relation_types)
        resolved = await resolve_document_scope(store, scope, timeout=timeout)
        if not resolved.all_documents and not resolved.node_ids:
            return RelationLookup(status=DiscoveryStatus.EMPTY_SCOPE)
        group_ids: dict[str, str] = {}
        for entity_id in filter(None, (source_id, target_id)):
            group = await group_of(store, entity_id, resolved, schema, timeout)
            if group is None:
                return RelationLookup(
                    status=DiscoveryStatus.UNAVAILABLE,
                    detail=f"entity {entity_id} is missing or not in scope",
                )
            group_ids[entity_id] = group.entity_id
        relations = without_mirrors(
            await read_relations(store, resolved, schema, timeout)
        )
    except UnknownSchemaNameError:
        raise
    except StoredSchemaMissingError as error:
        return RelationLookup(status=DiscoveryStatus.UNAVAILABLE, detail=str(error))
    except Exception as error:
        _LOGGER.exception("Relation lookup failed")
        return RelationLookup(
            status=DiscoveryStatus.FAILED, detail=type(error).__name__
        )

    def fits(end: RelationEndpoint, entity_id: str | None, label: str | None) -> bool:
        return (entity_id is None or end.entity_id == group_ids[entity_id]) and (
            label is None or label in schema.node_labels(end.label)
        )

    def directed(start: RelationEndpoint, end: RelationEndpoint) -> bool:
        return fits(start, source_id, source_type) and fits(end, target_id, target_type)

    found = [
        item
        for item in relations
        if (not relation_types or item.relation_type in relation_types)
        and (
            not relation_ids
            or item.relation_id in relation_ids
            or item.mirror_id in relation_ids
        )
        and (
            directed(item.source, item.target)
            or (item.symmetric and directed(item.target, item.source))
        )
    ]
    page = take_page(found, request=request, limit=limit, cursor=cursor)
    return RelationLookup(
        status=DiscoveryStatus.OK if found else DiscoveryStatus.EMPTY,
        relations=page.records,
        total=page.total,
        next_cursor=page.next_cursor,
    )


def check_types(
    schema: GraphSchema, labels: Iterable[str | None], relation_types: Iterable[str]
) -> None:
    """Raise for the first entity or relation type that the schema lacks."""
    declared = [entity.label for entity in schema.entities]
    for label in labels:
        if label is not None and label not in declared:
            raise UnknownSchemaNameError("entity label", label, declared)
    known = [relation.label for relation in schema.relations]
    for relation_type in relation_types:
        if relation_type not in known:
            raise UnknownSchemaNameError("relation type", relation_type, known)


async def group_of(
    store: GraphStore,
    entity_id: str,
    resolved: ResolvedScope,
    schema: GraphSchema,
    timeout: float | None,
) -> VisibleGroup | None:
    """Return the visible group of one id. A malformed id has none."""
    try:
        UUID(entity_id)
    except ValueError:
        return None
    groups = await visible_groups(
        store,
        [entity_id],
        resolved,
        1,
        schema=schema,
        current_only=True,
        timeout=timeout,
    )
    return groups.get(entity_id)


def _list_request(call: _Call, route: DiscoveryRoute, view: str, method: str) -> str:
    """Return the digest of what decides one ranked list."""
    return digest(["discover", call.query, sorted(call.scope), route, view, method])


async def _guarded(
    call: _Call,
    route: DiscoveryRoute,
    read: Callable[
        [_Call, ResolvedScope], Awaitable[tuple[int, dict[str, list[_Entry[Any]]]]]
    ],
) -> RouteResult[Any]:
    """Run one graph route, and report its failure as its own."""
    unmatched: list[str] = []
    try:
        if not call.scope:
            return RouteResult(status=DiscoveryStatus.EMPTY_SCOPE)
        resolved = await resolve_document_scope(
            call.store, call.scope, timeout=call.timeout
        )
        unmatched = list(resolved.unmatched)
        if not resolved.all_documents and not resolved.node_ids:
            return RouteResult(
                status=DiscoveryStatus.EMPTY_SCOPE, unmatched_scope=unmatched
            )
        eligible, entries = await read(call, resolved)
        lists = [
            await _ranked(
                call,
                view,
                method,
                entries[view],
                request,
                kind=_STORED_KIND.get(route),
            )
            for view, method in _LISTS[route]
            if call.continues(request := _list_request(call, route, view, method))
        ]
    except SearchCursorError:
        raise
    except StoredSchemaMissingError as error:
        return RouteResult(
            status=DiscoveryStatus.UNAVAILABLE,
            unmatched_scope=unmatched,
            detail=str(error),
        )
    except Exception as error:
        _LOGGER.exception("Discovery route failed")
        return RouteResult(
            status=DiscoveryStatus.FAILED,
            unmatched_scope=unmatched,
            detail=type(error).__name__,
        )
    statuses = {item.status for item in lists}
    if statuses == {DiscoveryStatus.FAILED}:
        status = DiscoveryStatus.FAILED
    elif DiscoveryStatus.FAILED in statuses:
        status = DiscoveryStatus.PARTIAL
    elif DiscoveryStatus.OK in statuses:
        status = DiscoveryStatus.OK
    else:
        status = DiscoveryStatus.EMPTY
    return RouteResult(
        status=status, eligible=eligible, lists=lists, unmatched_scope=unmatched
    )


async def _passages(
    call: _Call,
    limit: int,
    *,
    vector_store: VectorStore | None,
    reranker: Reranker | None,
    settings: RetrievalSettings | None,
) -> PassageRoute:
    """Run the existing passage search as it is."""
    try:
        result = await search_evidence(
            call.store,
            call.embedder,
            call.query,
            limit=limit,
            scope=call.scope,
            vector_store=vector_store,
            reranker=reranker,
            settings=settings,
            timeout=call.timeout,
        )
    except Exception as error:
        _LOGGER.exception("Passage search raised")
        return PassageRoute(status=DiscoveryStatus.FAILED, detail=type(error).__name__)
    return PassageRoute(status=_PASSAGE_STATUS[result.status], result=result)


async def _entities(
    call: _Call, resolved: ResolvedScope
) -> tuple[int, dict[str, list[_Entry[DiscoveredEntity]]]]:
    """Return every entity group in scope, by its names and by its descriptions."""
    schema = await require_stored_schema(call.store, timeout=call.timeout)
    members = await read_members(call.store, resolved, call.timeout)
    # An entity whose type the schema does not declare has no group.
    groups = await visible_groups(
        call.store,
        list(members),
        resolved,
        _EVERY_PASSAGE,
        schema=schema,
        current_only=True,
        timeout=call.timeout,
    )
    shown = {group.entity_id: group for group in groups.values()}
    places = _namesake_order(shown, members)
    carriers: dict[str, set[str]] = defaultdict(set)
    for key, group in shown.items():
        for member_id in group.member_ids:
            member = members[member_id]
            for name in (member.name, *member.aliases):
                carriers[name_key(name)].add(key)

    named: list[_Entry[DiscoveredEntity]] = []
    described: list[_Entry[DiscoveredEntity]] = []
    for key, group in sorted(shown.items()):
        own = [(member_id, members[member_id]) for member_id in group.member_ids]
        names = [
            _Text(
                member.name,
                matched_as="name" if member.name == group.name else "group_name",
                member_id=member_id,
            )
            for member_id, member in own
        ]
        aliases = [
            _Text(alias, matched_as="alias", member_id=member_id)
            for member_id, member in own
            for alias in member.aliases
        ]
        sharing = {
            other for item in names + aliases for other in carriers[name_key(item.text)]
        }
        shared = sorted(sharing - {key}, key=places.__getitem__)
        record = _entity_record(group, members, shared)
        named.append(_Entry(key, record, names + aliases))
        described.append(
            _Entry(
                key,
                record,
                [
                    _Text(member.text, vector=member.vector, member_id=member_id)
                    for member_id, member in own
                ],
            )
        )
    return len(named), {"name or alias": named, "name and description": described}


def _namesake_order(
    shown: Mapping[str, VisibleGroup], members: Mapping[str, Member]
) -> dict[str, int]:
    """Return the place of each group among groups that share a name.

    The place follows what the group shows. Its id changes when the graph is built
    again, so it only separates groups that show exactly the same.
    """

    def shows(entity_id: str) -> tuple[object, ...]:
        group = shown[entity_id]
        return (
            sorted(members[i].name for i in group.member_ids),
            group.label,
            sorted(members[i].description for i in group.member_ids),
            sorted(
                (
                    item.document_key,
                    item.location.char_start or 0,
                    item.location.page_numbers,
                    item.heading_path,
                )
                for item in group.supports
            ),
            repr(sorted(stored_properties(group).items())),
            entity_id,
        )

    return {
        entity_id: place for place, entity_id in enumerate(sorted(shown, key=shows))
    }


def _entity_record(
    group: VisibleGroup, members: Mapping[str, Member], shared_name_ids: list[str]
) -> DiscoveredEntity:
    """Return the public record of one visible group."""
    aliases = [alias for i in group.member_ids for alias in members[i].aliases]
    return DiscoveredEntity(
        entity_id=group.entity_id,
        label=group.label,
        name=group.name,
        other_names=other_names(group, members),
        aliases=list(dict.fromkeys(aliases)),
        member_ids=group.member_ids,
        shared_name_ids=shared_name_ids,
        description=str(group.properties.get("description") or ""),
        properties=stored_properties(group),
        kind=group.kind,
        support=group.supports,
    )


async def entities_by_id(
    store: GraphStore,
    resolved: ResolvedScope,
    schema: GraphSchema,
    timeout: float | None,
    entity_ids: Collection[str],
) -> dict[str, DiscoveredEntity]:
    """Return the visible entity of each id, as discovery returns it."""

    async def groups_of(ids: Collection[str]) -> dict[str, VisibleGroup]:
        return await visible_groups(
            store,
            sorted(ids),
            resolved,
            _EVERY_PASSAGE,
            schema=schema,
            bodies=False,
            current_only=True,
            timeout=timeout,
        )

    # Every name in scope is read to find the shared ones.
    members = await read_members(store, resolved, timeout, vectors=False)
    keys = {
        i: {name_key(name) for name in (member.name, *member.aliases)}
        for i, member in members.items()
    }
    groups = await groups_of(entity_ids)
    own = {
        i: {key for member_id in group.member_ids for key in keys[member_id]}
        for i, group in groups.items()
    }
    named = set().union(*own.values())
    others = await groups_of({i for i, held in keys.items() if held & named})
    places = _namesake_order({g.entity_id: g for g in others.values()}, members)
    return {
        i: _entity_record(
            group,
            members,
            sorted(
                {
                    other.entity_id
                    for member_id, other in others.items()
                    if keys[member_id] & own[i]
                }
                - {group.entity_id},
                key=places.__getitem__,
            ),
        )
        for i, group in groups.items()
    }


async def _relations(
    call: _Call, resolved: ResolvedScope
) -> tuple[int, dict[str, list[_Entry[DiscoveredRelation]]]]:
    """Return every stated relation in scope, once for each view.

    A text that already has a vector in the graph or the external store carries that
    vector, so the lists by meaning do not embed it again.
    """
    schema = await require_stored_schema(call.store, timeout=call.timeout)
    relations = await read_relations(call.store, resolved, schema, call.timeout)
    stored = await _stored_relation_texts(
        call, {item.relation_id for item in relations}
    )
    texts_of = [(item, relation_view_texts(item)) for item in relations]
    # Relations can have a text in common. Each text has one vector in a search, so
    # that equal texts score equally.
    vectors: dict[str, list[float]] = {}
    for item, views in texts_of:
        known = stored.get(item.relation_id, {})
        for texts in views.values():
            for text in texts:
                if vector := known.get(relation_text_id(item.relation_id, text)):
                    vectors.setdefault(text, vector)
    kept = {item.relation_id for item in without_mirrors(relations)}
    entries: dict[str, list[_Entry[DiscoveredRelation]]] = {
        view: [] for view in _RELATION_VIEWS
    }
    for item, views in texts_of:
        for view, texts in views.items():
            entries[view].append(
                _Entry(
                    item.relation_id,
                    item,
                    [_Text(text, vector=vectors.get(text)) for text in texts],
                    # Both records of a pair stay in the word statistics, and one of
                    # them is listed.
                    repeated=item.relation_id not in kept,
                )
            )
    return len(kept), entries


async def _stored_relation_texts(
    call: _Call, relation_ids: Collection[str]
) -> dict[str, dict[UUID, list[float]]]:
    """Return the vectors that the graph stores for the relation texts, by relation id.

    With an external store the vectors are read from it by ``_stored_loader``, so
    nothing is read from the graph then.
    """
    if call.vector_store is not None or not relation_ids:
        return {}
    rows = await call.store.execute_read(
        relation_texts_query(), {"ids": sorted(relation_ids)}, timeout=call.timeout
    )
    return {
        str(row["relation_id"]): vectors_of_stored_texts(row["texts"] or [])
        for row in rows
    }


async def _claims(
    call: _Call, resolved: ResolvedScope
) -> tuple[int, dict[str, list[_Entry[ClaimRecord]]]]:
    """Return every visible claim in scope."""
    claims = await read_visible_claims(call.store, resolved, timeout=call.timeout)
    entries = [
        _Entry(claim.claim_id, claim, [_Text(claim.text, vector=vector)])
        for claim, vector in claims
    ]
    return len(claims), {"claim text": entries}


async def read_members(
    store: GraphStore,
    resolved: ResolvedScope,
    timeout: float | None,
    entity_ids: Collection[str] | None = None,
    *,
    vectors: bool = True,
) -> dict[str, Member]:
    """Return the entities in scope by id, or only those with the given ids."""
    # This reads the whole scope for each question, so its cost grows with the graph.
    parameters: dict[str, Any] = {
        "scope_ids": sorted(resolved.node_ids),
        "all_documents": resolved.all_documents,
    }
    if entity_ids is not None:
        parameters["entity_ids"] = sorted(entity_ids)
    rows = await store.execute_read(
        scoped_entities_query(by_id=entity_ids is not None, vectors=vectors),
        parameters,
        timeout=timeout,
    )
    return {
        str(row["entity_id"]): Member(
            name=str(row["name"]),
            description=str(row["description"] or ""),
            aliases=list(row["aliases"]),
            vector=list(row["embedding"]) if row["embedding"] is not None else None,
        )
        for row in rows
    }


async def read_relations(
    store: GraphStore,
    resolved: ResolvedScope,
    schema: GraphSchema,
    timeout: float | None,
    *,
    choice: RelationChoice | None = None,
    ids: Collection[str] = (),
    symmetric: bool | None = None,
    ends_of: EndReader | None = None,
) -> list[DiscoveredRelation]:
    """Return every relation that a current passage in scope states, by id.

    A symmetric relation that is stored once each way gives two relations, each with
    the ``mirror_id`` of the other. ``without_mirrors`` keeps one of them.

    ``choice`` and ``ids`` keep the relations that ``asserted_relations_query``
    describes. ``symmetric`` keeps only the types that are, or are not, symmetric. With
    ``ends_of``, the ends are read by it, and no passage text is loaded.
    """
    types = {
        relation.label: relation
        for relation in schema.relations
        if symmetric is None or relation.symmetric is symmetric
    }
    rows = await store.execute_read(
        asserted_relations_query(choice, bodies=ends_of is None),
        {
            "ids": sorted(ids),
            "relation_types": sorted(types),
            "scope_ids": sorted(resolved.node_ids),
            "all_documents": resolved.all_documents,
        },
        timeout=timeout,
    )
    if not rows:
        return []
    stored_ids = {str(row[end]) for row in rows for end in ("source_id", "target_id")}
    ends = await (
        ends_of(stored_ids)
        if ends_of
        else read_endpoints(store, resolved, schema, stored_ids, timeout)
    )
    found: dict[str, DiscoveredRelation] = {}
    for row in rows:
        source, target = (ends.get(str(row[end])) for end in ("source_id", "target_id"))
        if source is None or target is None:
            continue
        relation_type = types[row["relation_type"]]
        relation = found.setdefault(
            str(row["relation_id"]),
            DiscoveredRelation(
                relation_id=str(row["relation_id"]),
                relation_type=relation_type.label,
                meaning=relation_type.description,
                symmetric=relation_type.symmetric,
                source=source,
                target=target,
                properties={
                    key: value
                    for key, value in row["stored"].items()
                    if key not in _RELATION_RECORD and value is not None
                },
                support=[],
            ),
        )
        relation.support.append(_support(row))
    for first, second in _mirrors(found, rows):
        found[first].mirror_id, found[second].mirror_id = second, first
    return list(found.values())


def _mirrors(
    found: Mapping[str, DiscoveredRelation], rows: Sequence[Mapping[str, Any]]
) -> list[tuple[str, str]]:
    """Return the pairs of ids that store one symmetric relation once each way.

    Every stored field except the id and the time of writing must be equal. When more
    than two records are alike, it is not known which of them belong together, so they
    stay apart.
    """
    alike: dict[tuple[str, frozenset[str], str], set[str]] = defaultdict(set)
    for row in rows:
        relation_id = str(row["relation_id"])
        if relation_id in found and found[relation_id].symmetric:
            content = {
                key: value
                for key, value in row["stored"].items()
                if key not in ("id", "created_at")
            }
            ends = frozenset({str(row["source_id"]), str(row["target_id"])})
            key = json.dumps(content, sort_keys=True, default=str)
            alike[row["relation_type"], ends, key].add(relation_id)
    pairs = []
    for (_, ends, _), ids in alike.items():
        if len(ids) == len(ends) == 2:
            first, second = sorted(ids)
            if found[first].source.stored_id != found[second].source.stored_id:
                pairs.append((first, second))
    return pairs


def without_mirrors(
    relations: Iterable[DiscoveredRelation],
) -> list[DiscoveredRelation]:
    """Return the relations with one record for each that is stored once each way."""
    return [
        item
        for item in relations
        if item.mirror_id is None or item.relation_id < item.mirror_id
    ]


async def relations_by_id(
    store: GraphStore,
    resolved: ResolvedScope,
    schema: GraphSchema,
    timeout: float | None,
    relation_ids: Collection[str],
    *,
    ends_of: EndReader | None = None,
) -> dict[str, DiscoveredRelation]:
    """Return the visible relation of each id. Both ids of a mirrored one give it."""

    async def read(
        choice: RelationChoice, ids: Collection[str], symmetric: bool | None = None
    ) -> dict[str, DiscoveredRelation]:
        relations = await read_relations(
            store,
            resolved,
            schema,
            timeout,
            choice=choice,
            ids=ids,
            symmetric=symmetric,
            ends_of=ends_of,
        )
        return {item.relation_id: item for item in relations}

    found = await read("id", relation_ids)
    ends = {
        end.stored_id
        for item in found.values()
        if item.symmetric
        for end in (item.source, item.target)
    }
    if ends:
        found |= await read("between", ends, symmetric=True)
    main = {
        relation_id: item.relation_id
        for item in without_mirrors(found.values())
        for relation_id in (item.relation_id, item.mirror_id)
    }
    return {i: found[main[i]] for i in relation_ids if i in main}


async def read_endpoints(
    store: GraphStore,
    resolved: ResolvedScope,
    schema: GraphSchema,
    stored_ids: Collection[str],
    timeout: float | None,
) -> dict[str, RelationEndpoint]:
    """Return the named ends that are in scope, by stored entity id."""
    groups = await visible_groups(
        store,
        list(stored_ids),
        resolved,
        1,
        schema=schema,
        current_only=True,
        timeout=timeout,
    )
    # ``VisibleGroup.other_names`` is capped, so the names come from the members.
    member_ids = {member for group in groups.values() for member in group.member_ids}
    members = await read_members(store, resolved, timeout, member_ids)
    return endpoints_of(groups, members)


def endpoints_of(
    groups: Mapping[str, VisibleGroup], members: Mapping[str, Member]
) -> dict[str, RelationEndpoint]:
    """Return the named end for each stored entity id."""
    return {
        stored_id: RelationEndpoint(
            stored_id=stored_id,
            entity_id=group.entity_id,
            name=group.name,
            other_names=other_names(group, members),
            label=group.label,
        )
        for stored_id, group in groups.items()
    }


def _support(row: dict[str, Any]) -> RelationSupport:
    """Return the passage of one relation row, with the place of its quote."""
    chunk = chunk_from_row(row["chunk"])
    quote = quotes_by_chunk(row["quotes"]).get(str(chunk.id))
    passage = supporting_passage(chunk, row["document_key"], quote)
    source = ClaimSource(evidence_id=passage.evidence_id, exact=False)
    if "quote_start" in row:
        start = row["quote_start"]
    else:
        once = quote and chunk.text.count(quote) == 1
        start = chunk.text.index(quote) if once else None
    if quote and start is not None:
        source = passage_source(start, start + len(quote), chunk)
    return RelationSupport(
        **dict(passage), version_id=row["version_id"], quote_source=source
    )


def other_names(group: VisibleGroup, members: Mapping[str, Member]) -> list[str]:
    """Return every member name of a group except the shown one."""
    names = dict.fromkeys(members[member_id].name for member_id in group.member_ids)
    names.pop(group.name, None)
    return list(names)


def stored_properties(group: VisibleGroup) -> dict[str, object]:
    """Return the schema properties of a group besides its description."""
    return {
        key: value for key, value in group.properties.items() if key != "description"
    }


def relation_view_texts(item: DiscoveredRelation) -> dict[str, list[str]]:
    """Return the texts of a relation, by the list that compares them.

    The search and the refresh of the stored relation texts both build the texts
    here, so a stored text is always the text that the search needs.
    """
    return {
        "endpoints": _oriented(item, _endpoints_text),
        "typed endpoints": _oriented(item, _typed_text),
        "ontology meaning": _oriented(item, _meaning_text),
        "quote": [s.quote for s in item.support if s.quote],
    }


def _oriented(
    item: DiscoveredRelation,
    write: Callable[[DiscoveredRelation, RelationEndpoint, RelationEndpoint], str],
) -> list[str]:
    """Return the text of a relation, in both directions when it is symmetric."""
    texts = [write(item, item.source, item.target)]
    if item.symmetric:
        texts.append(write(item, item.target, item.source))
    return texts


def _named(end: RelationEndpoint) -> str:
    """Return every name of an end."""
    return " / ".join([end.name, *end.other_names])


def _verb(item: DiscoveredRelation) -> str:
    """Return the relation type as words."""
    return item.relation_type.replace("_", " ").lower()


def _endpoints_text(
    item: DiscoveredRelation,  # noqa: ARG001
    source: RelationEndpoint,
    target: RelationEndpoint,
) -> str:
    """Return the names of both ends and nothing else."""
    return f"{_named(source)}, {_named(target)}"


def _typed_text(
    item: DiscoveredRelation, source: RelationEndpoint, target: RelationEndpoint
) -> str:
    """Return the typed ends in the stored direction, joined by the relation type."""
    return (
        f"{_named(source)} ({source.label}) {_verb(item)} "
        f"{_named(target)} ({target.label})"
    )


def _meaning_text(
    item: DiscoveredRelation, source: RelationEndpoint, target: RelationEndpoint
) -> str:
    """Return the typed ends with the schema's description of the relation type."""
    return (
        f"Source: {_named(source)} ({source.label}). "
        f"Target: {_named(target)} ({target.label}). "
        f"{_verb(item).capitalize()}: {item.meaning}"
    )


async def _ranked(
    call: _Call,
    view: str,
    method: _Method,
    entries: Sequence[_Entry[_T]],
    request: str,
    *,
    kind: VectorKind | None,
) -> RankedList[_T]:
    """Compare the question with every entry that has text, and page the matches."""
    searched = [entry for entry in entries if entry.texts]
    listed = sum(not entry.repeated for entry in searched)
    try:
        if method == "exact":
            scores = _exact_scores(call.query, searched)
        elif method == "lexical":
            scores = _bm25_scores(call.query, searched)
        else:
            scores = await _cosine_scores(call, kind, searched)
    except EmbeddingUnavailableError as error:
        return RankedList(
            view=view,
            method=method,
            status=DiscoveryStatus.FAILED,
            searched=listed,
            detail=type(error).__name__,
            unavailable=str(error),
        )
    except Exception as error:
        _LOGGER.exception("Discovery list %s, %s failed", view, method)
        return RankedList(
            view=view,
            method=method,
            status=DiscoveryStatus.FAILED,
            searched=listed,
            detail=type(error).__name__,
        )
    best = []
    for entry, values in zip(searched, scores, strict=True):
        score, text = min(
            zip(values, entry.texts, strict=True), key=lambda pair: _order(*pair)
        )
        if not entry.repeated and (method == "semantic" or score > 0):
            best.append((score, text, entry))
    best.sort(key=lambda item: (*_order(item[0], item[1]), item[2].key))
    page = take_page(
        [
            DiscoveryHit(
                rank=rank,
                score=score,
                matched_text=text.text,
                matched_as=text.matched_as,
                matched_id=text.member_id,
                record=entry.record,
            )
            for rank, (score, text, entry) in enumerate(best, start=1)
        ],
        request=request,
        limit=call.limit,
        cursor=call.cursor,
        content=lambda hit: hit.record.model_dump_json(),
    )
    return RankedList(
        view=view,
        method=method,
        status=DiscoveryStatus.OK if best else DiscoveryStatus.EMPTY,
        searched=listed,
        matched=page.total,
        hits=page.records,
        next_cursor=page.next_cursor,
    )


def _order(score: float, text: _Text) -> tuple[float, int]:
    """Return the sort key of a scored text: best score, then kind of match."""
    return -score, _MATCH_ORDER.index(text.matched_as)


def _tokens(text: str) -> list[str]:
    """Return the words of a text in one spelling of case and character form."""
    return _TOKEN.findall(unicodedata.normalize("NFKC", text).casefold())


def name_key(text: str) -> str:
    """Return the words of a text, each between two spaces."""
    return f" {' '.join(_tokens(text))} "


def _exact_scores(query: str, entries: Sequence[_Entry[Any]]) -> list[list[float]]:
    """Score a name by its length when the question holds all its words in a row."""
    question = name_key(query)

    def score(name: str) -> float:
        key = name_key(name)
        return float(len(key.strip())) if key.strip() and key in question else 0.0

    return [[score(item.text) for item in entry.texts] for entry in entries]


def _bm25_scores(query: str, entries: Sequence[_Entry[Any]]) -> list[list[float]]:
    """Score every text with BM25 over the texts of the same list."""
    counts = [
        [Counter(_tokens(item.text)) for item in entry.texts] for entry in entries
    ]
    flat = [count for group in counts for count in group]
    if not flat:
        return []
    average = sum(count.total() for count in flat) / len(flat) or 1.0
    holding = Counter(word for count in flat for word in count)
    words = list(dict.fromkeys(_tokens(query)))

    def score(count: Counter[str]) -> float:
        length = 1 - _BM25_B + _BM25_B * count.total() / average
        return sum(
            math.log(1 + (len(flat) - holding[word] + 0.5) / (holding[word] + 0.5))
            * count[word]
            * (_BM25_K1 + 1)
            / (count[word] + _BM25_K1 * length)
            for word in words
            if word in count
        )

    return [[score(count) for count in group] for group in counts]


async def _cosine_scores(
    call: _Call, kind: VectorKind | None, entries: Sequence[_Entry[Any]]
) -> list[list[float]]:
    """Score every text by its cosine to the question, using stored vectors first."""
    if not entries:
        return []
    missing = list(
        dict.fromkeys(
            item.text for entry in entries for item in entry.texts if not item.vector
        )
    )
    load = None
    if kind is not None and call.vector_store is not None:
        owners: dict[str, UUID] = {}
        for entry in entries:
            for item in entry.texts:
                record_id = _stored_record_id(kind, entry, item)
                if not item.vector and record_id is not None:
                    owners.setdefault(item.text, record_id)
        load = _stored_loader(call.vector_store, kind, owners, call.timeout)
    # The routes share the pending vector of the question, so no store read may be
    # part of the call that makes it.
    [question] = await call.embedder.embed([call.query])
    made = await call.embedder.embed(missing, load=load)
    vectors = dict(zip(missing, made, strict=True))
    return [
        [cosine(question, item.vector or vectors[item.text]) for item in entry.texts]
        for entry in entries
    ]


def _stored_record_id(kind: VectorKind, entry: _Entry[Any], item: _Text) -> UUID | None:
    """Return the id of the external record that holds the text of an entry."""
    if kind is VectorKind.ENTITY:
        return None if item.member_id is None else UUID(item.member_id)
    if kind is VectorKind.RELATION:
        return relation_text_id(entry.key, item.text)
    return UUID(entry.key)


def _stored_loader(
    vector_store: VectorStore,
    kind: VectorKind,
    owners: Mapping[str, UUID],
    timeout: float | None,
) -> Callable[[list[str]], Awaitable[dict[str, list[float]]]]:
    """Return a loader that reads the stored vector of each text it owns.

    A record gives its vector only when its text is the text that the search needs,
    so an entity with a changed description is embedded again. A store that cannot
    be read raises, which fails the list.
    """

    async def load(texts: list[str]) -> dict[str, list[float]]:
        wanted = {text: owners[text] for text in texts if text in owners}
        if not wanted:
            return {}
        records = await run_with_timeout(
            lambda: vector_store.fetch(kind, sorted(set(wanted.values()))),
            timeout,
        )
        return {
            text: records[record_id].vector
            for text, record_id in wanted.items()
            if record_id in records and records[record_id].text == text
        }

    return load
