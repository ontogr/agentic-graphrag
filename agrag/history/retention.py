"""Project-scoped redaction and task deletion operations."""

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_OID, uuid5

from agrag.common.data_models.retention import RetentionErrorCode, RetentionResult
from agrag.common.data_models.scope import DocumentScope
from agrag.common.data_models.task import (
    EVENT_LABEL,
    HAS_EVENT,
    HAS_STEP,
    PROJECT_LABEL,
    REQUEST_LABEL,
    STEP_LABEL,
    TASK_LABEL,
    Event,
)
from agrag.cypher.history import (
    claim_request_query,
    history_unique_constraints,
    store_request_result_query,
    visible_task_by_id_query,
)
from agrag.cypher.retention import (
    begin_event_redaction_query,
    begin_redaction_query,
    clear_redaction_query,
    decision_redaction_query,
    delete_task_children_query,
    delete_task_decisions_query,
    delete_task_node_query,
    delete_task_requests_query,
    dependent_decisions_query,
    detach_task_decisions_query,
    event_in_project_query,
    event_supports_query,
    flag_decisions_query,
    lock_decisions_query,
    lock_task_in_project_query,
    requests_linked_query,
    rewrite_request_results_query,
    task_dependent_decisions_query,
)
from agrag.cypher.scope import scope_parameters
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.errors import GraphStoreConstraintViolationError


REDACTION_MARKER = "[REDACTED]"
_DECISION_TEXT_PROPERTIES = ("conclusion", "rationale")
_DECISION_WRITES = {
    "record_decision",
    "supersede_decision",
    "reject_decision",
    "reaffirm_decision",
}


def _result_links(operation: str, result_json: str) -> dict[str, str]:
    """Read subject ids from a result stored before request links existed."""
    result = json.loads(result_json)
    if operation == "create_task" and (task := result.get("task")) is not None:
        return {"task_id": task["id"]}
    if operation == "set_step" and (step := result.get("step")) is not None:
        return {"task_id": step["task_id"]}
    if operation == "record_event" and (event := result.get("event")) is not None:
        return {"task_id": event["task_id"], "event_id": event["id"]}
    if (
        operation in _DECISION_WRITES
        and (decision := result.get("decision")) is not None
    ):
        return {"task_id": decision["task_id"], "decision_id": decision["id"]}
    return {}


async def _replay_result_json(
    tx: GraphStoreTransaction,
    project_id: str,
    operation: str,
    claim: Mapping[str, Any],
    *,
    scope: DocumentScope | None = None,
) -> str | None:
    """Return a replay result, or None when its task is outside the scope.

    Redacted text is removed before the result is returned. The scope check
    covers both linked tasks and tasks found in older stored results.
    """
    result_json = claim["result_json"]
    links = _result_links(operation, result_json)
    task_id = claim["task_id"] or links.get("task_id")
    if task_id is not None:
        rows = await tx.execute_read(
            visible_task_by_id_query(),
            {
                "project_id": project_id,
                "task_id": task_id,
                **scope_parameters(scope),
            },
        )
        if not rows or not rows[0]["visible"]:
            return None
    if claim["event_redacted_at"] is not None or claim["decision_redacted"]:
        return redact_stored_result(
            operation, result_json, REDACTION_MARKER, claim["event_redacted_at"]
        )
    # A linked task passed the visibility read above, so it still exists.
    if claim["task_id"] is not None:
        return result_json
    if "event_id" in links:
        rows = await tx.execute_read(
            event_in_project_query(),
            {"project_id": project_id, "event_id": links["event_id"]},
        )
    elif "decision_id" in links:
        rows = await tx.execute_read(
            decision_redaction_query(),
            {"project_id": project_id, "decision_id": links["decision_id"]},
        )
    else:
        return result_json
    if rows and rows[0]["redacted_at"] is not None:
        return redact_stored_result(
            operation, result_json, REDACTION_MARKER, rows[0]["redacted_at"]
        )
    return result_json


