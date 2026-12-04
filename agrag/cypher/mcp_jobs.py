"""Cypher builders for MCP job records and their graph-scope write lease."""

from agrag.common.data_models.cutover_job import CUTOVER_JOB_LABEL
from agrag.common.data_models.mcp_job import MCP_JOB_LABEL
from agrag.cypher._job_fence import job_lock_clause


# Reserved lease identity. Graph-wide MCP writes hold this single lease, while
# document operations keep their own per-document leases for cutover recovery.
MCP_GRAPH_SCOPE_KEY = "__mcp_graph_scope__"


def mcp_job_upsert_query(*, waiting: bool = False) -> str:
    """Build Cypher creating one job record under the caller's lease token.

    Returns:
        Parameterized Cypher expecting ``$id``, ``$kind``, ``$document_keys``,
        ``$state``, ``$lease_expires_at`` and ``$created_at``. Waiting jobs
        also supply ``$waiting_work`` and ``$snapshot_bytes``.
    """
    payload = (
        ", job.waiting_work = $waiting_work, job.snapshot_bytes = $snapshot_bytes"
        if waiting
        else ""
    )
    return (
        f"MERGE (job:{MCP_JOB_LABEL} {{job_id: $id}}) "
        "ON CREATE SET job.kind = $kind, job.document_keys = $document_keys, "
        "job.state = $state, job.progress = '', "
        "job.cancellation_requested = false, "
        "job.lease_expires_at_ms = $lease_expires_at, "
        f"job.created_at = $created_at{payload} "
        "RETURN job.job_id AS job_id"
    )


def mcp_job_waiting_summary_query() -> str:
    """Build Cypher counting waiting jobs and their document snapshot bytes."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL}) WHERE job.state = 'waiting' "
        "RETURN count(job) AS count, coalesce(sum(job.snapshot_bytes), 0) AS bytes"
    )


def mcp_job_first_waiting_query() -> str:
    """Build Cypher reading the next waiting job in creation order."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL}) WHERE job.state = 'waiting' "
        "RETURN job.job_id AS job_id, job.kind AS kind, "
        "job.waiting_work AS waiting_work "
        "ORDER BY job.created_at, job.job_id LIMIT 1"
    )


def mcp_job_waiting_document_query() -> str:
    """Build Cypher finding a waiting job for a single document key."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL}) WHERE job.state = 'waiting' "
        "AND job.document_keys = $document_keys RETURN job.job_id AS job_id LIMIT 1"
    )


def mcp_job_promote_query() -> str:
    """Build Cypher assigning a waiting job its newly acquired lease deadline."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL} {{job_id: $id}}) WHERE job.state = 'waiting' "
        "SET job.state = 'pending', job.lease_expires_at_ms = $lease_expires_at "
        "RETURN job.job_id AS job_id"
    )


def mcp_job_fail_waiting_query() -> str:
    """Build Cypher failing all waiting jobs and discarding their snapshots."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL}) WHERE job.state = 'waiting' "
        "SET job.state = 'failed', job.error = $error, "
        "job.waiting_work = null, job.snapshot_bytes = null"
    )


def mcp_job_get_query() -> str:
    """Build Cypher reading one job by id."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL} {{job_id: $id}}) "
        "RETURN job.job_id AS job_id, job.kind AS kind, "
        "job.document_keys AS document_keys, "
        "job.state AS state, coalesce(job.progress, '') AS progress, "
        "coalesce(job.cancellation_requested, false) AS cancellation_requested, "
        "job.result AS result, job.error AS error, "
        "coalesce(job.lease_expires_at_ms, 0) AS lease_expires_at_ms"
    )


def mcp_job_progress_query() -> str:
    """Build Cypher advancing a job's progress under its lease token."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL} {{job_id: $id}}) "
        "WHERE job.lease_expires_at_ms >= timestamp() "
        "AND job.state IN ['pending', 'running'] "
        "SET job.progress = $progress, job.state = 'running' "
        "RETURN job.job_id AS job_id"
    )


def mcp_job_cancel_query() -> str:
    """Build Cypher cancelling a waiting job or requesting it stop at a safe point."""
    return (
        f"MATCH (job:{MCP_JOB_LABEL} {{job_id: $id}}) "
        "WHERE job.state IN ['waiting', 'pending', 'running'] "
        "SET job.waiting_work = CASE WHEN job.state = 'waiting' THEN null "
        "ELSE job.waiting_work END, "
        "job.snapshot_bytes = CASE WHEN job.state = 'waiting' THEN null "
        "ELSE job.snapshot_bytes END, "
        "job.state = CASE WHEN job.state = 'waiting' THEN 'cancelled' "
        "ELSE job.state END, "
        "job.cancellation_requested = true "
        "RETURN job.job_id AS job_id"
    )


def mcp_job_finish_query() -> str:
    """Build Cypher finalizing a job and releasing its graph-scope lease.

    The job and the lease change in one write, so a reader that sees the final
    state of the job also sees the lease free for the next job.
    """
    return (
        f"MATCH (lock:{CUTOVER_JOB_LABEL} {{document_key: $scope_key}}) "
        f"{job_lock_clause('lock')}"
        "WHERE lock.lease_token = $lease_token "
        f"MATCH (job:{MCP_JOB_LABEL} {{job_id: $id}}) "
        "WHERE job.state IN ['pending', 'running'] "
        "SET job.state = $state, job.result = $result, job.error = $error, "
        "job.progress = '', job.waiting_work = null, job.snapshot_bytes = null, "
        "lock.state = 'done', lock.lease_expires_at_ms = 0 "
        "RETURN job.job_id AS job_id"
    )


def mcp_job_fail_lost_lease_query() -> str:
    """Build Cypher failing a job whose graph-scope lease was taken from it.

    The lock now belongs to another holder, so this writes only the job record.
    """
    return (
        f"MATCH (job:{MCP_JOB_LABEL} {{job_id: $id}}) "
        "WHERE job.state IN ['pending', 'running'] "
        "SET job.state = 'failed', job.error = $error, job.progress = '', "
        "job.waiting_work = null, job.snapshot_bytes = null "
        "RETURN job.job_id AS job_id"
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
        "SET lock.lease_expires_at_ms = $lease_expires_at "
        f"WITH lock MATCH (job:{MCP_JOB_LABEL} {{job_id: $id}}) "
        "WHERE job.state IN ['pending', 'running'] "
        "SET job.lease_expires_at_ms = $lease_expires_at "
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
        "AND lock.lease_expires_at_ms < timestamp() "
        "SET lock.id = $job_id, lock.state = 'pending', lock.verb = $verb, "
        "lock.lease_token = $lease_token, "
        "lock.lease_expires_at_ms = $lease_expires_at, "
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
        "AND coalesce(job.lease_expires_at_ms, 0) < timestamp() "
        "SET job.state = 'interrupted', job.progress = '', "
        "job.waiting_work = null, job.snapshot_bytes = null "
        "RETURN job.job_id AS job_id"
    )


def mcp_job_release_lease_query() -> str:
    """Build Cypher releasing the graph-scope lease under its current token."""
    return (
        f"MATCH (lock:{CUTOVER_JOB_LABEL} {{document_key: $scope_key}}) "
        f"{job_lock_clause('lock')}"
        "WHERE lock.lease_token = $lease_token "
        "SET lock.state = 'done', lock.lease_expires_at_ms = 0 "
        "RETURN lock.id AS id"
    )
