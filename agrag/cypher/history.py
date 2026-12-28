"""Cypher builders for conversation history constraints, reads and writes.

History records carry a private marker as well as their domain labels. This
keeps their constraints and reads separate from knowledge entities that use
the same labels. Every query is scoped to a project, directly or through a
task id resolved under that project.
"""

from agrag.common.data_models.decision import (
    DECISION_LABEL,
    DEPENDS_ON,
    HAS_SUPPORT,
    MADE,
    SUPPORT_LABEL,
)
from agrag.common.data_models.task import (
    EVENT_LABEL,
    HAS_EVENT,
    HAS_STEP,
    HISTORY_RECORD_PROPERTY,
    PROJECT_LABEL,
    REQUEST_LABEL,
    STEP_LABEL,
    STEP_STATE_ORDER,
    TASK_LABEL,
)
from agrag.cypher.entities import validate_identifier
from agrag.cypher.scope import visible_task_clause


_PROJECT = validate_identifier(PROJECT_LABEL)
_TASK = validate_identifier(TASK_LABEL)
_EVENT = validate_identifier(EVENT_LABEL)
_STEP = validate_identifier(STEP_LABEL)
_REQUEST = validate_identifier(REQUEST_LABEL)
_HAS_EVENT = validate_identifier(HAS_EVENT)
_HAS_STEP = validate_identifier(HAS_STEP)
_DECISION = validate_identifier(DECISION_LABEL)
_SUPPORT = validate_identifier(SUPPORT_LABEL)
_MADE = validate_identifier(MADE)
_HAS_SUPPORT = validate_identifier(HAS_SUPPORT)
_DEPENDS_ON = validate_identifier(DEPENDS_ON)


def history_unique_constraints() -> list[tuple[str, tuple[str, ...]]]:
    """List the uniqueness constraints that history writes depend on.

    Returns:
        One ``(label, properties)`` pair per constraint. A pair with several
        properties makes the combination unique. Pass each pair to
        ``GraphStore.ensure_unique_constraint``; running the list again is
        harmless.
    """
    marker = (HISTORY_RECORD_PROPERTY,)
    return [
        (_PROJECT, (*marker, "project_id")),
        (_TASK, (*marker, "id")),
        (_TASK, (*marker, "project_id", "name")),
        (_EVENT, (*marker, "id")),
        (_EVENT, (*marker, "task_id", "sequence")),
        (_STEP, (*marker, "id")),
        (_STEP, (*marker, "task_id", "name")),
        (_REQUEST, (*marker, "id")),
        (_REQUEST, (*marker, "project_id", "request_id")),
        (_DECISION, (*marker, "id")),
        (_DECISION, (*marker, "task_id", "choice_key", "revision")),
        (_SUPPORT, (*marker, "id")),
    ]


def create_decision_query(*, text_copy_set: str = "") -> str:
    """Build a transaction-scoped decision and support write.

    Args:
        text_copy_set: Extra ``SET`` clauses for the new decision node, from
            ``GraphStore.fulltext_copy_set``. Empty by default.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "id: $task_id, project_id: $project_id}) "
        f"CREATE (t)-[:{_MADE}]->(d:{_DECISION}) SET d = $decision "
        f"SET d.{HISTORY_RECORD_PROPERTY} = true "
        f"{text_copy_set + ' ' if text_copy_set else ''}"
        "WITH d UNWIND $supports AS item "
        f"CREATE (d)-[:{_HAS_SUPPORT}]->(s:{_SUPPORT}) SET s = item "
        f"SET s.{HISTORY_RECORD_PROPERTY} = true "
        "WITH d, s, item "
        f"OPTIONAL MATCH (target:{_DECISION} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, id: item.target_decision_id}}) "
        "FOREACH (_ IN CASE WHEN item.target_decision_id IS NULL "
        "THEN [] ELSE [1] END | "
        f"CREATE (d)-[:{_DEPENDS_ON}]->(target)) "
        "RETURN d.id AS id"
    )


def decision_by_id_query() -> str:
    """Build a project-scoped decision read with its supports.

    The task must be visible under the scope parameters set by
    ``scope_parameters``.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        f"project_id: $project_id}})-[:{_MADE}]->"
        f"(d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, id: $id}}) "
        f"WHERE {visible_task_clause('t')} "
        f"OPTIONAL MATCH (p:{_PROJECT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, project_id: $project_id}}) "
        f"OPTIONAL MATCH (d)-[:{_HAS_SUPPORT}]->"
        f"(s:{_SUPPORT} {{{HISTORY_RECORD_PROPERTY}: true, current: true}}) "
        "WITH d, t, p, s ORDER BY s.current DESC, s.ordinal "
        "WITH d, t, p, collect(s) AS supports "
        "RETURN d AS decision, supports, t.name AS task_name, "
        "coalesce(p.review_incomplete, false) AS review_incomplete "
        "LIMIT 1"
    )


