"""Parameterized Cypher builders for conversation history retention."""

from agrag.common.data_models.decision import (
    DECISION_LABEL,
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
    TASK_LABEL,
)
from agrag.cypher.entities import validate_identifier


_TASK = validate_identifier(TASK_LABEL)
_EVENT = validate_identifier(EVENT_LABEL)
_STEP = validate_identifier(STEP_LABEL)
_REQUEST = validate_identifier(REQUEST_LABEL)
_DECISION = validate_identifier(DECISION_LABEL)
_SUPPORT = validate_identifier(SUPPORT_LABEL)
_HAS_EVENT = validate_identifier(HAS_EVENT)
_HAS_STEP = validate_identifier(HAS_STEP)
_HAS_SUPPORT = validate_identifier(HAS_SUPPORT)
_MADE = validate_identifier(MADE)


def event_in_project_query() -> str:
    """Find an event only through a task in the configured project.

    The returned properties are the full event record, so a caller can bind an
    approval to the state it previewed.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        f"project_id: $project_id}})-[:{_HAS_EVENT}]->"
        f"(e:{_EVENT} {{{HISTORY_RECORD_PROPERTY}: true, id: $event_id}}) "
        "RETURN e.id AS id, e.task_id AS task_id, e.sequence AS sequence, "
        "e.kind AS kind, e.role AS role, e.tool_name AS tool_name, "
        "e.payload AS payload, "
        "e.payload_sha256 AS payload_sha256, e.truncated AS truncated, "
        "e.author AS author, e.recorded_at AS recorded_at, e.redacted_at AS redacted_at"
    )


def event_supports_query() -> str:
    """List project decisions that cite an event support."""
    return (
        f"MATCH (d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id})"
        f"-[:{_HAS_SUPPORT}]->(s:{_SUPPORT} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        "WHERE s.kind = 'event' AND s.event_id = $event_id "
        "RETURN DISTINCT d.id AS id"
    )


def begin_event_redaction_query() -> str:
    """Mark an event redacted before its decision dependents are collected.

    Setting the timestamp first makes event support checks refuse new decisions
    that cite the event, so a decision written during redaction is included in
    the dependents collected afterwards.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$event_id``,
        ``$marker`` and ``$redacted_at``.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        f"project_id: $project_id}})-[:{_HAS_EVENT}]->"
        f"(e:{_EVENT} {{{HISTORY_RECORD_PROPERTY}: true, id: $event_id}}) "
        "SET e.payload = $marker, "
        "e.redacted_at = coalesce(e.redacted_at, $redacted_at), "
        "e.redaction_pending = true RETURN e.id AS id"
    )


