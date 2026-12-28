"""Evidence-linked decisions scoped to one project."""

import asyncio
import hashlib
import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_OID, UUID, uuid5

from pydantic import TypeAdapter

from agrag.common.data_models.decision import (
    DECISION_LABEL,
    DEPENDS_ON,
    HAS_SUPPORT,
    MADE,
    SUPERSEDES,
    SUPPORT_LABEL,
    ConflictGroup,
    ConflictList,
    Decision,
    DecisionHit,
    DecisionLookup,
    DecisionPage,
    DecisionPageLookup,
    DecisionReviewList,
    DecisionState,
    DecisionSupport,
    DecisionSupportInput,
    DocumentSupport,
    DocumentSupportInput,
    EventSupport,
    EventSupportInput,
    ReaffirmDecisionResult,
    RecordDecisionResult,
    RejectDecisionResult,
    ReviewReason,
    ReviewState,
    SourceHeaderChanges,
    Support,
    SupportHistoryPage,
    SupportInput,
    SupportKind,
)
from agrag.common.data_models.evidence import FetchOutcome, FetchStatus, VersionStatus
from agrag.common.data_models.scope import parse_document_scope
from agrag.common.data_models.task import (
    HISTORY_RECORD_PROPERTY,
    PROJECT_LABEL,
    REQUEST_LABEL,
    TASK_LABEL,
    EventKind,
)
from agrag.common.data_models.write_result import WriteErrorCode
from agrag.cypher.decision_review import (
    REVIEW_CHILD_PAGE_SIZE,
    claim_review_unit_query,
    clear_decision_review_query,
    current_document_query,
    expand_review_unit_query,
    finish_review_propagation_query,
    flag_new_decision_for_review_query,
    next_support_ordinal_query,
    queue_superseded_decision_query,
    replace_document_supports_query,
    support_history_query,
)
from agrag.cypher.decisions_read import (
    conflict_decisions_query,
    conflict_keys_query,
    decision_count_query,
    decision_review_count_query,
    decision_review_page_query,
    decision_search_query,
)
from agrag.cypher.documents import lock_current_document_query
from agrag.cypher.history import (
    append_event_query,
    cited_decision_ids_query,
    claim_request_query,
    create_decision_query,
    decision_by_id_query,
    decision_page_query,
    decision_state_query,
    find_task_query,
    forget_task_read_keys_query,
    history_unique_constraints,
    set_event_id_query,
    store_request_result_query,
    support_source_read_keys_query,
    union_task_read_keys_query,
)
from agrag.cypher.scope import scope_parameters, visible_task_clause
from agrag.decision_staleness import with_support_staleness
from agrag.evidence._shared import lucene_terms
from agrag.evidence.ids import MalformedEvidenceIdError, decode_evidence_id
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.errors import GraphStoreConstraintViolationError


MAX_DECISIONS = 100
DECISION_TEXT_PROPERTIES = ("conclusion", "rationale")
_SEARCH_CANDIDATES = 1000
DECISION_PAGE_LIMIT = 20


class _DecisionRefusedError(ValueError):
    """A validation failure that must roll back the current write."""

    def __init__(self, code: WriteErrorCode) -> None:
        super().__init__(code.value)
        self.code = code


def _uuid(*parts: str | int | UUID) -> UUID:
    return uuid5(NAMESPACE_OID, json.dumps([str(part) for part in parts]))