def decision_state_query() -> str:
    """Build a project-scoped lifecycle update without changing decision text."""
    return (
        f"MATCH (:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        f"project_id: $project_id}})-[:{_MADE}]->"
        f"(d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, id: $id}}) "
        "SET d.state = $state, d.rejection_reason = $reason, "
        "d.rejected_by = $by, d.rejected_at = $rejected_at, "
        "d.review_state = 'clear', d.review_reason = null "
        f"WITH d MATCH (p:{_PROJECT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, project_id: $project_id}}) "
        "SET d.review_pending = true, p.review_incomplete = true, "
        "p.review_epoch = coalesce(p.review_epoch, 0) + 1 "
        "RETURN d.id AS id"
    )


def decision_page_query() -> str:
    """Build a project-scoped decision list for one task."""
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: $task_name})"
        f"-[:{_MADE}]->(d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        f"WHERE ({visible_task_clause('t')}) "
        "AND ($include_history OR d.state = 'active') "
        f"WITH t, d, $project_id AS project_id "
        f"OPTIONAL MATCH (p:{_PROJECT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, project_id: project_id}}) "
        f"OPTIONAL MATCH (d)-[:{_HAS_SUPPORT}]->"
        f"(s:{_SUPPORT} {{{HISTORY_RECORD_PROPERTY}: true, current: true}}) "
        "WITH t, d, p, s ORDER BY s.current DESC, s.ordinal "
        "WITH t, d, p, collect(s) AS supports "
        "RETURN d AS decision, supports, t.name AS task_name, "
        "coalesce(p.review_incomplete, false) AS review_incomplete "
        "ORDER BY d.created_at DESC LIMIT $limit"
    )


def task_decision_page_query() -> str:
    """Build a bounded read of one task's active decisions for its resume view."""
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, id: $task_id})"
        f"-[:{_MADE}]->(d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "state: 'active'}) "
        f"MATCH (p:{_PROJECT} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id}) "
        f"WHERE {visible_task_clause('t')} "
        f"OPTIONAL MATCH (d)-[:{_HAS_SUPPORT}]->(s:{_SUPPORT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, current: true}}) "
        "WITH t, d, p, s ORDER BY s.current DESC, s.ordinal "
        "WITH t, d, p, collect(s) AS supports "
        "RETURN d AS decision, supports, t.name AS task_name, "
        "p.review_incomplete AS review_incomplete "
        "ORDER BY d.created_at DESC LIMIT $limit"
    )


def task_decision_count_query() -> str:
    """Build the count of one task's active decisions for its resume view."""
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, id: $task_id})"
        f"-[:{_MADE}]->(d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "state: 'active'}) "
        f"WHERE {visible_task_clause('t')} "
        "RETURN count(d) AS count"
    )


def task_review_decisions_query() -> str:
    """Build a bounded read of active decisions that need review for a task."""
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, id: $task_id})"
        f"-[:{_MADE}]->(d:{_DECISION} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, state: 'active'}}) "
        f"MATCH (p:{_PROJECT} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id}) "
        f"WHERE {visible_task_clause('t')} "
        "AND (d.review_state = 'needs_review' OR p.review_incomplete) "
        f"OPTIONAL MATCH (d)-[:{_HAS_SUPPORT}]->"
        f"(s:{_SUPPORT} {{{HISTORY_RECORD_PROPERTY}: true, current: true}}) "
        "WITH t, d, p, s ORDER BY s.current DESC, s.ordinal "
        "WITH t, d, p, collect(s) AS supports "
        "RETURN d AS decision, supports, t.name AS task_name, "
        "p.review_incomplete AS review_incomplete "
        "ORDER BY d.created_at DESC LIMIT $limit"
    )


