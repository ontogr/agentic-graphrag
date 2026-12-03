"""List and change the review state of candidate groups."""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal
from uuid import UUID

from agrag.candidates.patch import (
    candidate_patch,
    declares_property,
    endpoint_type,
    write_patch,
)
from agrag.common.data_models.candidate import CandidateRecord
from agrag.common.data_models.candidate_review import (
    ApprovalResult,
    CandidateGroup,
    CandidateQuery,
    CandidateState,
    PruneReport,
    ReviewOutcome,
    states_that_reach,
)
from agrag.common.data_models.graph_schema import (
    RESERVED_ENTITY_LABELS,
    RESERVED_RELATION_TYPES,
    GraphSchema,
)
from agrag.common.text import normalize_text
from agrag.cypher.candidate_review import (
    alias_owners_query,
    approved_group_ids_query,
    count_prunable_query,
    delete_prunable_query,
    entity_labels_query,
    list_candidates_query,
    load_candidates_query,
    pending_group_candidates_query,
    relabel_candidate_records_query,
    relabel_candidates_query,
    select_candidate_ids_query,
    select_candidate_keys_query,
    transition_candidates_query,
)
from agrag.cypher.entities import validate_identifier_syntax
from agrag.graphdb.base import GraphStore, GraphStoreTransaction


# The largest row count every graph backend accepts in a LIMIT clause.
_UNBOUNDED_LIMIT = 2**31 - 1


def _filter_params(query: CandidateQuery) -> dict[str, object]:
    return {
        "kind": query.kind,
        "label": query.label,
        "state": query.state,
        "min_count": query.min_count,
    }


async def _select_keys(
    graph_store: GraphStore,
    keys: Sequence[str] | None,
    query: CandidateQuery | None,
) -> list[str]:
    if (keys is None) == (query is None):
        raise ValueError("Pass exactly one of keys and query.")
    if keys is not None:
        return list(dict.fromkeys(keys))
    rows = await graph_store.execute_read(
        select_candidate_keys_query(), _filter_params(query or CandidateQuery())
    )
    return [str(row["key"]) for row in rows]


def _is_covered(group: CandidateGroup, schema: GraphSchema) -> bool:
    record = group.candidate
    # A proposal waits for a reviewer even after the schema declares its type.
    if group.state != "pending" or record.reason == "proposed_type":
        return False
    if record.kind == "entity":
        return any(entity.label == record.label for entity in schema.entities)
    if record.kind == "property":
        return bool(
            record.source_label
            and declares_property(schema, record.source_label, record.label)
        )
    if not (record.source_label and record.target_label):
        return False
    return schema.allows(record.label, record.source_label, record.target_label)


def _resolve_endpoint(
    entity_id: UUID | None,
    text: str | None,
    owner_map: dict[str, set[str]],
    labels: dict[str, list[str]],
    schema: GraphSchema,
    *,
    expected_type: str | None,
) -> tuple[str | None, str | None]:
    owners = (
        {str(entity_id)}
        if entity_id
        else {
            owner
            for key, found in owner_map.items()
            if text
            and key.endswith(":" + normalize_text(text))
            and (expected_type is None or key.startswith(expected_type + ":"))
            for owner in found
        }
    )
    if len(owners) != 1:
        return None, "endpoint_unresolved" if not owners else "endpoint_ambiguous"
    owner = next(iter(owners))
    if owner not in labels:
        return None, "endpoint_missing"
    if endpoint_type(labels[owner], schema) is None:
        return None, "endpoint_type_not_in_schema"
    return owner, None


async def _resolve_group_rows(
    graph_store: GraphStore,
    schema: GraphSchema,
    eligible: Sequence[CandidateRecord],
    *,
    keys: dict[UUID, str],
) -> tuple[list[dict[str, str | None]], dict[str, str]]:
    """Resolve approval rows and check each whole group they belong to.

    Approval moves every candidate that shares a key, so one member with an
    unresolvable endpoint blocks its whole group, including selected records.

    Returns:
        Approval rows for unblocked records, and skip reasons for the rest.
    """
    group_rows = await graph_store.execute_read(
        pending_group_candidates_query(), {"keys": sorted(set(keys.values()))}
    )
    members: list[CandidateRecord] = []
    member_keys: dict[UUID, str] = {}
    for row in group_rows:
        member = CandidateRecord.model_validate(row["candidate"])
        members.append(member)
        member_keys[member.id] = str(row["stored_key"])
    resolved = await _resolve_endpoints(
        graph_store,
        schema,
        members,
        keys=member_keys,
        batch_entities=members,
    )
    blocked: dict[str, str] = {}
    for member in members:
        resolution = resolved[member.id]
        if isinstance(resolution, str):
            blocked.setdefault(member_keys[member.id], resolution)
    rows: list[dict[str, str | None]] = []
    skipped: dict[str, str] = {}
    for record in eligible:
        resolution = resolved.get(record.id)
        key = keys[record.id]
        if resolution is None:
            skipped[str(record.id)] = "no longer pending"
        elif key in blocked:
            skipped[str(record.id)] = blocked[key]
        elif isinstance(resolution, str):
            skipped[str(record.id)] = resolution
        else:
            rows.append(resolution)
    return rows, skipped


