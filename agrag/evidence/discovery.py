"""Look up entities and stated relations under a document scope.

A relation is returned only when a current passage in scope states it, and its
ends show the matched group of their entities.
"""

import json
import logging
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from agrag.common.data_models.claim import ClaimSource
from agrag.common.data_models.discovery import (
    DiscoveredRelation,
    DiscoveryStatus,
    RelationEndpoint,
    RelationLookup,
    RelationSupport,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.relation import QUOTES_PROPERTY, quotes_by_chunk
from agrag.cypher.discovery import (
    RelationChoice,
    asserted_relations_query,
    scoped_entities_query,
)
from agrag.evidence._shared import (
    ResolvedScope,
    chunk_from_row,
    resolve_document_scope,
)
from agrag.evidence.claims import passage_source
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
from agrag.graphdb.base import GraphStore
from agrag.schema.errors import StoredSchemaMissingError, UnknownSchemaNameError
from agrag.schema.stored import require_stored_schema


_LOGGER = logging.getLogger(__name__)
# What the graph keeps about a relation for itself. The passages show the rest of it.
_RELATION_RECORD = frozenset(
    {"id", "created_at", "extraction_id", "source_chunk_ids", QUOTES_PROPERTY}
)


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
) -> list[DiscoveredRelation]:
    """Return every relation that a current passage in scope states, by id.

    A symmetric relation that is stored once each way gives two relations, each with
    the ``mirror_id`` of the other. ``without_mirrors`` keeps one of them.

    ``choice`` and ``ids`` keep the relations that ``asserted_relations_query``
    describes. ``symmetric`` keeps only the types that are, or are not, symmetric.
    """
    types = {
        relation.label: relation
        for relation in schema.relations
        if symmetric is None or relation.symmetric is symmetric
    }
    rows = await store.execute_read(
        asserted_relations_query(choice),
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
    ends = await read_endpoints(store, resolved, schema, stored_ids, timeout)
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
