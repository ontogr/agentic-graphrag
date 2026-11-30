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


def mcp_job_fail_lost_lease_query() -> str:
    """Build Cypher failing a job whose graph-scope lease was taken from it.

    The lock now belongs to another holder, so this writes only the job record.
    """
    return (
        f"MATCH (job:{MCP_JOB_LABEL} {{id: $id}}) "
        "WHERE job.state IN ['pending', 'running'] "
        "SET job.state = 'failed', job.error = $error, job.progress = '' "
        "RETURN job.id AS id"
    )


def mcp_job_renew_lease_query() -> str:
    """Build Cypher renewing the graph-scope lease and its job's deadline.

    The job's lease expiry drives progress checks and startup recovery, so it
    must move with the lock. The update applies only while the token still
    holds and the job has not finished.
    """
    return (
        f"MATCH (lock:{CUTOVER_JOB_LABEL} {{document_key: $scope_key}}) "
        "WHERE lock.lease_token = $lease_token "
        "SET lock.lease_expires_at = $lease_expires_at "
        f"WITH lock MATCH (job:{MCP_JOB_LABEL} {{id: $id}}) "
        "WHERE job.state IN ['pending', 'running'] "
        "SET job.lease_expires_at = $lease_expires_at "
        "RETURN lock.id AS id"
    )


def mcp_job_steal_expired_lease_query() -> str:
    """Build Cypher taking over an expired graph-scope lease after a crash.

    A worker that dies mid-job leaves the shared lock pending with an expired
    lease. Recovery claims it under the new caller's token and resets the
    cutover fields, so a later job can start instead of seeing a live lease.

    Returns:
        Parameterized Cypher expecting ``$document_key``,
        ``$expected_lease_token``, ``$job_id``, ``$verb``, ``$lease_token``,
        ``$lease_expires_at``, ``$affected_entity_ids`` and ``$created_at``.
        Returns the new lease token when the claim applied, no row otherwise.
    """
    return (
        f"MATCH (lock:{CUTOVER_JOB_LABEL} {{document_key: $document_key}}) "
        f"{job_lock_clause('lock')}"
        "WHERE lock.lease_token = $expected_lease_token "
        "AND lock.lease_expires_at < timestamp() "
        "SET lock.id = $job_id, lock.status = 'pending', lock.verb = $verb, "
        "lock.lease_token = $lease_token, "
        "lock.lease_expires_at = $lease_expires_at, "
        "lock.affected_entity_ids = $affected_entity_ids, "
        "lock.created_at = $created_at, lock.commit_started = false, "
        "lock.commit_docs_applied = false, lock.commit_plan = null, "
        "lock.commit_replayed = 0, lock.parts_closed = null "
        "RETURN lock.lease_token AS lease_token"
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