async def list_candidates(
    graph_store: GraphStore,
    query: CandidateQuery | None = None,
    *,
    limit: int = 100,
    offset: int = 0,
    schema: GraphSchema | None = None,
    include_covered: bool = False,
    scope_ids: frozenset[str] | None = None,
    keys: frozenset[str] | None = None,
) -> list[CandidateGroup]:
    """List candidate groups, ordered and paged by aggregate sightings.

    When a schema is supplied, covered pending candidates are hidden unless
    ``include_covered`` is true.

    Args:
        graph_store: Store used to read candidate groups.
        query: Optional filters for kind, label, state, and sighting count.
        limit: Maximum number of groups to return.
        offset: Number of groups to skip before the page.
        schema: Schema used to identify already-covered candidates.
        include_covered: Whether to retain candidates covered by the schema.
        scope_ids: Document node ids whose evidence may be read. None allows
            every document.
        keys: Group keys to include. None includes every group.

    Returns:
        Matching candidate groups.

    Raises:
        ValueError: If ``limit`` or ``offset`` is negative.
    """
    if limit < 0 or offset < 0:
        raise ValueError("limit and offset must not be negative.")
    params: dict[str, object] = {
        **_filter_params(query or CandidateQuery()),
        "limit": (
            _UNBOUNDED_LIMIT if schema is not None and not include_covered else limit
        ),
        "offset": 0 if schema is not None and not include_covered else offset,
    }
    if scope_ids is not None:
        params["scope_ids"] = sorted(scope_ids)
    if keys is not None:
        params["keys"] = sorted(keys)
    rows = await graph_store.execute_read(
        list_candidates_query(scoped=scope_ids is not None, keyed=keys is not None),
        params,
    )
    groups = [CandidateGroup.from_row(row) for row in rows]
    if schema is None or include_covered:
        return groups
    visible = [group for group in groups if not _is_covered(group, schema)]
    return visible[offset : offset + limit]


async def move_candidates(
    graph_store: GraphStore,
    rows: list[dict[str, str | None]],
    *,
    to_state: CandidateState,
    now: datetime | None = None,
) -> ReviewOutcome:
    """Move candidate groups whose current states allow ``to_state``.

    Groups that are missing or cannot make the transition remain unchanged
    and appear in ``skipped``. Successful writes update the candidate state
    and decision time.

    Args:
        graph_store: Store containing the candidate groups.
        rows: Group keys and optional endpoint ids used for approval.
        to_state: State to enter.
        now: Decision time, or the current UTC time when omitted.

    Returns:
        Keys changed and keys skipped with their reasons.
    """
    if not rows:
        return ReviewOutcome()
    moved = await graph_store.execute_write(
        transition_candidates_query(),
        {
            "rows": rows,
            "from_states": states_that_reach(to_state),
            "to_state": to_state,
            "decided_at": (now or datetime.now(UTC)).isoformat(),
        },
    )
    changed = [str(row["key"]) for row in moved]
    changed_set = set(changed)
    return ReviewOutcome(
        changed=changed,
        skipped={
            str(row["key"]): f"not found, or its state cannot move to {to_state}"
            for row in rows
            if str(row["key"]) not in changed_set
        },
    )


async def reject_candidates(
    graph_store: GraphStore,
    *,
    keys: Sequence[str] | None = None,
    query: CandidateQuery | None = None,
    now: datetime | None = None,
) -> ReviewOutcome:
    """Reject selected candidate groups and retain them as suppression records.

    Pass exactly one of ``keys`` or ``query``. Both can select pending and approved
    groups. Use ``CandidateQuery(state="approved")`` to select approved groups.

    Args:
        graph_store: Store containing candidate groups.
        keys: Explicit group keys to reject.
        query: Filters used to select groups to reject.
        now: Decision time, or the current UTC time when omitted.

    Returns:
        Keys rejected and keys skipped with their reasons.

    Raises:
        ValueError: If both or neither of ``keys`` and ``query`` are supplied.
    """
    selected = await _select_keys(graph_store, keys, query)
    return await move_candidates(
        graph_store, [{"key": key} for key in selected], to_state="rejected", now=now
    )