def begin_redaction_query(*, copy_set: str = "") -> str:
    """Mark an event redaction, clear its decisions and flag them for review.

    The event payload, decision text, review state and decision markers change
    in one statement, so a partial statement cannot leave readable source text
    behind or a blanked decision that still reads as clear.

    Args:
        copy_set: Extra ``SET`` clauses for the decision's full-text copies,
            from ``GraphStore.fulltext_copy_set``. Empty by default.

    Returns:
        Parameterized Cypher expecting ``$project_id``, ``$event_id``,
        ``$decision_ids``, ``$marker`` and ``$redacted_at``.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        f"project_id: $project_id}})-[:{_HAS_EVENT}]->"
        f"(e:{_EVENT} {{{HISTORY_RECORD_PROPERTY}: true, id: $event_id}}) "
        "SET e.payload = $marker, "
        "e.redacted_at = coalesce(e.redacted_at, $redacted_at), "
        "e.redaction_pending = true "
        f"WITH e MATCH (d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id}) "
        "WHERE d.id IN $decision_ids "
        "SET d.conclusion = '', d.rationale = '', d.assumptions = [], "
        "d.open_questions = [], d.supersession_reason = null, "
        "d.rejection_reason = null, d.redaction_pending = true, "
        "d.redacted_at = coalesce(d.redacted_at, $redacted_at), "
        "d.review_state = 'needs_review', d.review_reason = 'source_removed', "
        "d.review_pending = true "
        f"{copy_set + ' ' if copy_set else ''}"
        "WITH e, collect(d) AS decisions "
        "UNWIND decisions AS item "
        f"OPTIONAL MATCH (item)-[:{_HAS_SUPPORT}]->"
        f"(s:{_SUPPORT} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        "SET s.review_explanation = null "
        "RETURN size(decisions) AS blanked"
    )


def rewrite_request_results_query() -> str:
    """Replace replay copies of redacted writes in one statement.

    Returns:
        Parameterized Cypher expecting ``$project_id`` and ``$requests``, a
        list of maps holding ``id`` and the rewritten ``result_json``.
    """
    return (
        "UNWIND $requests AS request "
        f"MATCH (r:{_REQUEST} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, id: request.id}) "
        "SET r.result_json = request.result_json "
        "RETURN count(r) AS rewritten"
    )


def clear_redaction_query() -> str:
    """Clear the in-progress markers after the replay copies are rewritten."""
    return (
        f"MATCH (e:{_EVENT} {{{HISTORY_RECORD_PROPERTY}: true, "
        "id: $event_id}) SET e.redaction_pending = null "
        f"WITH e MATCH (d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id}) "
        "WHERE d.id IN $decision_ids "
        "SET d.redaction_pending = null "
        "RETURN count(d) AS cleared"
    )


def lock_decisions_query() -> str:
    """Take the write lock on decisions before their dependents are read.

    Returns:
        Parameterized Cypher expecting ``$project_id`` and ``$decision_ids``.
    """
    return (
        f"MATCH (d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id}) "
        "WHERE d.id IN $decision_ids "
        "SET d.id = d.id RETURN count(d) AS locked"
    )


def dependent_decisions_query() -> str:
    """List decisions that cite one of the given decisions as a support."""
    return (
        f"MATCH (d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id})"
        f"-[:{_HAS_SUPPORT}]->(s:{_SUPPORT} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        "WHERE s.kind = 'decision' AND s.target_decision_id IN $decision_ids "
        "RETURN DISTINCT d.id AS id"
    )


def requests_linked_query(link: str) -> str:
    """Find request records linked to a redacted event or decision.

    Args:
        link: The property that holds the subject id.

    Returns:
        Parameterized Cypher expecting ``$project_id`` and ``$value``.
    """
    safe = validate_identifier(link)
    return (
        f"MATCH (r:{_REQUEST} {{{HISTORY_RECORD_PROPERTY}: true, "
        f"project_id: $project_id}}) WHERE r.{safe} = $value "
        f"OR (r.{safe} IS NULL AND r.result_json CONTAINS $value) "
        "RETURN r.id AS id, r.operation AS operation, "
        f"r.result_json AS result_json, r.{safe} AS subject_id"
    )


def decision_redaction_query() -> str:
    """Find the redaction timestamp for a decision in this project."""
    return (
        f"MATCH (d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, id: $decision_id}) "
        "RETURN d.redacted_at AS redacted_at"
    )


def lock_task_in_project_query() -> str:
    """Lock a task by name and return its stored id and creation time.

    The no-op SET takes the task node's write lock until the transaction ends.
    A concurrent delete or recreate of the task then waits instead of changing
    the identity that was just checked.

    Returns:
        Parameterized Cypher expecting ``$project_id`` and ``$name``. Returns
        ``id`` and ``created_at`` for the task, or no row when it is absent.
    """
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: $name}) "
        "SET t.id = t.id RETURN t.id AS id, t.created_at AS created_at"
    )


def task_dependent_decisions_query() -> str:
    """List project decision roots that cite task events or its decisions."""
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: $name}) "
        f"OPTIONAL MATCH (t)-[:{_HAS_EVENT}]->(e:{_EVENT} "
        f"{{{HISTORY_RECORD_PROPERTY}: true}}) "
        "WITH t, collect(DISTINCT e.id) AS event_ids "
        f"OPTIONAL MATCH (t)-[:{_MADE}]->"
        f"(owned:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        "WITH t, event_ids, collect(DISTINCT owned.id) AS decision_ids "
        f"MATCH (source:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        f"project_id: $project_id}})-[:{_MADE}]->"
        f"(d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true}})"
        f"-[:{_HAS_SUPPORT}]->(s:{_SUPPORT} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        "WHERE (s.kind = 'event' AND s.event_id IN event_ids) "
        "OR (s.kind = 'decision' AND s.target_decision_id IN decision_ids) "
        "RETURN DISTINCT d.id AS id"
    )


def flag_decisions_query() -> str:
    """Flag only explicitly matched same-project decisions for review."""
    return (
        f"MATCH (d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, id: $decision_id}) "
        "SET d.review_state = 'needs_review', d.review_reason = 'source_removed', "
        "d.review_pending = true "
        "WITH d "
        f"MATCH (p:{PROJECT_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id}) "
        "SET p.review_incomplete = true, "
        "p.review_epoch = coalesce(p.review_epoch, 0) + 1 "
        "RETURN d.id AS id"
    )


def delete_task_children_query() -> str:
    """Delete a task's events and steps, retaining the task node."""
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: $name}) "
        f"OPTIONAL MATCH (t)-[:{_HAS_EVENT}|{_HAS_STEP}]->"
        f"(child {{{HISTORY_RECORD_PROPERTY}: true}}) "
        "WITH collect(child) AS children "
        "FOREACH (child IN children | DETACH DELETE child) "
        "RETURN size(children) AS deleted"
    )


def delete_task_decisions_query() -> str:
    """Delete all decisions and supports owned by one project task."""
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: $name})"
        f"-[:{_MADE}]->(d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        f"OPTIONAL MATCH (d)-[:{_HAS_SUPPORT}]->"
        f"(s:{_SUPPORT} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        "WITH collect(s) + collect(d) AS items "
        "FOREACH (item IN items | DETACH DELETE item) "
        "RETURN size(items) AS deleted"
    )


def detach_task_decisions_query() -> str:
    """Preserve decisions when deleting their task container."""
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: $name})"
        f"-[r:{_MADE}]->(d:{_DECISION} {{{HISTORY_RECORD_PROPERTY}: true}}) "
        "SET d.project_id = $project_id DELETE r RETURN count(r) AS detached"
    )


def delete_task_requests_query() -> str:
    """Delete the replay records written by one task."""
    return (
        f"MATCH (r:{_REQUEST} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id}) "
        "WHERE r.task_id = $task_id OR r.id IN $unlinked_ids "
        "DETACH DELETE r RETURN count(r) AS deleted"
    )


def delete_task_node_query() -> str:
    """Delete one task after its retained children have been handled."""
    return (
        f"MATCH (t:{_TASK} {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: $project_id, name: $name}) "
        "DETACH DELETE t RETURN count(t) AS deleted"
    )
