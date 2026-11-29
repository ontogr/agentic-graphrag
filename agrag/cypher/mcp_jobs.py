"""Cypher builders for MCP job records and their graph-scope write lease."""

from agrag.common.data_models.cutover_job import CUTOVER_JOB_LABEL
from agrag.common.data_models.mcp_job import MCP_JOB_LABEL
from agrag.cypher._job_fence import job_lock_clause


# Reserved lease identity. Graph-wide MCP writes hold this single lease, while
# document operations keep their own per-document leases for cutover recovery.
MCP_GRAPH_SCOPE_KEY = "__mcp_graph_scope__"


def mcp_job_upsert_query() -> str:
    """Build Cypher creating one job record under the caller's lease token.

    Returns:
        Parameterized Cypher expecting ``$id``, ``$kind``, ``$owner_scope``,
        ``$state``, ``$lease_expires_at`` and ``$created_at``.
    """
    return (
        f"MERGE (job:{MCP_JOB_LABEL} {{id: $id}}) "
        "ON CREATE SET job.kind = $kind, job.owner_scope = $owner_scope, "
        "job.state = $state, job.progress = '', "
        "job.cancellation_requested = false, job.lease_expires_at = $lease_expires_at, "
        "job.created_at = $created_at "
        "RETURN job.id AS id"
    )


def mcp_job_get_query() -> str:
    """Build Cypher reading one job for its owning scope."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL} {{id: $id}}) "
        "WHERE job.owner_scope = $owner_scope "
        "RETURN job.id AS id, job.kind AS kind, job.owner_scope AS owner_scope, "
        "job.state AS state, coalesce(job.progress, '') AS progress, "
        "coalesce(job.cancellation_requested, false) AS cancellation_requested, "
        "job.result AS result, job.error AS error, "
        "coalesce(job.lease_expires_at, 0) AS lease_expires_at"
    )


def mcp_job_progress_query() -> str:
    """Build Cypher advancing a job's progress under its lease token."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL} {{id: $id}}) "
        "WHERE job.lease_expires_at >= timestamp() "
        "AND job.state IN ['pending', 'running'] "
        "SET job.progress = $progress, job.state = 'running' "
        "RETURN job.id AS id"
    )


def mcp_job_cancel_query() -> str:
    """Build Cypher requesting cancellation for a job in the owning scope."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL} {{id: $id}}) "
        "WHERE job.owner_scope = $owner_scope "
        "AND job.state IN ['pending', 'running'] "
        "SET job.cancellation_requested = true "
        "RETURN job.id AS id"
    )


def mcp_job_finish_query() -> str:
    """Build Cypher finalizing a job only while its graph-scope lease is held."""
    return (
        f"MATCH (lock:{CUTOVER_JOB_LABEL} {{document_key: $scope_key}}) "
        f"{job_lock_clause('lock')}"
        "WHERE lock.lease_token = $lease_token "
        f"MATCH (job:{MCP_JOB_LABEL} {{id: $id}}) "
        "WHERE job.state IN ['pending', 'running'] "
        "SET job.state = $state, job.result = $result, job.error = $error, "
        "job.progress = '' "
        "RETURN job.id AS id"
    )


def mcp_job_renew_lease_query() -> str:
    """Build Cypher renewing the graph-scope lease while its token still holds."""
    return (
        f"MATCH (lock:{CUTOVER_JOB_LABEL} {{document_key: $scope_key}}) "
        "WHERE lock.lease_token = $lease_token "
        "SET lock.lease_expires_at = $lease_expires_at "
        "RETURN lock.id AS id"
    )


def mcp_job_mark_expired_query() -> str:
    """Build Cypher marking jobs whose lease expired before they finished."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL}) "
        "WHERE job.state IN ['pending', 'running'] "
        "AND coalesce(job.lease_expires_at, 0) < timestamp() "
        "SET job.state = 'interrupted', job.progress = '' "
        "RETURN job.id AS id"
    )


def mcp_job_release_lease_query() -> str:
    """Build Cypher releasing the graph-scope lease under its current token."""
    return (
        f"MATCH (lock:{CUTOVER_JOB_LABEL} {{document_key: $scope_key}}) "
        f"{job_lock_clause('lock')}"
        "WHERE lock.lease_token = $lease_token "
        "SET lock.status = 'done', lock.lease_expires_at = 0 "
        "RETURN lock.id AS id"
    )