def _endpoint_moves(
    records: Sequence[CandidateRecord], moved_ids: set[UUID], from_label: str
) -> set[tuple[str, str]]:
    """Return the entity text and label pairs whose renamed group has no twin left.

    An unresolved endpoint follows a rename only when every entity with that
    text and the old label moved. A twin left under the old label blocks it.
    """
    moved = {
        (normalize_text(record.text), record.label)
        for record in records
        if record.id in moved_ids
    }
    blocked = {
        (normalize_text(record.text), record.label)
        for record in records
        if record.kind == "entity"
        and record.label == from_label
        and record.id not in moved_ids
    }
    return moved - blocked


def _relabel_endpoint_values(
    record: CandidateRecord,
    endpoint_moves: set[tuple[str, str]],
    from_label: str,
    to_label: str,
) -> dict[str, str] | None:
    if record.state != "pending" or record.kind not in ("relation", "property"):
        return None
    values: dict[str, str] = {}
    if (
        record.source_entity_id is None
        and record.source_label == from_label
        and record.source_text is not None
        and (normalize_text(record.source_text), from_label) in endpoint_moves
    ):
        values["source_label"] = to_label
    if (
        record.target_entity_id is None
        and record.target_label == from_label
        and record.target_text is not None
        and (normalize_text(record.target_text), from_label) in endpoint_moves
    ):
        values["target_label"] = to_label
    return values or None


async def relabel_candidates(
    graph_store: GraphStore,
    *,
    kind: Literal["entity", "relation"],
    from_label: str,
    to_label: str,
) -> ReviewOutcome:
    """Rename pending candidate groups and matching unresolved entity endpoints.

    Pending groups whose new key has already been reviewed remain unchanged.
    Groups at a pending destination merge by sharing the recomputed key.

    Args:
        graph_store: Store containing the candidate groups.
        kind: Candidate kind to rename.
        from_label: Current candidate label.
        to_label: Replacement label.

    Returns:
        Source keys moved and source keys skipped with their reasons.

    Raises:
        ValueError: If ``to_label`` is malformed or reserved, or both labels
            are equal.
    """
    validate_identifier_syntax(to_label)
    reserved_labels = (
        RESERVED_ENTITY_LABELS if kind == "entity" else RESERVED_RELATION_TYPES
    )
    if to_label in reserved_labels:
        raise ValueError(f"{to_label!r} is a reserved graph label")
    if from_label == to_label:
        raise ValueError("from_label and to_label must differ")

    async def relabel_in_transaction(
        transaction: GraphStoreTransaction,
    ) -> ReviewOutcome:
        rows = await transaction.execute_read(
            relabel_candidate_records_query(),
            {"kind": kind, "from_label": from_label, "to_label": to_label},
        )
        records: list[CandidateRecord] = []
        stored_keys: dict[UUID, str] = {}
        for row in rows:
            record = CandidateRecord.model_validate(row["candidate"])
            records.append(record)
            stored_keys[record.id] = str(row["key"])
        states_by_key: dict[str, set[str]] = {}
        for record in records:
            states_by_key.setdefault(stored_keys[record.id], set()).add(record.state)

        sources = [
            record
            for record in records
            if record.kind == kind
            and record.label == from_label
            and record.state == "pending"
        ]
        skipped: dict[str, str] = {}
        moving: dict[UUID, str] = {}
        for record in sources:
            new_key = record.model_copy(update={"label": to_label}).key
            if states_by_key.get(new_key, set()) & {"approved", "rejected"}:
                skipped[stored_keys[record.id]] = "destination is approved or rejected"
                continue
            moving[record.id] = new_key

        moved_ids: set[UUID] = set()
        if moving:
            written = await transaction.execute_write(
                relabel_candidates_query(),
                {
                    "rows": [
                        {"id": str(record_id), "label": to_label, "key": new_key}
                        for record_id, new_key in moving.items()
                    ]
                },
            )
            moved_ids = {UUID(str(row["id"])) for row in written}
        changed: list[str] = []
        for record in sources:
            if record.id not in moving:
                continue
            key = stored_keys[record.id]
            if record.id in moved_ids:
                if key not in changed:
                    changed.append(key)
            else:
                skipped[key] = "destination is approved or rejected"

        endpoint_moves = _endpoint_moves(records, moved_ids, from_label)
        endpoint_rows = [
            {"id": str(record.id), "key": stored_keys[record.id], **values}
            for record in records
            if (
                values := _relabel_endpoint_values(
                    record, endpoint_moves, from_label, to_label
                )
            )
            is not None
        ]
        if endpoint_rows:
            await transaction.execute_write(
                relabel_candidates_query(), {"rows": endpoint_rows}
            )
        return ReviewOutcome(changed=changed, skipped=skipped)

    return await graph_store.run_in_transaction(relabel_in_transaction)