def task_conflict_keys_query() -> str:
    """Build a bounded read of choice keys conflicting with one task."""
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, id: $task_id})"
        f"-[:{_MADE}]->(d:{_DECISION} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, state: 'active'}}) "
        f"MATCH (other:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        f"project_id: $project_id}})-[:{_MADE}]->"
        f"(candidate:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "state: 'active', choice_key: d.choice_key}) "
        f"WHERE {visible_task_clause('t')} "
        f"AND {visible_task_clause('other')} "
        "AND other.id <> t.id AND candidate.conclusion <> d.conclusion "
        "RETURN DISTINCT d.choice_key AS choice_key "
        "ORDER BY choice_key LIMIT $limit"
    )


def task_conflict_decisions_query() -> str:
    """Build a read of active decisions for the requested conflicting choices."""
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        f"project_id: $project_id}})-[:{_MADE}]->"
        f"(d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "state: 'active'}) "
        f"WHERE {visible_task_clause('t')} AND d.choice_key IN $choice_keys "
        f"WITH t, d, $project_id AS project_id "
        f"OPTIONAL MATCH (p:{_PROJECT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, project_id: project_id}}) "
        f"OPTIONAL MATCH (d)-[:{_HAS_SUPPORT}]->"
        f"(s:{_SUPPORT} {{{HISTORY_RECORD_PROPERTY}: true, current: true}}) "
        "WITH t, d, p, s ORDER BY s.current DESC, s.ordinal "
        "WITH t, d, p, collect(s) AS supports "
        "RETURN d AS decision, supports, t.name AS task_name, "
        "coalesce(p.review_incomplete, false) AS review_incomplete "
        "ORDER BY d.choice_key, t.name, d.created_at DESC LIMIT $limit"
    )


def find_task_query() -> str:
    """Build Cypher reading one task by its project and name.

    Returns:
        Parameterized Cypher expecting ``$project_id`` and ``$name`` and the
        scope parameters. Returns no row when the project has no task of that
        name. ``visible`` tells a reader whether the task may be shown; a
        writer uses the row to refuse a duplicate name even when hidden.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: $name}) "
        "RETURN t.id AS id, t.project_id AS project_id, t.name AS name, "
        "t.goal AS goal, t.state AS state, t.event_sequence AS event_sequence, "
        "t.author AS author, t.created_at AS created_at, "
        f"{visible_task_clause('t')} AS visible"
    )


def create_task_query() -> str:
    """Build Cypher creating a task and its project node.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$id``, ``$name``,
        ``$goal``, ``$state``, ``$author``, ``$created_at``,
        ``$read_document_keys`` and ``$read_decision_ids``. A duplicate
        ``(project_id, name)`` fails the uniqueness constraint.
    """
    return (
        f"MERGE (p:{_PROJECT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, project_id: $project_id}}) "
        "ON CREATE SET p.review_incomplete = false, p.review_epoch = 0 "
        f"CREATE (t:{_TASK} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, id: $id, "
        "project_id: $project_id, name: $name, "
        "goal: $goal, state: $state, event_sequence: 0, author: $author, "
        "created_at: $created_at, read_document_keys: $read_document_keys, "
        "read_decision_ids: $read_decision_ids}) "
        "RETURN t.id AS id"
    )


def append_event_query() -> str:
    """Build Cypher that takes the next sequence number and creates an event.

    The counter is incremented in the same statement that reads it, so two
    writers cannot read the same value. The event id is set by
    ``set_event_id_query`` once the number is known.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$task_id``, ``$kind``,
        ``$role``, ``$tool_name``, ``$payload``, ``$payload_sha256``,
        ``$truncated``, ``$author`` and ``$recorded_at``. Returns ``sequence``,
        the number given to the new event, or no row when the task does not
        match.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "id: $task_id, project_id: $project_id}) "
        "SET t.id = t.id "
        "SET t.event_sequence = coalesce(t.event_sequence, 0) + 1 "
        "WITH t, t.event_sequence AS sequence "
        f"CREATE (t)-[:{_HAS_EVENT}]->(e:{_EVENT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, task_id: t.id, sequence: sequence, "
        "kind: $kind, role: $role, tool_name: $tool_name, payload: $payload, "
        "payload_sha256: $payload_sha256, truncated: $truncated, "
        "author: $author, recorded_at: $recorded_at}) "
        "RETURN e.sequence AS sequence"
    )


