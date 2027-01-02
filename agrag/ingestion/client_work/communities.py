"""List and apply client-written community reports."""

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from agrag.common.data_models.client_enrichment import (
    ItemOutcome,
    ItemStatus,
    PendingItem,
)
from agrag.common.data_models.community import Community
from agrag.common.data_models.graph_schema import GraphSchema
from agrag.common.data_models.stage_failure import StageFailure
from agrag.common.data_models.vector_record import VectorKind, VectorTarget
from agrag.common.fingerprint import fingerprint_of
from agrag.cypher.client_enrichment import (
    apply_community_report_query,
    community_by_id_query,
    lock_community_report_inputs_query,
    pending_communities_query,
)
from agrag.embedding.base import Embedder
from agrag.graphdb.base import GraphStore, GraphStoreTransaction
from agrag.graphdb.entities import load_entities
from agrag.ingestion.community import (
    _DEFAULT_MAX_MEMBERS_PER_PROMPT,
    _DEFAULT_MAX_RELATIONS_PER_PROMPT,
    _entity_summary,
    _relation_summaries_for,
    embed_communities,
    fetch_group_edges,
)
from agrag.ingestion.vector_sync import VectorSync


class CommunityReportResult(BaseModel):
    """A client report for one pending community."""

    model_config = ConfigDict(extra="forbid")

    title: str
    summary: str
    rating: float = Field(ge=0.0, le=10.0)
    rating_explanation: str
    findings: list[str] = Field(default_factory=list)


def _outcome(item_id: str, status: ItemStatus, error: str = "") -> ItemOutcome:
    """Build one apply outcome."""
    return {"item_id": item_id, "status": status, "error": error}


def _stored_report_matches(
    row: Mapping[str, Any], report: CommunityReportResult
) -> bool:
    """Return whether the stored report fields equal a submitted report."""
    return (
        row.get("title") == report.title
        and row.get("summary") == report.summary
        and row.get("rating") == report.rating
        and row.get("rating_explanation") == report.rating_explanation
        and list(row.get("findings") or []) == report.findings
    )


async def _report_facts(
    graph_store: GraphStore | GraphStoreTransaction,
    community_id: str,
    member_ids: list[str],
    schema: GraphSchema,
) -> dict[str, object]:
    """Collect the member and relation summaries a report is written from."""
    parsed_members: list[UUID] = []
    for member_id in member_ids:
        try:
            parsed_members.append(UUID(str(member_id)))
        except ValueError:
            continue
    entities = await load_entities(graph_store, parsed_members)
    edges, _ = await fetch_group_edges(graph_store, schema=schema)
    prompt_community = Community(
        id=UUID(community_id),
        title="",
        summary="",
        rating=0.0,
        rating_explanation="",
        member_ids=parsed_members,
    )
    entity_summaries = [
        _entity_summary(entities[member_id], schema)
        for member_id in parsed_members[:_DEFAULT_MAX_MEMBERS_PER_PROMPT]
        if member_id in entities
    ]
    relation_summaries = _relation_summaries_for(
        prompt_community,
        edges,
        entities,
        max_relations=_DEFAULT_MAX_RELATIONS_PER_PROMPT,
    )
    return {
        "community_id": community_id,
        "member_ids": member_ids,
        "entity_summaries": entity_summaries,
        "relation_summaries": relation_summaries,
    }


async def list_pending_communities(
    graph_store: GraphStore, *, limit: int, schema: GraphSchema
) -> list[PendingItem]:
    """List communities whose report a client should write.

    Args:
        graph_store: Store to read.
        limit: Maximum number of communities to return.
        schema: Active schema, used to build the report's type context.

    Returns:
        Items ordered by community id.
    """
    rows = await graph_store.execute_read(pending_communities_query(), {"limit": limit})
    items: list[PendingItem] = []
    for row in rows:
        community_id = str(row["community_id"])
        member_ids = [str(member_id) for member_id in row.get("member_ids") or []]
        facts = await _report_facts(graph_store, community_id, member_ids, schema)
        items.append(
            {
                "item_id": community_id,
                "content_version": fingerprint_of(facts),
                "input": facts,
            }
        )
    return items


async def _mirror_committed(
    vector_sync: VectorSync | None, target: VectorTarget
) -> list[StageFailure]:
    """Re-embed one committed community in the external store when one is set.

    Returns:
        The failures of the copy. Sending the same report again repeats the copy.
    """
    if vector_sync is None:
        return []
    return await vector_sync.sync_committed([target])