async def prune_candidates(
    graph_store: GraphStore,
    *,
    include_rejected: bool = False,
    pending_older_than_days: int | None = None,
    below_count: int | None = None,
    apply: bool = False,
    now: datetime | None = None,
) -> PruneReport:
    """Count or delete groups matching the selected prune criteria.

    Matching groups are only deleted when ``apply`` is true and at least
    one group matches. The report distinguishes a dry run from a deletion.

    Args:
        graph_store: Store containing candidate groups.
        include_rejected: Include rejected groups.
        pending_older_than_days: Include pending groups older than this many days.
        below_count: Include pending groups below this sighting count.
        apply: Whether to delete matching groups.
        now: Reference time, or the current UTC time when omitted.

    Returns:
        Counts of matched and deleted groups and whether deletion ran.

    Raises:
        ValueError: If no criterion is set or a numeric threshold is below one.
    """
    if not (
        include_rejected
        or pending_older_than_days is not None
        or below_count is not None
    ):
        raise ValueError("Give at least one prune criterion.")
    if pending_older_than_days is not None and pending_older_than_days < 1:
        raise ValueError("pending_older_than_days must be at least 1.")
    if below_count is not None and below_count < 1:
        raise ValueError("below_count must be at least 1.")
    current = now or datetime.now(UTC)
    params: dict[str, object] = {
        "rejected": include_rejected,
        "older_than": (current - timedelta(days=pending_older_than_days))
        .astimezone(UTC)
        .isoformat()
        if pending_older_than_days is not None
        else None,
        "below_count": below_count,
    }
    counted = await graph_store.execute_read(count_prunable_query(), params)
    matched = int(counted[0]["matched"]) if counted else 0
    if not apply or not matched:
        return PruneReport(matched=matched, deleted=0, applied=False)
    deleted_rows = await graph_store.execute_write(delete_prunable_query(), params)
    deleted = int(deleted_rows[0]["deleted"]) if deleted_rows else 0
    return PruneReport(matched=matched, deleted=deleted, applied=True)


async def approve_candidates(  # noqa: PLR0912
    graph_store: GraphStore,
    schema: GraphSchema,
    *,
    candidate_ids: Sequence[UUID] | None = None,
    query: CandidateQuery | None = None,
    output: Path | None = None,
    overwrite: bool = False,
    now: datetime | None = None,
    type_descriptions: Mapping[str, Mapping[str, str]] | None = None,
) -> ApprovalResult:
    """Approve resolvable candidates and plan a deterministic schema patch.

    Pass exactly one of ``candidate_ids`` or ``query``. Only pending candidates with
    resolvable endpoints are approved. If any candidate changes state, a patch
    is built from the approved groups; ``output`` also writes it as JSON.

    Args:
        graph_store: Store containing candidates and endpoint entities.
        schema: Schema used to resolve endpoints and plan additions.
        candidate_ids: Candidate ids to approve.
        query: Filters used to select candidate ids.
        output: Optional path for the patch JSON file.
        overwrite: Whether to replace an existing output file.
        now: Decision and patch creation time, or current UTC time.
        type_descriptions: Descriptions for new entity and relation labels.

    Returns:
        Approval results and a patch when at least one group changes state.
        The output path is set only when the file was written.

    Raises:
        ValueError: If both or neither of ``candidate_ids`` and ``query`` are supplied.
        FileExistsError: If ``output`` exists and ``overwrite`` is false.
    """
    if (candidate_ids is None) == (query is None):
        raise ValueError("Pass exactly one of candidate_ids and query.")
    if candidate_ids is None:
        selected = await graph_store.execute_read(
            select_candidate_ids_query(), _filter_params(query or CandidateQuery())
        )
        candidate_ids = [UUID(str(row["id"])) for row in selected]
    if not candidate_ids:
        return ApprovalResult(outcome=ReviewOutcome())
    if output is not None and output.exists() and not overwrite:
        raise FileExistsError(output)
    loaded = await graph_store.execute_read(
        load_candidates_query(), {"ids": [str(value) for value in candidate_ids]}
    )
    records_by_id = {
        record.id: (record, str(row["stored_key"]))
        for row in loaded
        for record in [CandidateRecord.model_validate(row["candidate"])]
    }
    skipped: dict[str, str] = {}
    pending: list[CandidateRecord] = []
    for candidate_id in candidate_ids:
        loaded_record = records_by_id.get(candidate_id)
        if loaded_record is None:
            skipped[str(candidate_id)] = "not found"
        elif loaded_record[0].state != "pending":
            skipped[str(candidate_id)] = f"state is {loaded_record[0].state}"
        else:
            pending.append(loaded_record[0])
    declared = {
        "entity": {entity.label for entity in schema.entities},
        "relation": {relation.label for relation in schema.relations},
    }
    eligible: list[CandidateRecord] = []
    for record in pending:
        description = (type_descriptions or {}).get(record.kind, {}).get(record.label)
        if (
            record.kind in declared
            and record.label not in declared[record.kind]
            and not (description and description.strip())
        ):
            skipped[str(record.id)] = "description_required"
        else:
            eligible.append(record)
    rows, group_skipped = await _resolve_group_rows(
        graph_store,
        schema,
        eligible,
        keys={record.id: records_by_id[record.id][1] for record in eligible},
    )
    skipped.update(group_skipped)
    moved = await move_candidates(graph_store, rows, to_state="approved", now=now)
    skipped.update(moved.skipped)
    outcome = ReviewOutcome(changed=moved.changed, skipped=skipped)
    if not moved.changed:
        return ApprovalResult(outcome=outcome)
    approved_rows = await graph_store.execute_read(
        approved_group_ids_query(), {"keys": moved.changed}
    )
    approved_ids = [UUID(str(row["id"])) for row in approved_rows]
    patch = await candidate_patch(
        graph_store,
        schema,
        ids=approved_ids,
        now=now,
        type_descriptions=type_descriptions,
    )
    path = write_patch(patch, output, overwrite=overwrite) if output else None
    return ApprovalResult(
        outcome=outcome, patch=patch, path=str(path) if path else None
    )


