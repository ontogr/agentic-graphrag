"""Conversation history with raw events and steps, scoped to one project.

``ConversationHistory`` writes named tasks, appends raw events and sets steps in
the graph store. Event sequence allocation and event creation share a write
callback. FalkorDB can retain earlier statements when a later statement fails,
so a failed multi-statement write may leave partial state. The project and the
author come from the constructor, never from a method argument. Nothing here
calls a model or an embedder.
"""

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, NamedTuple, TypeVar
from uuid import NAMESPACE_OID, UUID, uuid5

from agrag.common.data_models.decision import (
    ConflictGroup,
    Decision,
    DecisionSupport,
    DecisionSupportInput,
    DocumentSupport,
    EventSupport,
    Support,
    SupportInput,
)
from agrag.common.data_models.evidence import FetchOutcome
from agrag.common.data_models.scope import DocumentScope, parse_document_scope
from agrag.common.data_models.task import (
    EVENT_LABEL,
    HAS_EVENT,
    HAS_STEP,
    PROJECT_LABEL,
    REQUEST_LABEL,
    STEP_LABEL,
    STEP_STATE_ORDER,
    TASK_LABEL,
    CreateTaskResult,
    Event,
    EventKind,
    EventLookup,
    EventPage,
    RecordEventResult,
    SetStepResult,
    Step,
    StepKind,
    StepPage,
    StepResultBasis,
    StepResultValidity,
    StepState,
    StepSummary,
    Task,
    TaskLookup,
    TaskState,
    TaskView,
)
from agrag.common.data_models.write_result import WriteErrorCode, WriteResult
from agrag.cypher.decision_review import current_document_query, support_event_query
from agrag.cypher.history import (
    append_event_query,
    claim_request_query,
    create_task_query,
    event_by_sequence_query,
    events_page_query,
    find_task_query,
    history_unique_constraints,
    set_event_id_query,
    step_page_query,
    step_state_counts_query,
    steps_in_state_page_query,
    store_request_result_query,
    task_conflict_decisions_query,
    task_conflict_keys_query,
    task_decision_count_query,
    task_decision_page_query,
    task_review_decisions_query,
    union_task_read_decision_ids_query,
    union_task_read_keys_query,
    upsert_step_query,
    visible_task_by_id_query,
)
from agrag.cypher.scope import scope_parameters
from agrag.decisions import (
    DecisionTraces,
    _add_source_provenance,
    _decision_from_row,
    _read_source_keys,
)
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.errors import GraphStoreConstraintViolationError
from agrag.history.retention import _replay_result_json


MAX_PAYLOAD_CHARACTERS = 32_000
MAX_REQUEST_ID_LENGTH = 64
STEP_VIEW_LIMIT = 50
STEP_PAGE_LIMIT = 200
EVENT_PAGE_LIMIT = 200
_WRITE_ATTEMPTS = 3

_ResultT = TypeVar("_ResultT", bound=WriteResult)
_Reader = GraphStore | GraphStoreTransaction


class BoundedPayload(NamedTuple):
    """An event payload cut to the storage limit.

    Attributes:
        payload: The stored text, at most ``MAX_PAYLOAD_CHARACTERS`` long.
        truncated: Whether the stored text is shorter than the full text.
        payload_sha256: SHA-256 of the full text, encoded as UTF-8.
    """

    payload: str
    truncated: bool
    payload_sha256: str


class _WriteRefusedError(Exception):
    """Stops a write before it is recorded so its transaction rolls back."""

    def __init__(self, code: WriteErrorCode) -> None:
        """Remember the error code to return to the caller.

        Args:
            code: The fixed error code of the refusal.
        """
        super().__init__(code.value)
        self.code = code


def bound_payload(text: str) -> BoundedPayload:
    """Cut an event payload to the storage limit and hash the full text.

    Args:
        text: The full payload.

    Returns:
        The stored text, whether it was cut, and the hash of the full text.
    """
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    if len(text) <= MAX_PAYLOAD_CHARACTERS:
        return BoundedPayload(text, False, digest)
    return BoundedPayload(text[:MAX_PAYLOAD_CHARACTERS], True, digest)