async def apply_community_report(  # noqa: PLR0911
    graph_store: GraphStore,
    *,
    item_id: str,
    content_version: str,
    output: object,
    embedder: Embedder,
    schema: GraphSchema,
    vector_sync: VectorSync | None = None,
) -> ItemOutcome:
    """Apply one client report and refresh the community embedding.

    Args:
        graph_store: Store holding the community.
        item_id: Community id.
        content_version: Version the client saw when it listed the item.
        output: The client's result, validated here before any write.
        embedder: Local embedder used for the refreshed report text.
        schema: Active schema, used to rebuild the report's type context.
        vector_sync: Mirrors the applied report into the external vector store
            when set.

    Returns:
        The durable outcome for this item.
    """
    try:
        UUID(item_id)
    except ValueError:
        return _outcome(item_id, ItemStatus.NOT_FOUND, "unknown community id")
    try:
        result = CommunityReportResult.model_validate(output)
    except Exception as exc:  # noqa: BLE001
        return _outcome(
            item_id,
            ItemStatus.FAILED,
            f"report needs title, summary, rating between 0 and 10, "
            f"rating_explanation and findings: {exc}",
        )

    rows = await graph_store.execute_read(
        community_by_id_query(), {"community_id": item_id}
    )
    if not rows:
        return _outcome(item_id, ItemStatus.NOT_FOUND, "the community no longer exists")
    row = rows[0]
    member_ids = [str(member_id) for member_id in row.get("member_ids") or []]
    facts = await _report_facts(graph_store, item_id, member_ids, schema)
    if fingerprint_of(facts) != content_version:
        return _outcome(item_id, ItemStatus.STALE, "the community's inputs changed")
    if row["report_source"] == "client":
        if _stored_report_matches(row, result):
            outcome = _outcome(item_id, ItemStatus.UNCHANGED)
            outcome["failures"] = await _mirror_committed(
                vector_sync, VectorTarget(kind=VectorKind.COMMUNITY, id=UUID(item_id))
            )
            return outcome
        return _outcome(
            item_id,
            ItemStatus.FAILED,
            "this community already has a different client report",
        )
    if row["report_source"] != "pending":
        return _outcome(item_id, ItemStatus.STALE, "the community is no longer pending")

    community = Community(
        id=UUID(item_id),
        title=result.title,
        summary=result.summary,
        rating=result.rating,
        rating_explanation=result.rating_explanation,
        findings=result.findings,
        member_ids=[UUID(member_id) for member_id in member_ids],
        report_source="client",
    )
    failures = await embed_communities([community], embedder=embedder)
    if community.embedding is None:
        reason = failures[0].error_message if failures else "no vector was produced"
        return _outcome(item_id, ItemStatus.FAILED, f"embedding failed: {reason}")

    async def write_report(tx: GraphStoreTransaction) -> ItemOutcome:
        await tx.execute_write(
            lock_community_report_inputs_query(), {"community_id": item_id}
        )
        current = await tx.execute_read(
            community_by_id_query(), {"community_id": item_id}
        )
        if not current:
            return _outcome(item_id, ItemStatus.STALE, "the community's inputs changed")
        current_members = [str(value) for value in current[0].get("member_ids") or []]
        facts = await _report_facts(tx, item_id, current_members, schema)
        if fingerprint_of(facts) != content_version:
            return _outcome(item_id, ItemStatus.STALE, "the community's inputs changed")
        written = await tx.execute_write(
            apply_community_report_query(tx.vector_value("$vector")),
            {
                "community_id": item_id,
                "title": result.title,
                "summary": result.summary,
                "rating": result.rating,
                "rating_explanation": result.rating_explanation,
                "findings": result.findings,
                "vector": community.embedding,
            },
        )
        if not written or not written[0].get("updated"):
            return _outcome(
                item_id, ItemStatus.STALE, "the report was applied concurrently"
            )
        return _outcome(item_id, ItemStatus.APPLIED)

    outcome = await graph_store.run_in_transaction(write_report)
    if outcome["status"] != ItemStatus.APPLIED:
        return outcome
    outcome["failures"] = await _mirror_committed(
        vector_sync, VectorTarget(kind=VectorKind.COMMUNITY, id=UUID(item_id))
    )
    return outcome