async def _resolve_endpoints(  # noqa: PLR0912
    graph_store: GraphStore,
    schema: GraphSchema,
    records: Sequence[CandidateRecord],
    *,
    keys: dict[UUID, str],
    batch_entities: Sequence[CandidateRecord] = (),
) -> dict[UUID, dict[str, str | None] | str]:
    proposed = {
        (candidate.label, normalize_text(candidate.text))
        for candidate in batch_entities
        if candidate.kind == "entity"
    }
    needs: set[str] = set()
    merge_keys: set[str] = set()
    for record in records:
        if record.kind == "entity":
            continue
        for entity_id, text in (
            (record.source_entity_id, record.source_text),
            (
                record.target_entity_id,
                record.target_text if record.kind == "relation" else None,
            ),
        ):
            if entity_id:
                needs.add(str(entity_id))
            elif text:
                merge_keys.update(
                    f"{entity.label}:{normalize_text(text)}"
                    for entity in schema.entities
                )
    owner_map: dict[str, set[str]] = {}
    if merge_keys:
        for row in await graph_store.execute_read(
            alias_owners_query(), {"merge_keys": sorted(merge_keys)}
        ):
            owner_map.setdefault(str(row["merge_key"]), set()).add(
                str(row["entity_id"])
            )
    needs.update(owner for owners in owner_map.values() for owner in owners)
    labels_rows = (
        await graph_store.execute_read(entity_labels_query(), {"ids": sorted(needs)})
        if needs
        else []
    )
    labels = {str(row["id"]): list(row["labels"]) for row in labels_rows}
    resolved: dict[UUID, dict[str, str | None] | str] = {}
    for record in records:
        row: dict[str, str | None] = {"key": keys[record.id]}
        if record.kind == "entity":
            resolved[record.id] = row
            continue
        reason: str | None = None
        sides = [("source", record.source_entity_id, record.source_text)]
        if record.kind == "relation":
            sides.append(("target", record.target_entity_id, record.target_text))
        for side, entity_id, text in sides:
            expected_type = (
                record.source_label if side == "source" else record.target_label
            )
            owner, reason = _resolve_endpoint(
                entity_id,
                text,
                owner_map,
                labels,
                schema,
                expected_type=expected_type,
            )
            # A relation or property may name an entity that this call approves
            # but that conversion has not created yet.
            if (
                reason == "endpoint_unresolved"
                and entity_id is None
                and (expected_type, normalize_text(text or "")) in proposed
            ):
                reason = None
            if reason:
                break
            row[f"{side}_entity_id"] = owner
        resolved[record.id] = reason or row
    return resolved