def build_task_view(
    *,
    task_name: str,
    goal: str,
    state: TaskState,
    last_event_sequence: int,
    step_counts: Mapping[StepState, int],
    steps: Sequence[StepSummary],
    decisions: Sequence[Decision] = (),
    decision_count: int | None = None,
    review_decisions: Sequence[Decision] = (),
    conflicts: Sequence[ConflictGroup] = (),
    conflicts_truncated: bool = False,
) -> TaskView:
    """Assemble a resume view from a task's counts and step summaries.

    The steps are sorted by ``STEP_STATE_ORDER`` and then by name, and the
    first ``STEP_VIEW_LIMIT`` of them are shown. Counts come from the caller
    and include steps that are not shown.

    Args:
        task_name: The task name.
        goal: The task goal.
        state: The task state.
        last_event_sequence: The sequence number of the last event, or 0.
        step_counts: The number of steps in each state. Missing states count
            as zero.
        steps: Step summaries to choose from. The list may be longer than the
            cap, or cover only part of the task.
        decisions: Active decisions to include in the bounded resume view.
        decision_count: Total active decisions before applying the view cap.
        review_decisions: Active decisions that need review.
        conflicts: Cross-task conflicts touching this task.
        conflicts_truncated: Whether more than ten conflicts match.

    Returns:
        The view. ``steps_truncated`` is true when the counts exceed the
        number of shown steps.
    """
    rank = {state: index for index, state in enumerate(STEP_STATE_ORDER)}
    shown = sorted(steps, key=lambda step: (rank[step.state], step.name))
    shown = shown[:STEP_VIEW_LIMIT]
    grouped: dict[StepState, list[StepSummary]] = {
        state: [] for state in STEP_STATE_ORDER
    }
    for step in shown:
        grouped[step.state].append(step)
    counts = {state: step_counts.get(state, 0) for state in STEP_STATE_ORDER}
    return TaskView(
        task_name=task_name,
        goal=goal,
        state=state,
        last_event_sequence=last_event_sequence,
        steps=grouped,
        step_counts=counts,
        steps_truncated=sum(counts.values()) > len(shown),
        decisions=list(decisions[:20]),
        decision_count=decision_count if decision_count is not None else len(decisions),
        decisions_truncated=(decision_count or len(decisions)) > 20,
        review_decisions=list(review_decisions[:20]),
        conflicts=list(conflicts[:10]),
        conflicts_truncated=conflicts_truncated or len(conflicts) > 10,
    )


def _uuid(*parts: str | int | UUID) -> UUID:
    """Derive a stable UUID from a list of parts, as the structure keys do."""
    return uuid5(NAMESPACE_OID, json.dumps([str(part) for part in parts]))


def _outcome_keys(outcomes: Sequence[FetchOutcome]) -> list[str]:
    """Return the document keys of readable fetch outcomes."""
    return [key for outcome in outcomes if (key := outcome.document_key)]