def set_event_id_query() -> str:
    """Build Cypher setting the id of the event with a given sequence number.

    Returns:
        Parameterized Cypher expecting ``$task_id``, ``$sequence`` and ``$id``.
    """
    return (
        f"MATCH (e:{_EVENT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, task_id: $task_id, "
        "sequence: $sequence}) "
        "SET e.id = $id RETURN e.id AS id"
    )


def event_by_sequence_query() -> str:
    """Build Cypher finding one event of a task by its sequence number.

    The task must be visible under the scope parameters set by
    ``scope_parameters``.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$task_id``,
        ``$sequence`` and the scope parameters. Returns no row when the event
        does not exist in that project or its task is outside the scope.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "id: $task_id, project_id: $project_id})"
        f"-[:{_HAS_EVENT}]->(e:{_EVENT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, sequence: $sequence}}) "
        f"WHERE {visible_task_clause('t')} "
        "RETURN e.id AS id, e.task_id AS task_id, e.sequence AS sequence, "
        "e.kind AS kind, e.role AS role, e.tool_name AS tool_name, "
        "e.payload AS payload, e.payload_sha256 AS payload_sha256, "
        "e.truncated AS truncated, e.author AS author, "
        "e.recorded_at AS recorded_at, e.redacted_at AS redacted_at"
    )


def events_page_query() -> str:
    """Build Cypher reading one page of a task's events in sequence order.

    The task must be visible under the scope parameters set by
    ``scope_parameters``.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$task_id``,
        ``$after_sequence``, ``$limit`` and the scope parameters. Returns the
        event fields in sequence order, starting after ``$after_sequence``, or
        from the first event when it is null.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "id: $task_id, project_id: $project_id})"
        f"-[:{_HAS_EVENT}]->(e:{_EVENT} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        "WHERE ($after_sequence IS NULL OR e.sequence > $after_sequence) "
        f"AND {visible_task_clause('t')} "
        "RETURN e.id AS id, e.task_id AS task_id, e.sequence AS sequence, "
        "e.kind AS kind, e.role AS role, e.tool_name AS tool_name, "
        "e.payload AS payload, e.payload_sha256 AS payload_sha256, "
        "e.truncated AS truncated, e.author AS author, "
        "e.recorded_at AS recorded_at, e.redacted_at AS redacted_at "
        "ORDER BY e.sequence LIMIT $limit"
    )


def upsert_step_query() -> str:
    """Build Cypher creating or updating one step of a task.

    The step id is derived from the task id and step name, so the same step
    always maps to the same node.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$task_id``,
        ``$step_id``, ``$name``, ``$kind``, ``$state``,
        ``$result_event_sequence`` and ``$updated_sequence``. Returns the stored
        step fields.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "id: $task_id, project_id: $project_id}) "
        f"MERGE (s:{_STEP} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, id: $step_id}}) "
        "ON CREATE SET s.task_id = $task_id, s.name = $name "
        f"MERGE (t)-[:{_HAS_STEP}]->(s) "
        "SET s.kind = $kind, s.state = $state, "
        "s.result_event_sequence = $result_event_sequence, "
        "s.updated_sequence = $updated_sequence, "
        "s.result_basis = $result_basis, s.result_supports = $result_supports "
        "RETURN s.id AS id, s.task_id AS task_id, s.name AS name, s.kind AS kind, "
        "s.state AS state, s.result_event_sequence AS result_event_sequence, "
        "s.updated_sequence AS updated_sequence, s.result_basis AS result_basis, "
        "s.result_supports AS result_supports"
    )


def step_state_counts_query() -> str:
    """Build Cypher counting a task's steps in each state.

    The task must be visible under the scope parameters set by
    ``scope_parameters``.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$task_id`` and the
        scope parameters. Returns one row per state that has steps, with
        ``state`` and ``count``. A task outside the scope gives no rows.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "id: $task_id, project_id: $project_id})"
        f"-[:{_HAS_STEP}]->(s:{_STEP} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        f"WHERE {visible_task_clause('t')} "
        "RETURN s.state AS state, count(s) AS count"
    )


