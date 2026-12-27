"""Read the matched groups of entities and the passages that mention them.

An entity or group is returned only with the passages that mention it, and only
when at least one of those passages is in the caller's scope. Each passage is an
evidence id. An entity whose passages are all superseded is returned as
unsupported, with no passages.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from agrag.common.data_models.chunk import Chunk
from agrag.common.data_models.entity import leaf_label_of_merge_key
from agrag.common.data_models.entity_group import EntityGroup, GroupMember
from agrag.common.data_models.entity_search import (
    EntityKind,
    SupportingPassage,
)
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.cypher.evidence import (
    entity_mentions_query,
    entity_scope_passage_counts_query,
)
from agrag.evidence._shared import (
    ResolvedScope,
    StoredChunk,
    chunk_location,
    chunk_reference,
    run_with_timeout,
    stored_chunk,
)
from agrag.evidence.contract import (
    MAX_OTHER_NAMES,
)
from agrag.evidence.ids import encode_evidence_id
from agrag.graphdb.base import GraphStore
from agrag.graphdb.entity_groups import read_entity_groups


_INTERNAL_PROPERTIES = frozenset(
    {
        "id",
        "name",
        "merge_key",
        "name_key",
        "merge_count",
        "occurrence",
        "extracted_aliases",
        "alias_keys",
        "extraction_id",
        "match_searched",
        "merge_write_id",
        "source_chunk_ids",
        "created_at",
        "embedding",
    }
)
_EVERY_PASSAGE = 2**31 - 1


@dataclass(frozen=True)
class _VisibleEntity:
    """An entity with the passages in scope that mention it.

    Attributes:
        name: The entity name.
        label: The entity's effective declared type.
        properties: The schema properties of the entity.
        supports: Visible passages that mention the entity, in the order returned.
    """

    name: str
    label: str
    properties: dict[str, object]
    supports: list[SupportingPassage] = field(default_factory=list)

    @property
    def kind(self) -> EntityKind:
        """Return SUPPORTED when a visible passage mentions the entity."""
        return EntityKind.SUPPORTED if self.supports else EntityKind.UNSUPPORTED


@dataclass(frozen=True)
class VisibleGroup:
    """A matched group, with the members that have a passage in scope.

    Attributes:
        entity_id: The id of the member that shows the group.
        name: The name the group is shown by.
        other_names: The other names of the group, up to the reply cap.
        label: The effective type of the shown member.
        properties: The schema properties of the group, merged over its members
            with a visible passage in scope.
        member_ids: The members with a passage in scope, the shown one first.
        supports: Visible passages of the members, up to the support limit.
    """

    entity_id: str
    name: str
    other_names: list[str]
    label: str
    properties: dict[str, object]
    member_ids: list[str]
    supports: list[SupportingPassage] = field(default_factory=list)

    @property
    def kind(self) -> EntityKind:
        """Return SUPPORTED when a visible passage mentions the group."""
        return EntityKind.SUPPORTED if self.supports else EntityKind.UNSUPPORTED


async def _load_visible(
    store: GraphStore,
    entity_ids: Iterable[str],
    resolved: ResolvedScope,
    support_limit: int,
    *,
    schema: GraphSchema,
    allowed: frozenset[str] | None = None,
    bodies: bool = True,
    current_only: bool = False,
    timeout: float | None = None,
) -> dict[str, _VisibleEntity]:
    """Return visible entities that have a passage in scope, with their support.

    An entity with no passage in scope is left out. An entity whose leaf label
    has no declared type or retained ancestor is hidden entirely, so none of
    its rows contribute support. With ``allowed``, an entity that shows as any
    other type is hidden too.
    """
    ids = sorted(set(entity_ids))
    if not ids:
        return {}
    rows = await store.execute_read(
        entity_mentions_query(bodies=bodies, current_only=current_only),
        {
            "entity_ids": ids,
            "scope_ids": sorted(resolved.node_ids),
            "all_documents": resolved.all_documents,
            "support_limit": support_limit,
        },
        timeout=timeout,
    )
    visible: dict[str, _VisibleEntity] = {}
    for row in rows:
        entity_id = str(row["entity_id"])
        entry = visible.get(entity_id)
        if entry is None:
            entity = row["entity"]
            merge_key = entity.get("merge_key")
            if not merge_key:
                continue
            label = schema.visible_type(leaf_label_of_merge_key(str(merge_key)))
            if label is None or (allowed is not None and label not in allowed):
                continue
            entry = _VisibleEntity(
                name=str(entity.get("name", "")),
                label=label,
                properties=_properties(entity),
            )
            visible[entity_id] = entry
        if row["visible"]:
            stored = stored_chunk(row)
            entry.supports.append(supporting_passage(stored.chunk, stored.document_key))
    return visible


async def read_mentions(
    store: GraphStore,
    entity_ids: Sequence[str],
    resolved: ResolvedScope,
    *,
    bodies: bool = True,
    timeout: float | None = None,
) -> list[tuple[str, StoredChunk]]:
    """Return every current passage in scope that mentions one of the entities.

    Args:
        store: The graph store to read.
        entity_ids: Stored entity ids.
        resolved: The document scope the passages must belong to.
        bodies: Whether to load the text of the passages.
        timeout: Timeout in seconds for the store read.

    Returns:
        One pair for each entity and passage, in document and reading order.
    """
    rows = await store.execute_read(
        entity_mentions_query(bodies=bodies, current_only=True),
        {
            "entity_ids": list(entity_ids),
            "scope_ids": sorted(resolved.node_ids),
            "all_documents": resolved.all_documents,
            "support_limit": _EVERY_PASSAGE,
        },
        timeout=timeout,
    )
    found = [
        (str(row["entity_id"]), stored_chunk(row)) for row in rows if row["visible"]
    ]
    found.sort(key=lambda item: (item[1].document_key, item[1].chunk.index, item[0]))
    return found


async def visible_groups(
    store: GraphStore,
    entity_ids: Sequence[str],
    resolved: ResolvedScope,
    support_limit: int,
    *,
    schema: GraphSchema,
    allowed: frozenset[str] | None = None,
    bodies: bool = True,
    current_only: bool = False,
    timeout: float | None = None,
) -> dict[str, VisibleGroup]:
    """Return the matched group of each id, with the members that are in scope.

    A member joins the group only when a passage in scope mentions it, so a
    member outside the scope adds no name, passage or edge. The group is shown
    by its member with the most passages in scope. An id with no member in
    scope is left out of the result. So is the id of a member that may not be
    shown, because its group would reveal what it was joined with.

    Args:
        store: The graph store to read.
        entity_ids: Entity ids or resolved entity ids.
        resolved: The document scope the passages must belong to.
        support_limit: The most passages listed for the group.
        schema: The schema the entities belong to.
        allowed: The labels that may show, or None for every declared type.
        bodies: Whether to load the text of the passages. No result holds it.
        current_only: Whether a passage counts only when it has the current
            content of its document. See ``entity_mentions_query``.
        timeout: Timeout in seconds for each store read.

    Returns:
        The group by requested id.
    """
    groups = await run_with_timeout(
        lambda: read_entity_groups(store, [UUID(item) for item in entity_ids]),
        timeout,
    )
    member_ids = sorted(
        {str(member.id) for group in groups.values() for member in group.members}
    )
    if not member_ids:
        return {}
    visible = await _load_visible(
        store,
        member_ids,
        resolved,
        support_limit,
        schema=schema,
        allowed=allowed,
        bodies=bodies,
        current_only=current_only,
        timeout=timeout,
    )
    count_rows = await store.execute_read(
        entity_scope_passage_counts_query(),
        {
            "entity_ids": member_ids,
            "scope_ids": sorted(resolved.node_ids),
            "all_documents": resolved.all_documents,
        },
        timeout=timeout,
    )
    counts = {str(row["entity_id"]): int(row["passage_count"]) for row in count_rows}
    result: dict[str, VisibleGroup] = {}
    for requested, group in groups.items():
        members = [
            GroupMember(
                id=member.id,
                name=member.name,
                passage_count=counts.get(str(member.id), 0),
            )
            for member in group.members
            if str(member.id) in visible
        ]
        members = [member for member in members if member.passage_count > 0]
        shown_ids = {member.id for member in members}
        hidden_ids = {member.id for member in group.members} - shown_ids
        if not members or requested in hidden_ids:
            continue
        scoped = EntityGroup(members=members)
        shown = visible[str(scoped.shown_id)]
        member_keys = [str(member_id) for member_id in scoped.member_ids]
        # One passage can mention several members of a group.
        supports = list(
            {
                support.evidence_id: support
                for key in member_keys
                for support in visible[key].supports
            }.values()
        )
        result[str(requested)] = VisibleGroup(
            entity_id=str(scoped.shown_id),
            name=scoped.shown_name,
            other_names=scoped.other_names[:MAX_OTHER_NAMES],
            label=shown.label,
            properties=_merged_properties([visible[key] for key in member_keys]),
            member_ids=member_keys,
            supports=supports[:support_limit],
        )
    return result


def _merged_properties(members: Sequence[_VisibleEntity]) -> dict[str, object]:
    """Return the properties of a group, one value per key.

    The first member that has a key gives its value. Distinct descriptions are
    joined with " | " in member order.
    """
    merged: dict[str, object] = {}
    for member in members:
        for key, value in member.properties.items():
            merged.setdefault(key, value)
    descriptions = dict.fromkeys(
        str(member.properties.get("description") or "") for member in members
    )
    descriptions.pop("", None)
    if descriptions:
        merged["description"] = " | ".join(descriptions)
    return merged


def _properties(entity: Mapping[str, Any]) -> dict[str, object]:
    """Return the schema properties of an entity map, without internal fields."""
    return {
        key: value
        for key, value in entity.items()
        if key not in _INTERNAL_PROPERTIES and value is not None
    }


def supporting_passage(
    chunk: Chunk, document_key: str, quote: str | None = None
) -> SupportingPassage:
    """Build the public support entry for a visible chunk."""
    return SupportingPassage(
        evidence_id=encode_evidence_id(chunk_reference(chunk)),
        document_key=document_key,
        location=chunk_location(chunk),
        heading_path=list(chunk.heading_path),
        quote=quote,
    )