def _digest(operation: str, arguments: Mapping[str, Any]) -> str:
    """Hash an operation name with its arguments in canonical JSON form."""
    body = json.dumps(
        {"operation": operation, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


async def _find_task_row(
    reader: _Reader,
    project_id: str,
    name: str,
    *,
    scope: DocumentScope | None = None,
) -> dict[str, Any] | None:
    """Read the row of one task by name, including its scope visibility."""
    rows = await reader.execute_read(
        find_task_query(),
        {"project_id": project_id, "name": name, **scope_parameters(scope)},
    )
    return rows[0] if rows else None


async def _find_task(
    reader: _Reader,
    project_id: str,
    name: str,
    *,
    scope: DocumentScope | None = None,
    visible_only: bool = True,
) -> Task | None:
    """Read one task of a project by name, or return None when it is absent.

    A reader skips a task hidden by the scope. A writer asks for the row without
    that filter so a hidden task still blocks a duplicate name.
    """
    row = await _find_task_row(reader, project_id, name, scope=scope)
    if row is None or (visible_only and not row["visible"]):
        return None
    return Task.model_validate(row)


class ConversationHistory:
    """Durable task state for one project, written on behalf of one agent.

    Operations take the project and author from this constructor. Each write
    takes an optional ``request_id``. A repeated write with the same id and
    arguments returns the stored result, and the same id with other arguments
    returns ``request_id_reused``.

    """

    def __init__(
        self,
        store: GraphStore,
        *,
        project_id: str,
        agent_id: str,
        scope: frozenset[str] | None = None,
    ) -> None:
        """Bind the store to one project and one agent.

        Args:
            store: The graph store that holds conversation history.
            project_id: The project every operation is scoped to. Use a value
                from trusted configuration.
            agent_id: The author recorded on tasks and events.
            scope: Document scope for reads and writes. None allows every
                task, which keeps direct Python callers working.
        """
        self._store = store
        self._project_id = project_id
        self._agent_id = agent_id
        self._scope_keys = scope
        self._scope = parse_document_scope(scope) if scope is not None else None
        self._schema_ready = False
        self._schema_lock = asyncio.Lock()

    async def create_task(
        self,
        task_name: str,
        goal: str,
        *,
        request_id: str | None = None,
        read_document_keys: Sequence[str] = (),
        read_decision_ids: Sequence[str] = (),
        read_task_names: Sequence[str] = (),
        read_documents_unknown: bool = False,
    ) -> CreateTaskResult:
        """Create a task, or return the existing task of that name.

        The reads are kept only when the task is created. An existing task keeps
        the reads it has.

        Args:
            task_name: The task name, unique within the project.
            goal: The goal. An existing task of the same name must have the
                same goal.
            request_id: Optional id of at most 64 characters for a safe retry.
            read_document_keys: Keys of the documents the caller read before the
                task existed. They are stored with the new task.
            read_decision_ids: Ids of the decisions the caller read before the
                task existed. They are stored with the new task.
            read_task_names: Names of the tasks the caller read before the task
                existed. The documents behind them are stored with the new task.
            read_documents_unknown: Whether the caller read content whose
                documents are not known. The new task then has no document list.

        Returns:
            The task when recorded. Otherwise ``task_exists`` when the name is
            taken by a task with another goal.
        """
        arguments = {"task_name": task_name, "goal": goal}
        return await self._write(
            operation="create_task",
            arguments=arguments,
            request_id=request_id,
            result_type=CreateTaskResult,
            effect=lambda tx: self._create_task_effect(
                tx,
                task_name,
                goal,
                read_document_keys=read_document_keys,
                read_decision_ids=read_decision_ids,
                read_task_names=read_task_names,
                read_documents_unknown=read_documents_unknown,
            ),
        )

    async def record_event(
        self,
        task_name: str,
        kind: EventKind,
        *,
        role: str | None = None,
        tool_name: str | None = None,
        payload: str,
        read_document_keys: Sequence[str] = (),
        request_id: str | None = None,
    ) -> RecordEventResult:
        """Append one raw event to a task.

        The payload is cut to ``MAX_PAYLOAD_CHARACTERS`` when longer, and the
        event records the hash of the full text. No model is called.

        Args:
            task_name: The task the event belongs to.
            kind: The kind of event.
            role: The speaker role for a message, or None.
            tool_name: The tool or source name for a tool event, or None.
            payload: The event text.
            read_document_keys: Document keys the caller read to produce this
                event. They are persisted on the task for scope checks.
            request_id: Optional id of at most 64 characters for a safe retry.

        Returns:
            The event when recorded. Otherwise ``task_not_found``.
        """
        bounded = bound_payload(payload)
        arguments = {
            "task_name": task_name,
            "kind": kind.value,
            "role": role,
            "tool_name": tool_name,
            "payload_sha256": bounded.payload_sha256,
        }
        return await self._write(
            operation="record_event",
            arguments=arguments,
            request_id=request_id,
            result_type=RecordEventResult,
            task_name=task_name,
            read_document_keys=read_document_keys,
            effect=lambda tx: self._append_event_effect(
                tx,
                task_name=task_name,
                kind=kind,
                role=role,
                tool_name=tool_name,
                bounded=bounded,
            ),
        )

    async def record_document_reads(
        self, task_name: str, read_document_keys: Sequence[str]
    ) -> bool:
        """Persist document keys delivered to a task without writing an event.

        This is the attribution seam used by serving layers that tag a read
        with a task identity. A task hidden by the scope is not attributed.

        Args:
            task_name: The task the read contributed to.
            read_document_keys: Keys of the documents whose text was delivered.

        Returns:
            True when the keys were recorded, False for a missing or hidden
            task.
        """
        if not read_document_keys:
            return False
        task = await _find_task(
            self._store, self._project_id, task_name, scope=self._scope
        )
        if task is None:
            return False
        await self._ensure_schema()

        async def work(tx: GraphStoreTransaction) -> bool:
            await tx.execute_write(
                union_task_read_keys_query(),
                {
                    "project_id": self._project_id,
                    "task_name": task_name,
                    "keys": sorted(set(read_document_keys)),
                },
            )
            return True

        return bool(await self._store.run_in_transaction(work))

    async def record_decision_reads(
        self, task_name: str, decision_ids: Sequence[str]
    ) -> bool:
        """Persist decision ids delivered to a task without writing an event.

        A task hidden by the scope is not attributed. This keeps reads on
        record when the agent run that received them fails later.

        Args:
            task_name: The task the decision content contributed to.
            decision_ids: Ids of the decisions whose content was delivered.

        Returns:
            True when the ids were recorded. False for a missing or hidden task,
            and for a task created before decision reads were tracked, which
            keeps no id list.
        """
        if not decision_ids:
            return False
        task = await _find_task(
            self._store, self._project_id, task_name, scope=self._scope
        )
        if task is None:
            return False
        await self._ensure_schema()

        async def work(tx: GraphStoreTransaction) -> bool:
            rows = await tx.execute_write(
                union_task_read_decision_ids_query(),
                {
                    "project_id": self._project_id,
                    "task_name": task_name,
                    "ids": sorted(set(decision_ids)),
                },
            )
            return bool(rows and rows[0]["stored"])

        return bool(await self._store.run_in_transaction(work))

    async def record_source_reads(
        self,
        task_name: str,
        supports: Sequence[SupportInput],
        *,
        read_task_names: Sequence[str] = (),
        read_documents_unknown: bool = False,
    ) -> bool:
        """Persist the documents behind history content delivered to a task.

        The task inherits the documents that the source events, decisions and
        tasks rest on, so copied text stays within their scope. A source without
        a document list makes this task's list unknown.

        Args:
            task_name: The task that received the content.
            supports: The events or decisions whose content was delivered.
            read_task_names: Names of the tasks whose content was delivered.
            read_documents_unknown: Whether content was delivered whose documents
                are not known. The task's list then becomes unknown.

        Returns:
            True when the documents were recorded. False for a missing or hidden
            task, and when a source no longer exists, so its content must not be
            delivered.
        """
        if not supports and not read_task_names and not read_documents_unknown:
            return False
        task = await _find_task(
            self._store, self._project_id, task_name, scope=self._scope
        )
        if task is None:
            return False
        await self._ensure_schema()

        async def work(tx: GraphStoreTransaction) -> bool:
            missing = await _add_source_provenance(
                tx,
                project_id=self._project_id,
                task_name=task_name,
                supports=supports,
                task_names=read_task_names,
                read_keys=set(),
                unknown=read_documents_unknown,
            )
            return not missing

        return bool(await self._store.run_in_transaction(work))

    async def read_source_documents(
        self, *, task_names: Sequence[str] = (), decision_ids: Sequence[str] = ()
    ) -> tuple[set[str] | None, bool]:
        """Read the documents behind history content that is about to be delivered.

        A caller that records its reads later keeps these documents, so they are
        known after a source task is deleted.

        Args:
            task_names: Names of the tasks whose content is delivered.
            decision_ids: Ids of the decisions whose content is delivered.

        Returns:
            The document keys, or None when they are not known, and whether one
            of the named tasks or decisions no longer exists.
        """
        return await _read_source_keys(
            self._store,
            project_id=self._project_id,
            task_names=task_names,
            decision_ids=decision_ids,
        )

    async def set_step(
        self,
        task_name: str,
        name: str,
        state: StepState,
        *,
        kind: StepKind = StepKind.OTHER,
        result_event_sequence: int | None = None,
        result_basis: StepResultBasis = StepResultBasis.UNKNOWN,
        supports: Sequence[SupportInput] = (),
        fetched_evidence: Sequence[FetchOutcome] = (),
        request_id: str | None = None,
    ) -> SetStepResult:
        """Create or update a step of a task.

        Args:
            task_name: The task the step belongs to.
            name: The step name, unique within the task.
            state: The new state. Use ``unknown`` when the outcome is not known.
            kind: The broad category of the step.
            result_event_sequence: The sequence number of the event that holds
                the result, or None.
            result_basis: Whether the result is independent, supported, or
                unknown. Supported results are reusable only while available.
            supports: Explicit source references for a supported result.
            fetched_evidence: Current fetch outcomes for document references.
            request_id: Optional id of at most 64 characters for a safe retry.

        Returns:
            The step when recorded. A completed step without a result event
            gives ``result_required``. Otherwise ``task_not_found`` or
            ``event_not_found`` when ``result_event_sequence`` names no event.
        """
        arguments = {
            "task_name": task_name,
            "name": name,
            "state": state.value,
            "kind": kind.value,
            "result_event_sequence": result_event_sequence,
            "result_basis": result_basis.value,
            "supports": [item.model_dump(mode="json") for item in supports],
            "fetched_evidence": [
                item.model_dump(mode="json") for item in fetched_evidence
            ],
        }
        return await self._write(
            operation="set_step",
            arguments=arguments,
            request_id=request_id,
            result_type=SetStepResult,
            task_name=task_name,
            read_document_keys=_outcome_keys(fetched_evidence),
            effect=lambda tx: self._set_step_effect(
                tx,
                task_name=task_name,
                name=name,
                state=state,
                kind=kind,
                result_event_sequence=result_event_sequence,
                result_basis=result_basis,
                supports=supports,
                fetched_evidence=fetched_evidence,
            ),
        )

    async def get_task(self, task_name: str) -> TaskLookup:
        """Read the bounded resume view of a task.

        The view has the goal, state, last event sequence number and the first
        steps in view order, with counts for every state. It has no event
        bodies.

        Args:
            task_name: The task name.

        Returns:
            The view when the task exists in this project and is visible under
            the scope when the view is read. Otherwise ``found`` is false.
        """
        task = await _find_task(
            self._store, self._project_id, task_name, scope=self._scope
        )
        if task is None:
            return TaskLookup(found=False)
        params = {"project_id": self._project_id, "task_id": str(task.id)}
        count_rows = await self._store.execute_read(
            step_state_counts_query(), {**params, **scope_parameters(self._scope)}
        )
        counts = {StepState(row["state"]): int(row["count"]) for row in count_rows}
        page_rows = await self._store.execute_read(
            step_page_query(),
            {**params, "limit": STEP_VIEW_LIMIT, **scope_parameters(self._scope)},
        )
        steps = [
            StepSummary.model_validate(
                {**row, "result_supports": json.loads(row["result_supports"])}
            )
            for row in page_rows
        ]
        steps = [await self._validate_step_result(step) for step in steps]
        scoped = {**params, **scope_parameters(self._scope)}
        decision_rows = await self._store.execute_read(
            task_decision_page_query(), {**scoped, "limit": 21}
        )
        decisions = [_decision_from_row(row) for row in decision_rows[:20]]
        decision_count_rows = await self._store.execute_read(
            task_decision_count_query(), scoped
        )
        review_rows = await self._store.execute_read(
            task_review_decisions_query(), {**scoped, "limit": 21}
        )
        review_decisions = [_decision_from_row(row) for row in review_rows[:20]]
        conflict_keys = await self._store.execute_read(
            task_conflict_keys_query(), {**scoped, "limit": 11}
        )
        keys = [row["choice_key"] for row in conflict_keys[:10]]
        conflict_rows = (
            await self._store.execute_read(
                task_conflict_decisions_query(),
                {
                    "project_id": self._project_id,
                    "choice_keys": keys,
                    "limit": 101,
                    **scope_parameters(self._scope),
                },
            )
            if keys
            else []
        )
        decisions_by_key: dict[str, list[Decision]] = {}
        for row in conflict_rows[:100]:
            decision = _decision_from_row(row)
            decisions_by_key.setdefault(decision.choice_key, []).append(decision)
        conflicts = [
            ConflictGroup(
                choice_key=key,
                decisions=decisions_by_key.get(key, [])[:10],
                truncated=len(decisions_by_key.get(key, [])) > 10,
            )
            for key in keys
        ]
        task = await _find_task(
            self._store, self._project_id, task_name, scope=self._scope
        )
        if task is None:
            return TaskLookup(found=False)
        view = build_task_view(
            task_name=task.name,
            goal=task.goal,
            state=task.state,
            last_event_sequence=task.event_sequence,
            step_counts=counts,
            steps=steps,
            decisions=decisions,
            decision_count=int(decision_count_rows[0]["count"]),
            review_decisions=review_decisions,
            conflicts=conflicts,
            conflicts_truncated=len(conflict_keys) > 10,
        )
        return TaskLookup(
            found=True, view=view, task_id=str(task.id), created_at=task.created_at
        )

    async def list_steps(
        self,
        task_name: str,
        state: StepState,
        *,
        after_name: str | None = None,
        limit: int = 50,
    ) -> StepPage:
        """Read one bounded page of steps, with a name cursor for continuation."""
        task = await _find_task(
            self._store, self._project_id, task_name, scope=self._scope
        )
        if task is None:
            return StepPage()
        size = max(1, min(limit, STEP_PAGE_LIMIT))
        rows = await self._store.execute_read(
            steps_in_state_page_query(),
            {
                "project_id": self._project_id,
                "task_id": str(task.id),
                "state": state.value,
                "after_name": after_name,
                "limit": size + 1,
                **scope_parameters(self._scope),
            },
        )
        steps = [
            StepSummary.model_validate(
                {**row, "result_supports": json.loads(row["result_supports"])}
            )
            for row in rows[:size]
        ]
        steps = [await self._validate_step_result(step) for step in steps]
        truncated = len(rows) > size
        return StepPage(
            steps=steps,
            truncated=truncated,
            next_after_name=steps[-1].name if truncated else None,
        )

    async def _validate_step_result(self, step: StepSummary) -> StepSummary:
        """Check the saved support identities before exposing a reusable result.

        A support outside the scope is removed, and the result is unavailable, so
        the reader learns neither its task name nor its state.
        """
        visible_supports = [
            support
            for support in step.result_supports
            if await self._support_is_visible(support)
        ]
        if len(visible_supports) != len(step.result_supports):
            return step.model_copy(
                update={
                    "result_supports": visible_supports,
                    "result_validity": StepResultValidity.UNAVAILABLE,
                }
            )
        if step.result_validity is not StepResultValidity.REUSABLE:
            return step
        validity = StepResultValidity.REUSABLE
        for support in step.result_supports:
            if isinstance(support, DocumentSupport):
                rows = await self._store.execute_read(
                    current_document_query(), {"id": str(support.document_node_id)}
                )
                if not rows or not rows[0]["live"]:
                    validity = StepResultValidity.UNAVAILABLE
                elif (
                    rows[0]["activation_sequence"]
                    != support.recorded_activation_sequence
                    or rows[0]["hash"] != support.content_hash
                ):
                    validity = StepResultValidity.NEEDS_REVIEW
            elif isinstance(support, EventSupport):
                rows = await self._store.execute_read(
                    support_event_query(),
                    {
                        "project_id": self._project_id,
                        "task_name": support.task_name,
                        "sequence": support.sequence,
                    },
                )
                if not rows or rows[0]["redacted_at"] or rows[0]["truncated"]:
                    validity = StepResultValidity.UNAVAILABLE
            elif isinstance(support, DecisionSupport):
                parent = await DecisionTraces(
                    self._store, project_id=self._project_id, agent_id=self._agent_id
                ).get_decision(support.decision_id)
                if not parent.found or parent.decision is None:
                    validity = StepResultValidity.UNAVAILABLE
                elif (
                    parent.decision.state.value != "active"
                    or parent.decision.review_state.value != "clear"
                ):
                    validity = StepResultValidity.NEEDS_REVIEW
            if validity is not StepResultValidity.REUSABLE:
                break
        return step.model_copy(update={"result_validity": validity})

    async def _support_is_visible(self, support: Support) -> bool:
        """Return whether the scope lets this reader see a saved support's source."""
        scope = self._scope
        if scope is None or scope.all_documents:
            return True
        if isinstance(support, DocumentSupport):
            return support.document_key in scope.keys or any(
                support.document_key.startswith(prefix) for prefix in scope.prefixes
            )
        if isinstance(support, EventSupport):
            row = await _find_task_row(
                self._store, self._project_id, support.task_name, scope=scope
            )
            return row is not None and bool(row["visible"])
        if isinstance(support, DecisionSupport):
            parent = await DecisionTraces(
                self._store,
                project_id=self._project_id,
                agent_id=self._agent_id,
                scope=self._scope_keys,
            ).get_decision(support.decision_id)
            return parent.found
        return True

    async def list_events(
        self, task_name: str, *, after_sequence: int | None = None, limit: int = 50
    ) -> EventPage:
        """Read events of a task in sequence order, one page at a time.

        Args:
            task_name: The task name.
            after_sequence: Return events with a larger sequence number than this,
                or the first page when None.
            limit: Maximum events in the page, between 1 and 200.

        Returns:
            The page. When the task is absent or hidden by the scope, ``found``
            is false and the page is empty.
        """
        task = await _find_task(
            self._store, self._project_id, task_name, scope=self._scope
        )
        if task is None:
            return EventPage(found=False, events=[], truncated=False)
        size = max(1, min(limit, EVENT_PAGE_LIMIT))
        rows = await self._store.execute_read(
            events_page_query(),
            {
                "project_id": self._project_id,
                "task_id": str(task.id),
                "after_sequence": after_sequence,
                "limit": size + 1,
                **scope_parameters(self._scope),
            },
        )
        events = [Event.model_validate(row) for row in rows[:size]]
        if not events:
            visibility_rows = await self._store.execute_read(
                visible_task_by_id_query(),
                {
                    "project_id": self._project_id,
                    "task_id": str(task.id),
                    **scope_parameters(self._scope),
                },
            )
            if not visibility_rows or not visibility_rows[0]["visible"]:
                return EventPage(found=False, events=[], truncated=False)
        truncated = len(rows) > size
        return EventPage(
            found=True,
            events=events,
            truncated=truncated,
            next_after_sequence=events[-1].sequence if truncated else None,
        )

    async def fetch_event(self, task_name: str, sequence: int) -> EventLookup:
        """Read one exact event and its redaction state from this project."""
        task = await _find_task(
            self._store, self._project_id, task_name, scope=self._scope
        )
        if task is None:
            return EventLookup(found=False)
        rows = await self._store.execute_read(
            event_by_sequence_query(),
            {
                "project_id": self._project_id,
                "task_id": str(task.id),
                "sequence": sequence,
                **scope_parameters(self._scope),
            },
        )
        return EventLookup(
            found=bool(rows), event=Event.model_validate(rows[0]) if rows else None
        )

    async def _write(
        self,
        *,
        operation: str,
        arguments: Mapping[str, Any],
        request_id: str | None,
        result_type: type[_ResultT],
        effect: Callable[[GraphStoreTransaction], Awaitable[_ResultT]],
        task_name: str = "",
        read_document_keys: Sequence[str] = (),
    ) -> _ResultT:
        """Run one write in a transaction and convert refusals to results.

        A refusal raised inside the transaction rolls it back. A constraint
        violation means another transaction created the same unique key first,
        so the write is retried and then reads that transaction's result.
        """
        if request_id is not None and not (
            0 < len(request_id) <= MAX_REQUEST_ID_LENGTH
        ):
            return result_type(recorded=False, error=WriteErrorCode.INVALID_REQUEST_ID)
        digest = _digest(operation, arguments)

        async def work(tx: GraphStoreTransaction) -> _ResultT:
            if task_name and read_document_keys:
                await tx.execute_write(
                    union_task_read_keys_query(),
                    {
                        "project_id": self._project_id,
                        "task_name": task_name,
                        "keys": sorted(set(read_document_keys)),
                    },
                )
            if request_id is None:
                return await effect(tx)
            return await self._claim_and_run(
                tx,
                request_id=request_id,
                digest=digest,
                operation=operation,
                result_type=result_type,
                effect=effect,
            )

        await self._ensure_schema()
        for _ in range(_WRITE_ATTEMPTS - 1):
            try:
                return await self._attempt(work, result_type)
            except GraphStoreConstraintViolationError:
                continue
        return await self._attempt(work, result_type)

    async def _attempt(
        self,
        work: Callable[[GraphStoreTransaction], Awaitable[_ResultT]],
        result_type: type[_ResultT],
    ) -> _ResultT:
        """Run the work once and turn a refusal into a result."""
        try:
            return await self._store.run_in_transaction(work)
        except _WriteRefusedError as refused:
            return result_type(recorded=False, error=refused.code)

    async def _claim_and_run(
        self,
        tx: GraphStoreTransaction,
        *,
        request_id: str,
        digest: str,
        operation: str,
        result_type: type[_ResultT],
        effect: Callable[[GraphStoreTransaction], Awaitable[_ResultT]],
    ) -> _ResultT:
        """Replay a stored result, or run the effect and store its result."""
        rows = await tx.execute_write(
            claim_request_query(),
            {
                "project_id": self._project_id,
                "request_id": request_id,
                "id": str(_uuid("Request", self._project_id, request_id)),
                "operation": operation,
                "payload_sha256": digest,
            },
        )
        claim = rows[0]
        if claim["payload_sha256"] != digest:
            raise _WriteRefusedError(WriteErrorCode.REQUEST_ID_REUSED)
        if claim["result_json"] is not None:
            result_json = await _replay_result_json(
                tx, self._project_id, operation, claim, scope=self._scope
            )
            if result_json is None:
                return result_type(recorded=False, error=WriteErrorCode.TASK_NOT_FOUND)
            return result_type.model_validate_json(result_json)
        result = await effect(tx)
        task_id = None
        event_id = None
        if isinstance(result, RecordEventResult) and result.event is not None:
            task_id = str(result.event.task_id)
            event_id = str(result.event.id)
        elif isinstance(result, CreateTaskResult) and result.task is not None:
            task_id = str(result.task.id)
        elif isinstance(result, SetStepResult) and result.step is not None:
            task_id = str(result.step.task_id)
        await tx.execute_write(
            store_request_result_query(),
            {
                "project_id": self._project_id,
                "request_id": request_id,
                "result_json": result.model_dump_json(),
                "task_id": task_id,
                "event_id": event_id,
                "decision_id": None,
            },
        )
        return result

    async def _create_task_effect(
        self,
        tx: GraphStoreTransaction,
        task_name: str,
        goal: str,
        *,
        read_document_keys: Sequence[str],
        read_decision_ids: Sequence[str],
        read_task_names: Sequence[str],
        read_documents_unknown: bool,
    ) -> CreateTaskResult:
        """Create the task, or return an existing visible one with the same goal."""
        existing = await _find_task_row(
            tx, self._project_id, task_name, scope=self._scope
        )
        if existing is not None:
            if existing["goal"] != goal or not existing["visible"]:
                raise _WriteRefusedError(WriteErrorCode.TASK_EXISTS)
            return CreateTaskResult(recorded=True, task=Task.model_validate(existing))
        task_id = _uuid(self._project_id, task_name)
        created_at = datetime.now(UTC)
        await tx.execute_write(
            create_task_query(),
            {
                "project_id": self._project_id,
                "id": str(task_id),
                "name": task_name,
                "goal": goal,
                "state": TaskState.OPEN.value,
                "author": self._agent_id,
                "created_at": created_at.isoformat(),
                "read_document_keys": sorted(set(read_document_keys)),
                "read_decision_ids": sorted(set(read_decision_ids)),
            },
        )
        await _add_source_provenance(
            tx,
            project_id=self._project_id,
            task_name=task_name,
            supports=[
                DecisionSupportInput(decision_id=decision_id)
                for decision_id in read_decision_ids
            ],
            task_names=read_task_names,
            read_keys=set(),
            unknown=read_documents_unknown,
        )
        task = Task(
            id=task_id,
            project_id=self._project_id,
            name=task_name,
            goal=goal,
            state=TaskState.OPEN,
            event_sequence=0,
            author=self._agent_id,
            created_at=created_at,
        )
        return CreateTaskResult(recorded=True, task=task)

    async def _append_event_effect(
        self,
        tx: GraphStoreTransaction,
        *,
        task_name: str,
        kind: EventKind,
        role: str | None,
        tool_name: str | None,
        bounded: BoundedPayload,
    ) -> RecordEventResult:
        """Append the event with the next sequence number."""
        task = await _find_task(tx, self._project_id, task_name, scope=self._scope)
        if task is None:
            raise _WriteRefusedError(WriteErrorCode.TASK_NOT_FOUND)
        recorded_at = datetime.now(UTC)
        rows = await tx.execute_write(
            append_event_query(),
            {
                "project_id": self._project_id,
                "task_id": str(task.id),
                "kind": kind.value,
                "role": role,
                "tool_name": tool_name,
                "payload": bounded.payload,
                "payload_sha256": bounded.payload_sha256,
                "truncated": bounded.truncated,
                "author": self._agent_id,
                "recorded_at": recorded_at.isoformat(),
            },
        )
        sequence = int(rows[0]["sequence"])
        event_id = _uuid("Event", task.id, sequence)
        await tx.execute_write(
            set_event_id_query(),
            {"task_id": str(task.id), "sequence": sequence, "id": str(event_id)},
        )
        event = Event(
            id=event_id,
            task_id=task.id,
            sequence=sequence,
            kind=kind,
            role=role,
            tool_name=tool_name,
            payload=bounded.payload,
            payload_sha256=bounded.payload_sha256,
            truncated=bounded.truncated,
            author=self._agent_id,
            recorded_at=recorded_at,
        )
        return RecordEventResult(recorded=True, event=event)

    async def _set_step_effect(
        self,
        tx: GraphStoreTransaction,
        *,
        task_name: str,
        name: str,
        state: StepState,
        kind: StepKind,
        result_event_sequence: int | None,
        result_basis: StepResultBasis,
        supports: Sequence[SupportInput],
        fetched_evidence: Sequence[FetchOutcome],
    ) -> SetStepResult:
        """Create or update the step, checking the result event first."""
        task = await _find_task(tx, self._project_id, task_name, scope=self._scope)
        if task is None:
            raise _WriteRefusedError(WriteErrorCode.TASK_NOT_FOUND)
        if state is StepState.COMPLETED and result_event_sequence is None:
            raise _WriteRefusedError(WriteErrorCode.RESULT_REQUIRED)
        if state is StepState.COMPLETED and result_basis is StepResultBasis.SUPPORTED:
            if not supports:
                raise _WriteRefusedError(WriteErrorCode.SUPPORT_REQUIRED)
            try:
                resolved, changed = await DecisionTraces(
                    self._store,
                    project_id=self._project_id,
                    agent_id=self._agent_id,
                    scope=self._scope_keys,
                ).resolve_supports(tx, supports, fetched_evidence)
            except ValueError:
                raise _WriteRefusedError(WriteErrorCode.SUPPORT_INVALID) from None
            if changed:
                raise _WriteRefusedError(WriteErrorCode.SUPPORT_INVALID)
        else:
            resolved = []
        task_params = {"project_id": self._project_id, "task_id": str(task.id)}
        if result_event_sequence is not None:
            found = await tx.execute_read(
                event_by_sequence_query(),
                {
                    **task_params,
                    "sequence": result_event_sequence,
                    **scope_parameters(self._scope),
                },
            )
            if not found:
                raise _WriteRefusedError(WriteErrorCode.EVENT_NOT_FOUND)
            if state is StepState.COMPLETED and (
                found[0]["redacted_at"] or found[0]["truncated"]
            ):
                raise _WriteRefusedError(WriteErrorCode.SUPPORT_INVALID)
        if resolved:
            await _add_source_provenance(
                tx,
                project_id=self._project_id,
                task_name=task_name,
                supports=supports,
                read_keys=set(),
            )
        rows = await tx.execute_write(
            upsert_step_query(),
            {
                **task_params,
                "step_id": str(_uuid("Step", task.id, name)),
                "name": name,
                "kind": kind.value,
                "state": state.value,
                "result_event_sequence": result_event_sequence,
                "result_basis": result_basis.value,
                "result_supports": json.dumps(
                    resolved,
                    sort_keys=True,
                    separators=(",", ":"),
                ),
                "updated_sequence": task.event_sequence,
            },
        )
        step_row = dict(rows[0])
        step_row["result_supports"] = json.loads(step_row["result_supports"] or "[]")
        step = Step.model_validate(step_row)
        return SetStepResult(recorded=True, step=step)

    async def _ensure_schema(self) -> None:
        """Register history labels and create their constraints once."""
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