def step_page_query() -> str:
    """Build Cypher reading the first steps of a task in view order.

    The order follows ``STEP_STATE_ORDER``, then the step name. Steps that
    still need work come before completed steps. The task must be visible under
    the scope parameters set by ``scope_parameters``.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$task_id``, ``$limit``
        and the scope parameters. Returns the summary fields of each step, and
        no rows for a task outside the scope.
    """
    ranks = " ".join(
        f"WHEN '{state.value}' THEN {rank}"
        for rank, state in enumerate(STEP_STATE_ORDER)
    )
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "id: $task_id, project_id: $project_id})"
        f"-[:{_HAS_STEP}]->(s:{_STEP} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        f"WHERE {visible_task_clause('t')} "
        f"OPTIONAL MATCH (t)-[:{_HAS_EVENT}]->(e:{_EVENT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, "
        "sequence: s.result_event_sequence}) "
        "RETURN s.name AS name, s.kind AS kind, s.state AS state, "
        "s.result_event_sequence AS result_event_sequence, "
        "coalesce(s.result_basis, 'unknown') AS result_basis, "
        "coalesce(s.result_supports, '[]') AS result_supports, "
        "CASE WHEN s.state <> 'completed' THEN 'unknown' "
        "WHEN e.id IS NULL OR e.redacted_at IS NOT NULL OR e.truncated "
        "THEN 'unavailable' "
        "WHEN s.result_basis = 'independent' THEN 'reusable' "
        "WHEN coalesce(s.result_basis, 'unknown') <> 'supported' THEN 'unknown' "
        "WHEN coalesce(s.result_supports, '[]') = '[]' THEN 'unavailable' "
        "WHEN e.id IS NULL OR e.redacted_at IS NOT NULL OR e.truncated "
        "THEN 'unavailable' ELSE 'reusable' END AS result_validity "
        f"ORDER BY CASE s.state {ranks} ELSE {len(STEP_STATE_ORDER)} END, s.name "
        "LIMIT $limit"
    )


def steps_in_state_page_query() -> str:
    """Build Cypher reading one page of a task's steps in one state, by name.

    The task must be visible under the scope parameters set by
    ``scope_parameters``.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$task_id``, ``$state``,
        ``$after_name``, ``$limit`` and the scope parameters.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "id: $task_id, project_id: $project_id})"
        f"-[:{_HAS_STEP}]->(s:{_STEP} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        f"WHERE {visible_task_clause('t')} AND s.state = $state "
        "AND ($after_name IS NULL OR s.name > $after_name) "
        f"OPTIONAL MATCH (t)-[:{_HAS_EVENT}]->(e:{_EVENT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, "
        "sequence: s.result_event_sequence}) "
        "RETURN s.name AS name, s.kind AS kind, s.state AS state, "
        "s.result_event_sequence AS result_event_sequence, "
        "coalesce(s.result_basis, 'unknown') AS result_basis, "
        "coalesce(s.result_supports, '[]') AS result_supports, "
        "CASE WHEN s.state <> 'completed' THEN 'unknown' "
        "WHEN e.id IS NULL OR e.redacted_at IS NOT NULL OR e.truncated "
        "THEN 'unavailable' "
        "WHEN s.result_basis = 'independent' THEN 'reusable' "
        "WHEN coalesce(s.result_basis, 'unknown') <> 'supported' THEN 'unknown' "
        "WHEN coalesce(s.result_supports, '[]') = '[]' THEN 'unavailable' "
        "WHEN e.id IS NULL OR e.redacted_at IS NOT NULL OR e.truncated "
        "THEN 'unavailable' ELSE 'reusable' END AS result_validity "
        "ORDER BY s.name LIMIT $limit"
    )


def claim_request_query() -> str:
    """Build Cypher that claims a request id, or reads the claim it already has.

    The Request node is created by the same transaction as the write it
    guards, so a failed write leaves no claim behind. A concurrent duplicate
    blocks on the uniqueness constraint until the first transaction ends.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$request_id``, ``$id``,
        ``$operation`` and ``$payload_sha256``. Returns the stored digest,
        ``result_json`` (null when this call created the claim), the linked
        event's ``redacted_at`` (null when it is not redacted), and whether the
        linked decision has been redacted.
    """
    return (
        f"MERGE (r:{_REQUEST} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, request_id: $request_id}) "
        "ON CREATE SET r.id = $id, r.operation = $operation, "
        "r.payload_sha256 = $payload_sha256 "
        f"WITH r OPTIONAL MATCH (e:{_EVENT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, id: r.event_id}}) "
        f"OPTIONAL MATCH (d:{_DECISION} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, id: r.decision_id}}) "
        "RETURN r.payload_sha256 AS payload_sha256, r.result_json AS result_json, "
        "r.task_id AS task_id, "
        "e.redacted_at AS event_redacted_at, "
        "d.redacted_at IS NOT NULL AS decision_redacted"
    )


def store_request_result_query() -> str:
    """Build Cypher storing a serialized result and its subject ids.

    The links let redaction find replay copies of an event or decision, and let
    task deletion remove the requests that a task wrote. Each link is null when
    it does not apply to the operation.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$request_id``,
        ``$result_json``, ``$task_id``, ``$event_id`` and ``$decision_id``.
    """
    return (
        f"MATCH (r:{_REQUEST} "
        f"{{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, request_id: $request_id}) "
        "SET r.result_json = $result_json, r.task_id = $task_id, "
        "r.event_id = $event_id, r.decision_id = $decision_id "
        "RETURN count(r) AS stored"
    )


def union_task_read_keys_query() -> str:
    """Build the write that adds read keys to one task.

    The task must already carry a document list; older tasks that have no list
    are left alone. The task is locked before its list is read, so concurrent
    calls cannot overwrite each other's additions.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$task_name`` and
        ``$keys``.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: $task_name}) "
        "WHERE t.read_document_keys IS NOT NULL "
        "SET t.id = t.id "
        "WITH t "
        "UNWIND ($keys + t.read_document_keys) AS k "
        "WITH t, collect(DISTINCT k) AS keys "
        "SET t.read_document_keys = keys"
    )