def event_revision(event: Event) -> str:
    """Serialize an event so an approval can bind to its exact state."""
    return json.dumps(
        event.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def redact_stored_result(
    operation: str, result_json: str, marker: str, redacted_at: str | None
) -> str:
    """Remove redacted text from a serialized write result.

    Event payloads become the marker and keep the redaction time. Decision text
    and explanations become empty, while identities and hashes stay as they
    were. An operation without removable text is returned unchanged.

    Args:
        operation: The stored ``Request.operation`` of the result.
        result_json: The stored serialized result.
        marker: The replacement text for a redacted event payload.
        redacted_at: The event's redaction time, or None when no event is
            redacted.

    Returns:
        Serialized result safe to replay after redaction.
    """
    result = json.loads(result_json)
    if operation == "record_event":
        event = result.get("event")
        if event is not None:
            event["payload"] = marker
            event["redacted_at"] = redacted_at
    elif operation in _DECISION_WRITES:
        decision = result.get("decision")
        if decision is not None:
            decision["conclusion"] = ""
            decision["rationale"] = ""
            decision["assumptions"] = []
            decision["open_questions"] = []
            decision["rejection_reason"] = None
            for support in decision.get("supports", []):
                support["review_explanation"] = None
    return json.dumps(result, sort_keys=True, separators=(",", ":"))


def _request_digest(operation: str, arguments: dict[str, Any]) -> str:
    """Hash the operation and arguments in canonical JSON form."""
    body = json.dumps(
        {"operation": operation, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _request_uuid(project_id: str, request_id: str) -> str:
    """Return the stable id for a project-scoped request record."""
    identity = json.dumps(["Request", project_id, request_id])
    return str(uuid5(NAMESPACE_OID, identity))


class _RetentionRefusedError(Exception):
    """A retention validation failure that rolls back the transaction."""

    def __init__(self, error: RetentionErrorCode) -> None:
        super().__init__(error.value)
        self.error = error


class HistoryRetention:
    """Apply retention actions to conversation history in one project."""

    def __init__(self, store: GraphStore, project_id: str, agent_id: str) -> None:
        """Bind retention operations to a store, trusted project, and agent."""
        self._store = store
        self._project_id = project_id
        self._agent_id = agent_id
        self._schema_ready = False
        self._schema_lock = asyncio.Lock()

    async def redact_event(
        self,
        event_id: str,
        request_id: str | None = None,
        *,
        expected_revision: str | None = None,
    ) -> RetentionResult:
        """Replace an event body while keeping its identity and payload hash.

        The event remains in sequence and receives a ``redacted_at`` timestamp.
        A retry with the same request id replays the first result. When an
        approved revision is supplied, it is checked against the event inside
        the write transaction, so a changed event cannot be redacted under a
        stale approval.
        """
        return await self._write(
            "redact_event",
            {"event_id": event_id},
            request_id,
            lambda tx: self._redact(tx, event_id, expected_revision),
        )

    async def delete_task(
        self,
        name: str,
        include_decisions: bool = True,
        request_id: str | None = None,
        *,
        expected_task_id: str | None = None,
        expected_created_at: datetime | None = None,
    ) -> RetentionResult:
        """Delete a task and its events and steps, and optionally its decisions.

        Decisions in other tasks that cite deleted events or decisions are
        directly flagged ``needs_review``. Their ids are returned; no
        transitive review propagation or queueing is performed here. When an
        approved task id or creation time is supplied, the task is locked and
        the delete is refused unless the stored task still matches it. A task
        deleted and recreated under the same name is refused.
        """
        return await self._write(
            "delete_task",
            {"name": name, "include_decisions": include_decisions},
            request_id,
            lambda tx: self._delete_task(
                tx, name, include_decisions, expected_task_id, expected_created_at
            ),
        )

    async def _redact(
        self,
        tx: GraphStoreTransaction,
        event_id: str,
        expected_revision: str | None,
    ) -> RetentionResult:
        params = {"project_id": self._project_id, "event_id": event_id}
        rows = await tx.execute_read(event_in_project_query(), params)
        if not rows:
            raise _RetentionRefusedError(RetentionErrorCode.EVENT_NOT_FOUND)
        if expected_revision is not None:
            event = Event.model_validate(rows[0])
            if event_revision(event) != expected_revision:
                raise _RetentionRefusedError(RetentionErrorCode.REVISION_CHANGED)
        timestamp = rows[0]["redacted_at"] or datetime.now(UTC).isoformat()
        await tx.execute_write(
            begin_event_redaction_query(),
            {**params, "marker": REDACTION_MARKER, "redacted_at": timestamp},
        )

        affected: set[str] = set()
        frontier = {
            str(row["id"])
            for row in await tx.execute_read(event_supports_query(), params)
        }
        while frontier:
            decision_ids = sorted(frontier)
            # Locking each decision before its dependents are read makes a
            # citation of it wait for this redaction, so no dependent is missed.
            await tx.execute_write(
                lock_decisions_query(),
                {"project_id": self._project_id, "decision_ids": decision_ids},
            )
            affected.update(frontier)
            dependents = await tx.execute_read(
                dependent_decisions_query(),
                {**params, "decision_ids": decision_ids},
            )
            frontier = {str(row["id"]) for row in dependents} - affected
        affected_decision_ids = sorted(affected)

        # The event is marked first so new decisions cannot cite it. Blanking
        # then precedes the replay scan so earlier writes are included there.
        await tx.execute_write(
            begin_redaction_query(
                copy_set=self._store.fulltext_copy_set(
                    "d", "d", _DECISION_TEXT_PROPERTIES
                )
            ),
            {
                **params,
                "marker": REDACTION_MARKER,
                "redacted_at": timestamp,
                "decision_ids": affected_decision_ids,
            },
        )

        requests: dict[str, dict[str, str]] = {}
        links = [("event_id", event_id)]
        links.extend(
            ("decision_id", decision_id) for decision_id in affected_decision_ids
        )
        for link, value in links:
            found = await tx.execute_read(
                requests_linked_query(link),
                {"project_id": self._project_id, "value": value},
            )
            for row in found:
                if row["result_json"] is None or row["id"] is None:
                    continue
                if (
                    row["subject_id"] is None
                    and _result_links(row["operation"], row["result_json"]).get(link)
                    != value
                ):
                    continue
                requests[str(row["id"])] = {
                    "id": str(row["id"]),
                    "result_json": redact_stored_result(
                        str(row["operation"]),
                        row["result_json"],
                        REDACTION_MARKER,
                        timestamp,
                    ),
                }

        await tx.execute_write(
            rewrite_request_results_query(),
            {"project_id": self._project_id, "requests": list(requests.values())},
        )
        for decision_id in affected_decision_ids:
            await tx.execute_write(
                flag_decisions_query(),
                {"project_id": self._project_id, "decision_id": decision_id},
            )
        await tx.execute_write(
            clear_redaction_query(), {**params, "decision_ids": affected_decision_ids}
        )
        return RetentionResult(
            recorded=True, affected_decision_ids=affected_decision_ids
        )

    async def _delete_task(
        self,
        tx: GraphStoreTransaction,
        name: str,
        include_decisions: bool,
        expected_task_id: str | None,
        expected_created_at: datetime | None,
    ) -> RetentionResult:
        params = {"project_id": self._project_id, "name": name}
        task_rows = await tx.execute_write(lock_task_in_project_query(), params)
        if not task_rows:
            raise _RetentionRefusedError(RetentionErrorCode.TASK_NOT_FOUND)
        task_id = str(task_rows[0]["id"])
        created_at = datetime.fromisoformat(task_rows[0]["created_at"])
        if expected_task_id is not None and task_id != expected_task_id:
            raise _RetentionRefusedError(RetentionErrorCode.REVISION_CHANGED)
        if expected_created_at is not None and created_at != expected_created_at:
            raise _RetentionRefusedError(RetentionErrorCode.REVISION_CHANGED)
        dependent_rows = await tx.execute_read(task_dependent_decisions_query(), params)
        affected = sorted({str(row["id"]) for row in dependent_rows if row["id"]})
        for decision_id in affected:
            await tx.execute_write(
                flag_decisions_query(),
                {"project_id": self._project_id, "decision_id": decision_id},
            )
        await tx.execute_write(delete_task_children_query(), params)
        if include_decisions:
            await tx.execute_write(delete_task_decisions_query(), params)
        else:
            await tx.execute_write(detach_task_decisions_query(), params)
        await tx.execute_write(delete_task_node_query(), params)
        # Cleaning requests last leaves no window where a writer can add a
        # replay copy after the task is gone.
        requests = await tx.execute_read(
            requests_linked_query("task_id"),
            {"project_id": self._project_id, "value": task_id},
        )
        unlinked_ids = [
            row["id"]
            for row in requests
            if row["subject_id"] is None
            and _result_links(row["operation"], row["result_json"]).get("task_id")
            == task_id
        ]
        await tx.execute_write(
            delete_task_requests_query(),
            {
                "project_id": self._project_id,
                "task_id": task_id,
                "unlinked_ids": unlinked_ids,
            },
        )
        return RetentionResult(recorded=True, affected_decision_ids=affected)

    async def _write(
        self,
        operation: str,
        arguments: dict[str, Any],
        request_id: str | None,
        effect: Callable[[GraphStoreTransaction], Awaitable[RetentionResult]],
    ) -> RetentionResult:
        if request_id is not None and not 0 < len(request_id) <= 64:
            return RetentionResult(
                recorded=False, error=RetentionErrorCode.INVALID_REQUEST_ID
            )
        await self._ensure_schema()
        digest = _request_digest(operation, arguments)

        async def work(tx: GraphStoreTransaction) -> RetentionResult:
            if request_id is None:
                return await effect(tx)
            claims = await tx.execute_write(
                claim_request_query(),
                {
                    "project_id": self._project_id,
                    "request_id": request_id,
                    "id": _request_uuid(self._project_id, request_id),
                    "operation": operation,
                    "payload_sha256": digest,
                },
            )
            if claims[0]["payload_sha256"] != digest:
                raise _RetentionRefusedError(RetentionErrorCode.REQUEST_ID_REUSED)
            if claims[0]["result_json"] is not None:
                return RetentionResult.model_validate_json(claims[0]["result_json"])
            result = await effect(tx)
            await tx.execute_write(
                store_request_result_query(),
                {
                    "project_id": self._project_id,
                    "request_id": request_id,
                    "result_json": result.model_dump_json(),
                    "task_id": None,
                    "event_id": None,
                    "decision_id": None,
                },
            )
            return result

        for _ in range(3):
            try:
                return await self._store.run_in_transaction(work)
            except _RetentionRefusedError as refused:
                return RetentionResult(recorded=False, error=refused.error)
            except GraphStoreConstraintViolationError:
                continue
        return await self._store.run_in_transaction(work)

    async def _ensure_schema(self) -> None:
        if self._schema_ready:
            return
        async with self._schema_lock:
            if self._schema_ready:
                return
            await self._store.register_labels(
                [TASK_LABEL, EVENT_LABEL, STEP_LABEL, REQUEST_LABEL, PROJECT_LABEL]
            )
            await self._store.register_relation_types([HAS_EVENT, HAS_STEP])
            for label, properties in history_unique_constraints():
                await self._store.ensure_unique_constraint(
                    label=label, properties=properties
                )
            self._schema_ready = True