def _digest(operation: str, arguments: dict[str, Any]) -> str:
    body = json.dumps(
        {"operation": operation, "arguments": arguments},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _decision_from_row(row: dict[str, Any]) -> Decision:
    """Validate a decision row and its typed supports.

    While a project's review propagation is pending, clear decisions read as
    unknown.
    """
    raw = dict(row["decision"])
    if row.get("review_incomplete") and raw.get("review_state", "clear") == "clear":
        raw["review_state"] = ReviewState.UNKNOWN.value
    raw["task_name"] = row["task_name"]
    raw["supports"] = [dict(support) for support in row["supports"] if support]
    stored_header_changes = raw.pop("review_header_changes", None)
    if (
        stored_header_changes
        and raw.get("review_reason") == ReviewReason.SOURCE_METADATA_CHANGED
    ):
        raw["source_header_changes"] = SourceHeaderChanges.model_validate_json(
            stored_header_changes
        )
    return Decision.model_validate(raw)


def decision_revision(lookup: DecisionLookup) -> str:
    """Serialize a decision read so an approval can bind to its exact state.

    Read-time support staleness is excluded because it is not stored. A
    decision read with it and a decision read without it share one revision.
    """
    decision = lookup.decision
    if decision is not None:
        decision = decision.model_copy(
            update={
                "supports": [
                    support.model_copy(update={"staleness": None})
                    if isinstance(support, DocumentSupport)
                    else support
                    for support in decision.supports
                ]
            }
        )
    stored = DecisionLookup(found=lookup.found, decision=decision)
    return json.dumps(
        stored.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _outcome_keys(outcomes: Sequence[FetchOutcome]) -> set[str]:
    """Return the document keys of readable fetch outcomes."""
    return {key for outcome in outcomes if (key := outcome.document_key)}


async def _read_source_keys(
    reader: GraphStore | GraphStoreTransaction,
    *,
    project_id: str,
    task_names: Sequence[str],
    decision_ids: Sequence[str],
) -> tuple[set[str] | None, bool]:
    """Read the documents behind tasks and decisions, with the work they cite.

    The walk repeats over the decisions that the decisions cite until no new id
    appears, so a citation cannot escape scope through an older task.

    Returns:
        The document keys, or None when some of that work has no document list,
        and whether one of the named tasks or decisions no longer exists.
    """
    pending_task_names = sorted(set(task_names))
    cited_ids = set(decision_ids)
    named = set(pending_task_names) | cited_ids
    missing = False
    keys: set[str] = set()
    visited: set[str] = set()
    while pending_task_names or (cited_ids - visited):
        pending = sorted(cited_ids - visited)
        visited.update(pending)
        rows = await reader.execute_read(
            support_source_read_keys_query(),
            {
                "project_id": project_id,
                "task_names": pending_task_names,
                "decision_ids": pending,
            },
        )
        # The first read returns a row for every named source that exists.
        missing = missing or bool(named - {row["source"] for row in rows})
        named = set()
        if any(row["keys"] is None for row in rows):
            return None, missing
        for row in rows:
            keys.update(row["keys"])
        pending_task_names = []
        if pending:
            cited = await reader.execute_read(
                cited_decision_ids_query(),
                {"project_id": project_id, "decision_ids": pending},
            )
            cited_ids.update(str(row["decision_id"]) for row in cited)
    return keys, missing


async def _add_source_provenance(
    tx: GraphStoreTransaction,
    *,
    project_id: str,
    task_name: str,
    supports: Sequence[SupportInput],
    read_keys: set[str],
    task_names: Sequence[str] = (),
    unknown: bool = False,
) -> bool:
    """Add what a task read, and what its cited work read, to its document list.

    Event supports and ``task_names`` name tasks, whose document lists are added
    whole. Decision supports name a decision id, and the decisions that it cites
    are followed. Cited work without a document list, or ``unknown``, makes this
    task's list unknown too.

    Returns:
        Whether one of the named tasks or decisions no longer exists.
    """
    cited, missing = await _read_source_keys(
        tx,
        project_id=project_id,
        task_names=[
            *task_names,
            *(i.task_name for i in supports if isinstance(i, EventSupportInput)),
        ],
        decision_ids=[
            i.decision_id for i in supports if isinstance(i, DecisionSupportInput)
        ],
    )
    params = {"project_id": project_id, "task_name": task_name}
    if unknown or cited is None:
        await tx.execute_write(forget_task_read_keys_query(), params)
        return missing
    keys = read_keys | cited
    if keys:
        await tx.execute_write(
            union_task_read_keys_query(), {**params, "keys": sorted(keys)}
        )
    return missing


class DecisionTraces:
    """Write and search durable decisions for one configured project."""

    def __init__(
        self,
        store: GraphStore,
        *,
        project_id: str,
        agent_id: str,
        scope: frozenset[str] | None = None,
    ) -> None:
        """Bind decision operations to a project and an author.

        Args:
            store: The graph store holding decisions and their tasks.
            project_id: The project every operation is scoped to.
            agent_id: The author recorded on new decisions.
            scope: Document scope for reads and writes. None allows every task.
        """
        self._store = store
        self._project_id = project_id
        self._agent_id = agent_id
        self._scope = parse_document_scope(scope) if scope is not None else None
        self._schema_ready = False
        self._schema_lock = asyncio.Lock()

    async def record_decision(
        self,
        task_name: str,
        choice_key: str,
        conclusion: str,
        rationale: str,
        *,
        supports: Sequence[SupportInput],
        fetched_evidence: Sequence[FetchOutcome] = (),
        consulted: Sequence[FetchOutcome] = (),
        assumptions: Sequence[str] = (),
        open_questions: Sequence[str] = (),
        request_id: str | None = None,
    ) -> RecordDecisionResult:
        """Record a decision when every support is valid, current and clear.

        A document support must appear in ``fetched_evidence`` with status
        ``ok`` and must name the current version of its document. A decision
        support must be active and must not need review. ``consulted`` holds
        text returned to the caller, including outcomes that are not complete
        current fetches. All checks and writes share one graph transaction.
        """
        if not supports:
            return RecordDecisionResult(
                recorded=False, error=WriteErrorCode.SUPPORT_REQUIRED
            )
        args = {
            "task_name": task_name,
            "choice_key": choice_key,
            "conclusion": conclusion,
            "rationale": rationale,
            "supports": [s.model_dump(mode="json") for s in supports],
            "assumptions": list(assumptions),
            "open_questions": list(open_questions),
        }
        return await self._write(
            "record_decision",
            args,
            request_id,
            RecordDecisionResult,
            lambda tx: self._record(
                tx,
                task_name=task_name,
                choice_key=choice_key,
                conclusion=conclusion,
                rationale=rationale,
                supports=supports,
                fetched=fetched_evidence,
                consulted=consulted,
                assumptions=assumptions,
                open_questions=open_questions,
                supersedes=None,
                reason=None,
            ),
        )

    async def supersede_decision(
        self,
        decision_id: UUID,
        conclusion: str,
        rationale: str,
        *,
        reason: str,
        supports: Sequence[SupportInput],
        fetched_evidence: Sequence[FetchOutcome] = (),
        consulted: Sequence[FetchOutcome] = (),
        assumptions: Sequence[str] = (),
        open_questions: Sequence[str] = (),
        request_id: str | None = None,
    ) -> RecordDecisionResult:
        """Record a same-choice replacement and preserve the old decision.

        ``fetched_evidence`` is used to validate cited documents. ``consulted``
        records every text-bearing outcome that informed the replacement.
        """
        if not reason.strip():
            return RecordDecisionResult(
                recorded=False, error=WriteErrorCode.REASON_REQUIRED
            )
        old = await self.get_decision(decision_id)
        if not old.found or old.decision is None:
            return RecordDecisionResult(
                recorded=False, error=WriteErrorCode.SUPERSEDE_TARGET_INVALID
            )
        current = old.decision
        args = {
            "old_id": str(decision_id),
            "conclusion": conclusion,
            "rationale": rationale,
            "reason": reason,
            "supports": [s.model_dump(mode="json") for s in supports],
            "assumptions": list(assumptions),
            "open_questions": list(open_questions),
        }
        return await self._write(
            "supersede_decision",
            args,
            request_id,
            RecordDecisionResult,
            lambda tx: self._record(
                tx,
                task_name=current.task_name,
                choice_key=current.choice_key,
                conclusion=conclusion,
                rationale=rationale,
                supports=supports,
                fetched=fetched_evidence,
                consulted=consulted,
                assumptions=assumptions,
                open_questions=open_questions,
                supersedes=decision_id,
                reason=reason,
            ),
        )

    async def reject_decision(
        self,
        decision_id: UUID,
        reason: str,
        *,
        request_id: str | None = None,
        expected_revision: str | None = None,
    ) -> RejectDecisionResult:
        """Mark a decision rejected without changing its recorded conclusion.

        When an approved revision is supplied, it is checked against the decision
        inside the write transaction, so a decision changed after approval is not
        rejected under the old approval.
        """
        args = {"id": str(decision_id), "reason": reason}
        return await self._write(
            "reject_decision",
            args,
            request_id,
            RejectDecisionResult,
            lambda tx: self._reject(tx, decision_id, reason, expected_revision),
        )

    async def reaffirm_decision(
        self,
        decision_id: UUID,
        evidence: Sequence[DocumentSupportInput],
        *,
        fetched_evidence: Sequence[FetchOutcome] = (),
        reason: str = "Reaffirmed after review.",
        request_id: str | None = None,
    ) -> ReaffirmDecisionResult:
        """Confirm a decision still stands on the current version of its documents.

        Review means the decision needs a look. It does not mean the decision
        is false. Reaffirming records the caller as the reviewer, replaces the
        decision's document supports with ``evidence``, and clears the review
        flag. It does not change the flags of dependent decisions. It also drops
        the documents the decision read without citing, so a later change to one
        of them no longer flags the decision.

        Every document the decision cites must be fetched in its current
        version, and ``evidence`` must cite exactly those documents. A cited
        document that is removed, or whose current version was not fetched
        with status ``ok``, fails with ``cannot_revalidate`` and the decision
        stays flagged. So does a decision that depends on another decision
        still needing review.

        Args:
            decision_id: The id of the active decision to reaffirm.
            evidence: The new document supports, one or more per cited document.
            fetched_evidence: Fetch outcomes from this session. They must cover
                the current version of each cited document.
            reason: The reason the reviewer accepts the current supports.
            request_id: An optional key that makes a retry return the stored
                result of the first call.

        Returns:
            The reaffirmed decision, or a result with an error code.
        """
        args = {
            "id": str(decision_id),
            "evidence": [item.model_dump(mode="json") for item in evidence],
            "fetched_evidence": [
                item.model_dump(mode="json") for item in fetched_evidence
            ],
            "reason": reason,
        }
        return await self._write(
            "reaffirm_decision",
            args,
            request_id,
            ReaffirmDecisionResult,
            lambda tx: self._reaffirm(
                tx,
                decision_id,
                evidence=evidence,
                fetched=fetched_evidence,
                reason=reason,
            ),
        )

    async def get_decision(self, decision_id: UUID) -> DecisionLookup:
        """Read a decision only when its task is visible in this project."""
        rows = await self._store.execute_read(
            decision_by_id_query(),
            {
                "project_id": self._project_id,
                "id": str(decision_id),
                **scope_parameters(self._scope),
            },
        )
        decisions = await with_support_staleness(
            self._store,
            [_decision_from_row(row) for row in rows],
            scope=self._scope,
        )
        return DecisionLookup(found=bool(rows), decision=decisions[0] if rows else None)

    async def continue_decision_review(self, *, limit: int = 100) -> int:
        """Expand at most ``limit`` queued decisions by one dependency hop each."""
        processed = 0
        for _ in range(max(0, min(limit, 100))):

            async def expand_next_review_unit(tx: GraphStoreTransaction) -> bool:
                claimed = await tx.execute_write(
                    claim_review_unit_query(), {"project_id": self._project_id}
                )
                if not claimed:
                    return False
                decision_id = claimed[0].get("id")
                if decision_id:
                    await tx.execute_write(
                        expand_review_unit_query(),
                        {
                            "project_id": self._project_id,
                            "decision_id": decision_id,
                            "page_limit": REVIEW_CHILD_PAGE_SIZE + 1,
                            "child_limit": REVIEW_CHILD_PAGE_SIZE,
                        },
                    )
                await tx.execute_write(
                    finish_review_propagation_query(),
                    {"project_id": self._project_id},
                )
                return bool(decision_id)

            if not await self._store.run_in_transaction(expand_next_review_unit):
                break
            processed += 1
        return processed

    async def list_support_history(
        self, decision_id: UUID, *, after_ordinal: int | None = None, limit: int = 20
    ) -> SupportHistoryPage:
        """Read exact historical support associations and who reviewed them."""
        size = max(1, min(limit, 100))
        rows = await self._store.execute_read(
            support_history_query(),
            {
                "project_id": self._project_id,
                "id": str(decision_id),
                "after_ordinal": after_ordinal,
                "limit": size + 1,
                **scope_parameters(self._scope),
            },
        )
        return SupportHistoryPage(
            supports=[
                TypeAdapter(Support).validate_python(dict(row["support"]))
                for row in rows[:size]
            ],
            truncated=len(rows) > size,
            next_after_ordinal=rows[size - 1]["support"]["ordinal"]
            if len(rows) > size
            else None,
        )

    async def list_decisions_for_review(
        self, *, task_name: str | None = None, limit: int = 20, offset: int = 0
    ) -> DecisionReviewList:
        """List active decisions that need a look, within this project's bounds.

        A listed decision is flagged because a source or a decision it depends
        on changed. Review means it needs a look, not that it is false. Use
        ``reaffirm_decision``, ``supersede_decision`` or ``reject_decision`` to
        clear the flag.

        Args:
            task_name: Only list decisions of this task, or all tasks if None.
            limit: The number of decisions to return, capped at the page limit.
            offset: The number of decisions to skip, from the previous page's
                ``next_offset``.

        Returns:
            The decisions in the page, the total count, whether more exist, and
            the offset of the next page.
        """
        size = max(1, min(limit, DECISION_PAGE_LIMIT))
        scoped = {"project_id": self._project_id, **scope_parameters(self._scope)}
        rows = await self._store.execute_read(
            decision_review_page_query(),
            {**scoped, "task_name": task_name, "offset": offset, "limit": size + 1},
        )
        count_rows = await self._store.execute_read(
            decision_review_count_query(), {**scoped, "task_name": task_name}
        )
        count = int(count_rows[0]["count"])
        truncated = len(rows) > size
        decisions = await with_support_staleness(
            self._store,
            [_decision_from_row(row) for row in rows[:size]],
            scope=self._scope,
        )
        return DecisionReviewList(
            decisions=decisions,
            decision_count=count,
            truncated=truncated,
            next_offset=offset + size if truncated else None,
        )

    async def list_decisions(
        self, task_name: str, *, include_history: bool = True
    ) -> DecisionPageLookup:
        """List decisions for a visible task, including history by default."""
        scoped = {
            "project_id": self._project_id,
            "task_name": task_name,
            "include_history": include_history,
            **scope_parameters(self._scope),
        }
        rows = await self._store.execute_read(
            decision_page_query(), {**scoped, "limit": DECISION_PAGE_LIMIT + 1}
        )
        count_rows = await self._store.execute_read(decision_count_query(), scoped)
        if not rows:
            task = await self._store.execute_read(
                find_task_query(), {**scoped, "name": task_name}
            )
            return DecisionPageLookup(found=bool(task) and bool(task[0]["visible"]))
        decisions = await with_support_staleness(
            self._store,
            [_decision_from_row(row) for row in rows[:DECISION_PAGE_LIMIT]],
            scope=self._scope,
        )
        count = int(count_rows[0]["count"])
        return DecisionPageLookup(
            found=True,
            page=DecisionPage(
                decisions=decisions,
                decision_count=count,
                truncated=count > DECISION_PAGE_LIMIT,
            ),
        )

    async def search_decisions(
        self, query: str, *, task_name: str | None = None, limit: int = 20
    ) -> list[DecisionHit]:
        """Find same-project decisions as precedents, with their task context.

        Visibility is applied inside the query before the row limit, so a
        hidden decision cannot push a visible one out of the page.
        """
        terms = query
        if self._store.fulltext_uses_plain_terms:
            terms = lucene_terms(query)
            if not terms:
                return []
        size = max(1, min(limit, MAX_DECISIONS))
        call = await self._store.fulltext_search_call(
            label=DECISION_LABEL, properties=DECISION_TEXT_PROPERTIES
        )
        rows = await self._store.execute_read(
            decision_search_query(call.text),
            {
                **call.params,
                "fulltext_terms": terms,
                "k": _SEARCH_CANDIDATES,
                "project_id": self._project_id,
                "task_name": task_name,
                "limit": size + 1,
                **scope_parameters(self._scope),
            },
        )
        decisions = await with_support_staleness(
            self._store,
            [_decision_from_row(row) for row in rows[:size]],
            scope=self._scope,
        )
        return [
            DecisionHit(decision=decision, task_goal=row["task_goal"])
            for decision, row in zip(decisions, rows[:size], strict=True)
        ]

    async def list_conflicts(
        self, *, after_choice_key: str | None = None
    ) -> ConflictList:
        """List active same-choice decisions with different conclusions.

        Args:
            after_choice_key: The ``next_after_choice_key`` of the previous page,
                or None for the first page.

        Returns:
            Up to 50 conflict groups in choice-key order, and the cursor for the
            next page when more groups follow.
        """
        scoped = {"project_id": self._project_id, **scope_parameters(self._scope)}
        rows = await self._store.execute_read(
            conflict_keys_query(), {**scoped, "after_choice_key": after_choice_key}
        )
        groups = []
        for row in rows[:50]:
            ids = row["ids"][:50]
            decisions = []
            if ids:
                found = await self._store.execute_read(
                    conflict_decisions_query(), {**scoped, "ids": ids}
                )
                decisions = [_decision_from_row(item) for item in found]
            groups.append(
                ConflictGroup(
                    choice_key=row["choice_key"],
                    decisions=decisions,
                    truncated=row["count"] > len(ids),
                )
            )
        truncated = len(rows) > 50
        return ConflictList(
            groups=groups,
            truncated=truncated,
            next_after_choice_key=groups[-1].choice_key if truncated else None,
        )

    async def _record(
        self,
        tx: GraphStoreTransaction,
        *,
        task_name: str,
        choice_key: str,
        conclusion: str,
        rationale: str,
        supports: Sequence[SupportInput],
        fetched: Sequence[FetchOutcome],
        consulted: Sequence[FetchOutcome],
        assumptions: Sequence[str],
        open_questions: Sequence[str],
        supersedes: UUID | None,
        reason: str | None,
    ) -> RecordDecisionResult:
        task_rows = await tx.execute_read(
            find_task_query(),
            {
                "project_id": self._project_id,
                "name": task_name,
                **scope_parameters(self._scope),
            },
        )
        if not task_rows or not task_rows[0]["visible"]:
            raise _DecisionRefusedError(WriteErrorCode.TASK_NOT_FOUND)
        task = task_rows[0]
        await tx.execute_write(
            f"MATCH (t:HistoryTask {{{HISTORY_RECORD_PROPERTY}: true, "
            "id: $id, project_id: $project_id}) "
            "SET t.id = t.id RETURN t.id AS id",
            {"id": task["id"], "project_id": self._project_id},
        )
        choice_rows = await tx.execute_read(
            f"MATCH (t:{TASK_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
            "project_id: $project_id, name: $name})"
            f"-[:{MADE}]->(d:{DECISION_LABEL} "
            f"{{{HISTORY_RECORD_PROPERTY}: true, choice_key: $choice_key}}) "
            "RETURN collect(d) AS decisions",
            {
                "project_id": self._project_id,
                "name": task_name,
                "choice_key": choice_key,
            },
        )
        revisions = choice_rows[0]["decisions"] if choice_rows else []
        if supersedes is not None:
            await tx.execute_write(
                f"MATCH (d:{DECISION_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
                "id: $id, project_id: $project_id}) "
                "SET d.id = d.id RETURN d.id AS id",
                {"id": str(supersedes), "project_id": self._project_id},
            )
            choice_rows = await tx.execute_read(
                f"MATCH (t:{TASK_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
                "project_id: $project_id, name: $name})"
                f"-[:{MADE}]->(d:{DECISION_LABEL} "
                f"{{{HISTORY_RECORD_PROPERTY}: true, choice_key: $choice_key}}) "
                "RETURN collect(d) AS decisions",
                {
                    "project_id": self._project_id,
                    "name": task_name,
                    "choice_key": choice_key,
                },
            )
            revisions = choice_rows[0]["decisions"] if choice_rows else []
        active = [decision for decision in revisions if decision["state"] == "active"]
        old_decision = (
            max(active, key=lambda decision: decision["revision"]) if active else None
        )
        if revisions and supersedes is None:
            raise _DecisionRefusedError(WriteErrorCode.CHOICE_EXISTS)
        if supersedes is not None and (
            old_decision is None or old_decision["id"] != str(supersedes)
        ):
            raise _DecisionRefusedError(WriteErrorCode.SUPERSEDE_TARGET_INVALID)
        if not supports:
            raise _DecisionRefusedError(WriteErrorCode.SUPPORT_REQUIRED)
        support_props, currency_changed = await self.resolve_supports(
            tx, supports, fetched
        )
        await _add_source_provenance(
            tx,
            project_id=self._project_id,
            task_name=task_name,
            supports=supports,
            read_keys=_outcome_keys(fetched) | _outcome_keys(consulted),
        )
        cited_versions = {
            (
                support["document_node_id"],
                support["recorded_activation_sequence"],
                support["content_hash"],
            )
            for support in support_props
            if support["kind"] == "document"
        }
        consulted_refs, consulted_changed = await self._consulted_sources(
            tx, consulted or fetched, cited_versions
        )
        revision = max((int(item["revision"]) for item in revisions), default=0) + 1
        identity = str(_uuid("Decision", task["id"], choice_key, revision))
        created = datetime.now(UTC)
        review_reason = (
            ReviewReason.SOURCE_CHANGED_DURING_RECORDING
            if currency_changed
            else ReviewReason.CONSULTED_SOURCE_CHANGED
            if consulted_changed
            else None
        )
        status_review = ReviewState.NEEDS_REVIEW if review_reason else ReviewState.CLEAR
        props = {
            "id": identity,
            "task_id": task["id"],
            "project_id": self._project_id,
            "choice_key": choice_key,
            "revision": revision,
            "conclusion": conclusion,
            "rationale": rationale,
            "assumptions": list(assumptions),
            "open_questions": list(open_questions),
            "author": self._agent_id,
            "state": DecisionState.ACTIVE.value,
            "review_state": status_review.value,
            "review_reason": review_reason.value if review_reason else None,
            "consulted_refs": consulted_refs,
            "rejection_reason": None,
            "rejected_by": None,
            "created_at": created.isoformat(),
            "supersession_reason": reason,
        }
        await tx.execute_write(
            create_decision_query(
                text_copy_set=self._store.fulltext_copy_set(
                    "d", "$decision", DECISION_TEXT_PROPERTIES
                )
            ),
            {
                "project_id": self._project_id,
                "task_id": task["id"],
                "decision": props,
                "supports": [
                    {
                        **support,
                        "id": str(_uuid("Support", identity, index)),
                        "current": True,
                        "project_id": self._project_id,
                        "target_decision_id": str(support["decision_id"])
                        if support["kind"] == "decision"
                        else None,
                    }
                    for index, support in enumerate(support_props)
                ],
            },
        )
        await tx.execute_write(
            flag_new_decision_for_review_query(),
            {"project_id": self._project_id, "decision_id": identity},
        )
        if supersedes is not None:
            await tx.execute_write(
                queue_superseded_decision_query(),
                {
                    "project_id": self._project_id,
                    "id": str(supersedes),
                    "new_id": identity,
                },
            )
        lookup = await self._get_decision_tx(tx, identity)
        return RecordDecisionResult(
            recorded=True,
            decision=lookup,
            warnings=[review_reason.value] if review_reason else [],
        )

    async def _reject(
        self,
        tx: GraphStoreTransaction,
        decision_id: UUID,
        reason: str,
        expected_revision: str | None,
    ) -> RejectDecisionResult:
        lookup = await self._get_decision_tx(tx, str(decision_id))
        if lookup is None:
            raise _DecisionRefusedError(WriteErrorCode.DECISION_NOT_FOUND)
        task_rows = await tx.execute_read(
            f"MATCH (t:HistoryTask {{{HISTORY_RECORD_PROPERTY}: true, "
            "id: $id, project_id: $project_id}) RETURN t.id AS id",
            {"id": str(lookup.task_id), "project_id": self._project_id},
        )
        if not task_rows:
            raise _DecisionRefusedError(WriteErrorCode.DECISION_NOT_FOUND)
        await tx.execute_write(
            f"MATCH (t:HistoryTask {{{HISTORY_RECORD_PROPERTY}: true, "
            "id: $id, project_id: $project_id}) "
            "SET t.id = t.id RETURN t.id AS id",
            {"id": str(lookup.task_id), "project_id": self._project_id},
        )
        await tx.execute_write(
            f"MATCH (d:{DECISION_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
            "id: $id, project_id: $project_id}) "
            "SET d.id = d.id RETURN d.id AS id",
            {"id": str(decision_id), "project_id": self._project_id},
        )
        lookup = await self._get_decision_tx(tx, str(decision_id))
        if lookup is None:
            raise _DecisionRefusedError(WriteErrorCode.DECISION_NOT_FOUND)
        if expected_revision is not None and (
            decision_revision(DecisionLookup(found=True, decision=lookup))
            != expected_revision
        ):
            raise _DecisionRefusedError(WriteErrorCode.REVISION_CHANGED)
        if lookup.state is not DecisionState.ACTIVE:
            raise _DecisionRefusedError(WriteErrorCode.DECISION_NOT_ACTIVE)
        await tx.execute_write(
            decision_state_query(),
            {
                "project_id": self._project_id,
                "id": str(decision_id),
                "state": DecisionState.REJECTED.value,
                "reason": reason,
                "by": self._agent_id,
                "rejected_at": datetime.now(UTC).isoformat(),
            },
        )
        await tx.execute_write(
            finish_review_propagation_query(), {"project_id": self._project_id}
        )
        return RejectDecisionResult(
            recorded=True, decision=await self._get_decision_tx(tx, str(decision_id))
        )

    async def _reaffirm(  # noqa: PLR0912
        self,
        tx: GraphStoreTransaction,
        decision_id: UUID,
        *,
        evidence: Sequence[DocumentSupportInput],
        fetched: Sequence[FetchOutcome],
        reason: str,
    ) -> ReaffirmDecisionResult:
        lookup = await self._get_decision_tx(tx, str(decision_id))
        if lookup is None:
            raise _DecisionRefusedError(WriteErrorCode.DECISION_NOT_FOUND)
        if lookup.state is not DecisionState.ACTIVE:
            raise _DecisionRefusedError(WriteErrorCode.DECISION_NOT_ACTIVE)
        keys = _outcome_keys(fetched)
        if keys:
            await tx.execute_write(
                union_task_read_keys_query(),
                {
                    "project_id": self._project_id,
                    "task_name": lookup.task_name,
                    "keys": sorted(keys),
                },
            )
        await tx.execute_write(
            f"MATCH (d:{DECISION_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
            "id: $id, project_id: $project_id}) "
            "SET d.id = d.id RETURN d.id AS id",
            {"id": str(decision_id), "project_id": self._project_id},
        )
        cited = {
            str(support.document_node_id)
            for support in lookup.supports
            if isinstance(support, DocumentSupport) and support.current
        }
        for document_id in cited:
            if not await self._is_revalidated(tx, document_id, fetched):
                raise _DecisionRefusedError(WriteErrorCode.CANNOT_REVALIDATE)
        for support in lookup.supports:
            if isinstance(support, EventSupport):
                await self._event_support(
                    tx,
                    EventSupportInput(
                        task_name=support.task_name, sequence=support.sequence
                    ),
                )
            if not isinstance(support, DecisionSupport):
                continue
            parent = await self._get_decision_tx(tx, str(support.decision_id))
            if (
                parent is None
                or parent.state is not DecisionState.ACTIVE
                or parent.review_state is not ReviewState.CLEAR
            ):
                raise _DecisionRefusedError(WriteErrorCode.CANNOT_REVALIDATE)
        pending = await tx.execute_read(
            f"MATCH (p:{PROJECT_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
            "project_id: $project_id}) "
            "RETURN coalesce(p.review_incomplete, false) AS incomplete",
            {"project_id": self._project_id},
        )
        if pending and pending[0]["incomplete"]:
            raise _DecisionRefusedError(WriteErrorCode.CANNOT_REVALIDATE)
        try:
            support_props, changed = await self.resolve_supports(tx, evidence, fetched)
        except _DecisionRefusedError as refused:
            if refused.code in (
                WriteErrorCode.SUPPORT_NOT_FETCHED,
                WriteErrorCode.SUPPORT_DOCUMENT_NOT_FOUND,
            ):
                raise _DecisionRefusedError(WriteErrorCode.CANNOT_REVALIDATE) from None
            raise
        cited_by_evidence = {str(item["document_node_id"]) for item in support_props}
        if changed or cited_by_evidence != cited:
            raise _DecisionRefusedError(WriteErrorCode.CANNOT_REVALIDATE)
        created = datetime.now(UTC)
        ordinal_rows = await tx.execute_read(
            next_support_ordinal_query(),
            {"project_id": self._project_id, "id": str(decision_id)},
        )
        await tx.execute_write(
            replace_document_supports_query(),
            {
                "project_id": self._project_id,
                "decision_id": str(decision_id),
                "reviewer": self._agent_id,
                "reviewed_at": created.isoformat(),
                "reason": reason,
                "supports": [
                    {
                        **support,
                        "id": str(
                            _uuid(
                                "Support",
                                decision_id,
                                "reaffirm",
                                created.isoformat(),
                                index,
                            )
                        ),
                        "project_id": self._project_id,
                        "ordinal": ordinal_rows[0]["ordinal"] + index,
                        "current": True,
                        "reviewed_by": self._agent_id,
                        "reviewed_at": created.isoformat(),
                        "review_explanation": reason,
                    }
                    for index, support in enumerate(support_props)
                ],
            },
        )
        await tx.execute_write(
            clear_decision_review_query(),
            {"project_id": self._project_id, "decision_id": str(decision_id)},
        )
        await self._append_note(
            tx,
            task_id=lookup.task_id,
            payload=f"Decision {decision_id} reaffirmed.",
        )
        return ReaffirmDecisionResult(
            recorded=True, decision=await self._get_decision_tx(tx, str(decision_id))
        )

    async def _is_revalidated(
        self,
        tx: GraphStoreTransaction,
        document_id: str,
        fetched: Sequence[FetchOutcome],
    ) -> bool:
        """Check that the document is live and that a fetch returned its version."""
        rows = await tx.execute_read(current_document_query(), {"id": document_id})
        if not rows or not rows[0]["live"] or rows[0]["hash"] is None:
            return False
        return any(
            item.status is FetchStatus.OK
            and item.document_key == rows[0]["key"]
            and item.content_hash == rows[0]["hash"]
            and item.reference is not None
            and str(item.reference.document_node_id) == document_id
            for item in fetched
        )

    async def _append_note(
        self, tx: GraphStoreTransaction, *, task_id: UUID, payload: str
    ) -> None:
        """Append a note event to a task, recorded by this agent."""
        rows = await tx.execute_write(
            append_event_query(),
            {
                "project_id": self._project_id,
                "task_id": str(task_id),
                "kind": EventKind.NOTE.value,
                "role": None,
                "tool_name": None,
                "payload": payload,
                "payload_sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
                "truncated": False,
                "author": self._agent_id,
                "recorded_at": datetime.now(UTC).isoformat(),
            },
        )
        sequence = int(rows[0]["sequence"])
        await tx.execute_write(
            set_event_id_query(),
            {
                "task_id": str(task_id),
                "sequence": sequence,
                "id": str(_uuid("Event", task_id, sequence)),
            },
        )

    async def resolve_supports(
        self,
        tx: GraphStoreTransaction,
        supports: Sequence[SupportInput],
        fetched: Sequence[FetchOutcome],
    ) -> tuple[list[dict[str, Any]], bool]:
        """Resolve typed supports in a caller-owned transaction.

        Returns property maps and whether any observed source has changed.
        Raises ValueError when a reference cannot be resolved or was not fetched.
        """
        if len(supports) > 20:
            raise _DecisionRefusedError(WriteErrorCode.SUPPORT_REQUIRED)
        support_props: list[dict[str, Any]] = []
        currency_changed = False
        decision_ids = sorted(
            {
                support.decision_id
                for support in supports
                if isinstance(support, DecisionSupportInput)
            }
        )
        for decision_id in decision_ids:
            await tx.execute_write(
                f"MATCH (d:{DECISION_LABEL} {{{HISTORY_RECORD_PROPERTY}: true, "
                "id: $id, project_id: $project_id}) "
                "SET d.id = d.id RETURN d.id AS id",
                {"id": decision_id, "project_id": self._project_id},
            )
        for source in supports:
            if isinstance(source, DocumentSupportInput):
                value, changed = await self._document_support(tx, source, fetched)
                currency_changed |= changed
            elif isinstance(source, EventSupportInput):
                value = await self._event_support(tx, source)
            elif isinstance(source, DecisionSupportInput):
                decision = await self._get_decision_tx(tx, source.decision_id)
                if decision is None:
                    raise _DecisionRefusedError(
                        WriteErrorCode.SUPPORT_DECISION_NOT_FOUND
                    )
                if decision.state is not DecisionState.ACTIVE:
                    raise _DecisionRefusedError(
                        WriteErrorCode.SUPPORT_DECISION_NOT_ACTIVE
                    )
                if decision.review_state is not ReviewState.CLEAR:
                    raise _DecisionRefusedError(WriteErrorCode.SUPPORT_NEEDS_REVIEW)
                value = DecisionSupport(
                    kind=SupportKind.DECISION, decision_id=UUID(str(decision.id))
                ).model_dump(mode="json")
            else:
                raise _DecisionRefusedError(WriteErrorCode.SUPPORT_MALFORMED)
            support_props.append({**value, "ordinal": len(support_props)})
        return support_props, currency_changed

    async def _document_support(
        self,
        tx: GraphStoreTransaction,
        source: DocumentSupportInput,
        fetched: Sequence[FetchOutcome],
    ) -> tuple[dict[str, Any], bool]:
        """Validate fetched document currency and capture its current activation."""
        try:
            ref = decode_evidence_id(source.evidence_id)
        except MalformedEvidenceIdError:
            raise _DecisionRefusedError(WriteErrorCode.SUPPORT_MALFORMED) from None
        outcome = next(
            (item for item in fetched if item.evidence_id == source.evidence_id), None
        )
        if (
            outcome is None
            or outcome.status is not FetchStatus.OK
            or outcome.reference != ref
            or not outcome.content_hash
        ):
            raise _DecisionRefusedError(WriteErrorCode.SUPPORT_NOT_FETCHED)
        if outcome.version_status is VersionStatus.EARLIER_INGEST:
            raise _DecisionRefusedError(WriteErrorCode.SUPPORT_NOT_CURRENT)
        if outcome.version_status is not VersionStatus.LATEST_INGEST:
            raise _DecisionRefusedError(WriteErrorCode.SUPPORT_NOT_FETCHED)
        doc_id = str(ref.document_node_id)
        docs = await tx.execute_read(
            "MATCH (doc:Document {id: $id}) RETURN doc.document_key AS key",
            {"id": doc_id},
        )
        if not docs or docs[0]["key"] != outcome.document_key:
            raise _DecisionRefusedError(WriteErrorCode.SUPPORT_DOCUMENT_NOT_FOUND)
        if outcome.observed_activation_sequence is None:
            raise _DecisionRefusedError(WriteErrorCode.SUPPORT_NOT_FETCHED)
        current = (
            await tx.execute_read(
                "MATCH (doc:Document {id: $id}) RETURN doc.document_key AS key, "
                "doc.current_content_hash AS hash, "
                "doc.activation_sequence AS sequence",
                {"id": doc_id},
            )
        )[0]
        changed = (
            current["hash"] != outcome.content_hash
            or current["sequence"] != outcome.observed_activation_sequence
        )
        support = DocumentSupport(
            kind=SupportKind.DOCUMENT,
            evidence_id=source.evidence_id,
            document_key=current["key"],
            document_node_id=ref.document_node_id,
            content_hash_prefix=ref.content_hash_prefix,
            content_hash=outcome.content_hash,
            reference_kind=ref.kind,
            char_start=ref.char_start,
            char_end=ref.char_end,
            chunk_id=ref.chunk_id,
            recorded_activation_sequence=outcome.observed_activation_sequence,
        ).model_dump(mode="json", exclude={"staleness"})
        return support, changed

    async def _consulted_sources(
        self,
        tx: GraphStoreTransaction,
        fetched: Sequence[FetchOutcome],
        cited_versions: set[tuple[str, int, str]],
    ) -> tuple[list[str], bool]:
        """Record the versions of documents read but not cited, and detect changes.

        Each entry is ``document_node_id:activation_sequence`` for the version that
        was read. The flag is True when one of those versions is no longer
        the current version at record time.
        """
        refs: set[str] = set()
        changed = False
        candidates = [
            (
                outcome,
                str(outcome.reference.document_node_id),
            )
            for outcome in fetched
            if outcome.text is not None
            and outcome.reference is not None
            and outcome.observed_activation_sequence is not None
        ]
        candidates.sort(key=lambda item: item[1])
        for outcome, document_id in candidates:
            version = (
                document_id,
                outcome.observed_activation_sequence,
                outcome.content_hash,
            )
            if version in cited_versions:
                continue
            refs.add(f"{document_id}:{outcome.observed_activation_sequence}")
            current_rows = await tx.execute_write(
                lock_current_document_query(), {"id": document_id}
            )
            if not current_rows:
                changed = True
                continue
            current = current_rows[0]
            changed |= (
                current["hash"] != outcome.content_hash
                or current["sequence"] != outcome.observed_activation_sequence
            )
        return sorted(refs), changed

    async def _event_support(
        self, tx: GraphStoreTransaction, source: EventSupportInput
    ) -> dict[str, Any]:
        """Resolve an event of a visible task inside this project.

        The no-op write takes an event lock so redaction cannot collect
        dependents between the redaction check and the decision write.
        """
        rows = await tx.execute_write(
            f"MATCH (t:HistoryTask {{{HISTORY_RECORD_PROPERTY}: true, "
            "project_id: $project_id, name: $name})"
            f"-[:HAS_EVENT]->(e:HistoryEvent {{{HISTORY_RECORD_PROPERTY}: true, "
            "sequence: $sequence}) "
            f"WHERE {visible_task_clause('t')} "
            "SET e.id = e.id "
            "RETURN e.id AS id, e.redacted_at AS redacted_at",
            {
                "project_id": self._project_id,
                "name": source.task_name,
                "sequence": source.sequence,
                **scope_parameters(self._scope),
            },
        )
        if not rows:
            raise _DecisionRefusedError(WriteErrorCode.SUPPORT_EVENT_NOT_FOUND)
        if rows[0]["redacted_at"] is not None:
            raise _DecisionRefusedError(WriteErrorCode.CANNOT_REVALIDATE)
        return EventSupport(
            kind=SupportKind.EVENT,
            event_id=rows[0]["id"],
            task_name=source.task_name,
            sequence=source.sequence,
        ).model_dump(mode="json")

    async def _get_decision_tx(
        self, tx: GraphStoreTransaction, decision_id: str
    ) -> Decision | None:
        rows = await tx.execute_read(
            decision_by_id_query(),
            {
                "project_id": self._project_id,
                "id": decision_id,
                **scope_parameters(self._scope),
            },
        )
        return _decision_from_row(rows[0]) if rows else None

    async def _write(
        self,
        operation: str,
        arguments: dict[str, Any],
        request_id: str | None,
        result_type: Any,
        effect: Any,
    ) -> Any:
        if request_id is not None and not 0 < len(request_id) <= 64:
            return result_type(recorded=False, error=WriteErrorCode.INVALID_REQUEST_ID)
        await self._ensure_schema()
        digest = _digest(operation, arguments)

        async def run_write_in_transaction(tx: GraphStoreTransaction) -> Any:
            if request_id is None:
                return await effect(tx)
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
                raise _DecisionRefusedError(WriteErrorCode.REQUEST_ID_REUSED)
            if claim["result_json"] is not None:
                from agrag.history.retention import _replay_result_json  # noqa: PLC0415

                result_json = await _replay_result_json(
                    tx, self._project_id, operation, claim, scope=self._scope
                )
                if result_json is None:
                    return result_type(
                        recorded=False, error=WriteErrorCode.DECISION_NOT_FOUND
                    )
                return result_type.model_validate_json(result_json)
            result = await effect(tx)
            links = {"task_id": None, "event_id": None, "decision_id": None}
            decision_results = (
                RecordDecisionResult,
                RejectDecisionResult,
                ReaffirmDecisionResult,
            )
            if isinstance(result, decision_results) and result.decision is not None:
                links["task_id"] = str(result.decision.task_id)
                links["decision_id"] = str(result.decision.id)
            await tx.execute_write(
                store_request_result_query(),
                {
                    "project_id": self._project_id,
                    "request_id": request_id,
                    "result_json": result.model_dump_json(),
                    **links,
                },
            )
            return result

        try:
            return await self._store.run_in_transaction(run_write_in_transaction)
        except _DecisionRefusedError as error:
            return result_type(recorded=False, error=error.code)
        except GraphStoreConstraintViolationError:
            try:
                return await self._store.run_in_transaction(run_write_in_transaction)
            except _DecisionRefusedError as error:
                return result_type(recorded=False, error=error.code)

    async def _ensure_schema(self) -> None:
        if self._schema_ready:
            return
        async with self._schema_lock:
            if self._schema_ready:
                return
            await self._store.register_labels(
                [
                    DECISION_LABEL,
                    SUPPORT_LABEL,
                    REQUEST_LABEL,
                    TASK_LABEL,
                    PROJECT_LABEL,
                ]
            )
            await self._store.register_relation_types(
                [MADE, HAS_SUPPORT, DEPENDS_ON, SUPERSEDES]
            )
            for label, properties in history_unique_constraints():
                await self._store.ensure_unique_constraint(
                    label=label, properties=properties
                )
            await self._store.ensure_fulltext_index(
                label=DECISION_LABEL, properties=DECISION_TEXT_PROPERTIES
            )
            self._schema_ready = True