def visible_task_by_id_query() -> str:
    """Build a read that reports whether one task is visible by its id.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$task_id`` and the
        scope parameters. Returns ``visible``, or no row when the task is
        absent.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "id: $task_id, project_id: $project_id}) "
        f"RETURN {visible_task_clause('t')} AS visible"
    )


def forget_task_read_keys_query() -> str:
    """Build the write that removes one task's document list.

    A task without a list shows only to a reader that selects every document.

    Returns:
        Parameterized Cypher expecting ``$project_id`` and ``$task_name``.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: $task_name}) "
        "REMOVE t.read_document_keys"
    )


def union_task_read_decision_ids_query() -> str:
    """Build the write that adds delivered decision ids to one task.

    Only tasks that already carry a decision-id list are updated. Older tasks
    are left alone and report ``stored`` as 0. The ids are deduplicated in the
    same statement. The list is locked before it is read, so concurrent writers
    merge into the latest value instead of overwriting one another.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$task_name`` and
        ``$ids``. Returns ``stored``, the number of tasks updated.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: $task_name}) "
        "WHERE t.read_decision_ids IS NOT NULL "
        "SET t.read_decision_ids = t.read_decision_ids + [] "
        "WITH t "
        "UNWIND ($ids + t.read_decision_ids) AS id "
        "WITH t, collect(DISTINCT id) AS ids "
        "SET t.read_decision_ids = ids "
        "RETURN count(t) AS stored"
    )


def support_source_read_keys_query() -> str:
    """Build the read of read keys recorded on the tasks behind cited supports.

    Cited tasks are named by task name, and cited decisions by id. Repeating the
    call with the ids returned by ``cited_decision_ids_query`` closes over
    transitive citations; a caller keeps a visited set to stop cycles.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$task_names`` and
        ``$decision_ids``. Each row holds ``keys`` and ``source``, the task name or
        decision id that it answers. A source that does not exist has no row.
    """
    task_leg = (
        "UNWIND $task_names AS task_name "
        f"MATCH (owner:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: task_name}) "
        "RETURN DISTINCT task_name AS source, owner.read_document_keys AS keys"
    )
    decision_leg = (
        "UNWIND $decision_ids AS decision_id "
        f"MATCH (owner:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        f"project_id: $project_id}})-[:{_MADE}]->"
        f"(d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, id: decision_id}}) "
        "RETURN DISTINCT decision_id AS source, owner.read_document_keys AS keys"
    )
    return f"{task_leg} UNION {decision_leg}"


def cited_decision_ids_query() -> str:
    """Build the read of decision ids cited by a set of decisions.

    Returns:
        Parameterized Cypher expecting ``$project_id`` and ``$decision_ids``.
        Each row holds ``decision_id``.
    """
    return (
        f"MATCH (d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id})"
        f"-[:{_HAS_SUPPORT}]->(s:{_SUPPORT} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        "WHERE d.id IN $decision_ids AND s.target_decision_id IS NOT NULL "
        "RETURN DISTINCT s.target_decision_id AS decision_id"
    )
