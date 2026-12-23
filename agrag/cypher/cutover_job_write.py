"""Cypher writes for the Cutover Job crash-recovery machine."""

from agrag.common.data_models.cutover_job import CUTOVER_JOB_LABEL
from agrag.common.data_models.graph_record import PENDING_JOB_ID_PROPERTY
from agrag.common.data_models.relation import QUOTES_PROPERTY
from agrag.cypher._job_fence import job_lock_clause
from agrag.cypher.entities import validate_identifier, validate_identifier_syntax
from agrag.cypher.relations import merge_quotes_clause


def acquire_lease_query(*, track_holder: bool = False) -> str:
    """Build Cypher tentatively creating a job node and returning its lease.

    Follows ``upsert_merge_alias_query``'s tentative-create shape: ``MERGE``
    on ``document_key`` (backed by the ``CutoverJob.document_key``
    uniqueness constraint) creates the node for the first claimant and
    matches it for everyone else, so concurrent acquirers converge instead
    of duplicating. The caller compares the returned ``lease_token``
    against its own: equality means it won the lease (created the node),
    anything else means a live job already holds it.

    Args:
        track_holder: Store and return the cutover holder's PID and hostname.

    Returns:
        Parameterized Cypher expecting $job_id, $document_key, $verb,
        $lease_token, $lease_expires_at (epoch milliseconds), $affected_entity_ids
        (list of string ids, snapshotted before any pending write), and
        $created_at. With holder tracking, expects $lease_pid and $lease_host.
        Returns the job id, lease token, status, whether its lease has expired,
        and the holder identity when tracking is enabled.
    """
    holder_set = (
        "job.lease_pid = $lease_pid, job.lease_host = $lease_host, "
        if track_holder
        else ""
    )
    holder_return = (
        ", job.lease_pid AS lease_pid, job.lease_host AS lease_host"
        if track_holder
        else ""
    )
    return (
        f"MERGE (job:{CUTOVER_JOB_LABEL} {{document_key: $document_key}}) "
        "ON CREATE SET job.id = $job_id, job.state = 'pending', "
        "job.verb = $verb, job.lease_token = $lease_token, "
        "job.lease_expires_at_ms = $lease_expires_at, "
        f"{holder_set}"
        "job.affected_entity_ids = $affected_entity_ids, "
        "job.created_at = $created_at "
        "RETURN job.id AS id, job.lease_token AS lease_token, job.state AS state, "
        f"job.lease_expires_at_ms < timestamp() AS lease_expired{holder_return}"
    )


def release_abandoned_leases_query() -> str:
    """Build Cypher expiring the leases of this process's abandoned pending jobs.

    Matches only pending or rolling-back jobs whose commit has not started, so
    a committed or cleaning job keeps its lease. The lease expiry is set to
    zero, which makes the job's next recovery claim or acquire see it as
    expired.

    Returns:
        Parameterized Cypher expecting $lease_tokens (a list of token strings).
        Returns the lease token of each job it released.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL}) "
        f"{job_lock_clause()}"
        "WHERE job.lease_token IN $lease_tokens "
        "AND job.state IN ['pending', 'rolling_back'] "
        "AND coalesce(job.commit_started, false) = false "
        "SET job.lease_expires_at_ms = 0 "
        "RETURN job.lease_token AS lease_token"
    )


def expire_dead_lease_query() -> str:
    """Expire an incomplete lease if it still has the observed fencing token."""
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.lease_token = $lease_token "
        "AND job.state IN ['pending', 'rolling_back', 'committed', 'cleaning'] "
        "SET job.lease_expires_at_ms = 0 "
        "RETURN job.id AS id"
    )


def steal_terminal_job_query(*, track_holder: bool = False) -> str:
    """Build Cypher taking over a job already in a terminal state.

    Matches a job for ``$document_key`` only when it is ``done`` or
    ``rolled_back``, meaning a previous run left the node behind, and
    resets it to pending under the caller's identity and token. A pending
    or rolling_back job with an expired lease never matches: its worker
    died while its tagged rows still exist, so the
    caller rolls it back first (see ``_acquire_lease``). Committed and
    cleaning jobs never match either: they are mid-roll-forward under the
    resume hook, and stealing one would fork the cleanup phase. The refusal
    count resets, so the new run cannot report the previous run's refusals.

    The steal adopts ``$job_id`` as well as ``$lease_token``: every later
    step of this job's run — commit, clean, done — fences on the new
    job's id, so a node still carrying the previous run's id would fence
    the whole run out at its first transition.

    Args:
        track_holder: Store the new cutover holder's PID and hostname.

    Returns:
        Parameterized Cypher expecting $job_id, $document_key, $verb,
        $expected_lease_token, $lease_token, $affected_entity_ids (the new
        run's snapshot, empty until the caller needs it), $created_at, and
        $lease_expires_at (epoch milliseconds). With holder tracking, expects
        $lease_pid and $lease_host. Returns the node's lease token when the
        steal succeeded, no row otherwise.
    """
    holder_set = (
        "job.lease_pid = $lease_pid, job.lease_host = $lease_host, "
        if track_holder
        else "job.lease_pid = null, job.lease_host = null, "
    )
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{document_key: $document_key}}) "
        f"{job_lock_clause()}"
        "WHERE job.lease_token = $expected_lease_token "
        "AND job.state IN ['done', 'rolled_back'] "
        "SET job.id = $job_id, job.state = 'pending', job.verb = $verb, "
        "job.lease_token = $lease_token, "
        f"{holder_set}"
        "job.lease_expires_at_ms = $lease_expires_at, "
        "job.affected_entity_ids = $affected_entity_ids, "
        "job.created_at = $created_at, job.commit_started = false, "
        "job.commit_docs_applied = false, job.commit_plan = null, "
        "job.commit_replayed = 0, job.parts_closed = null, "
        "job.refused_matches = 0 "
        "RETURN job.lease_token AS lease_token"
    )


def claim_job_query() -> str:
    """Build Cypher taking over an interrupted job for resume-on-open.

    The ``Graph.open()`` resume hook runs this after
    ``find_incomplete_jobs_query``: it flips one incomplete job to
    ``cleaning`` under a fresh fencing token if the job is committed
    (roll forward) or cleaning (a previous resume died mid-cleanup), and
    is refused for a pending job, which the caller rolls back instead —
    a pending job's worker may still be alive, so taking over its writes
    would fork the pipeline. The flip is fenced against the token read
    in the same query, so two simultaneous opens converge: exactly one
    claimant gets back its own token, and the loser sees no row and
    skips the job as claimed.

    Returns:
        Parameterized Cypher expecting $job_id, $expected_lease_token,
        $lease_token (the claimant's fresh token), $lease_expires_at,
        $lease_pid, and $lease_host.
        Returns the job's new status when the
        claim applied, no row when the job is pending or was claimed by
        another open first.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.state IN ['committed', 'cleaning'] "
        "AND job.lease_token = $expected_lease_token "
        "AND job.lease_expires_at_ms < timestamp() "
        "SET job.state = 'cleaning', job.lease_token = $lease_token, "
        "job.lease_expires_at_ms = $lease_expires_at, "
        "job.lease_pid = $lease_pid, job.lease_host = $lease_host "
        "RETURN job.state AS state"
    )


def claim_pending_job_query() -> str:
    """Claim an expired pending or rolling-back job before rollback.

    The recovery scan can become stale before it starts deleting pending
    graph writes. This compare-and-swap claim rechecks the
    pending or rolling-back status, original token, and expiry while holding
    the job lock,
    then gives recovery a fresh lease for the destructive phase.

    Returns:
        Parameterized Cypher expecting $job_id, $expected_lease_token,
        $lease_token, $lease_expires_at, $lease_pid, and $lease_host. Returns the
        job id when the claim applied, no row when another worker renewed or
        changed it.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.state IN ['pending', 'rolling_back'] "
        "AND coalesce(job.commit_started, false) = false "
        "AND job.lease_token = $expected_lease_token "
        "AND job.lease_expires_at_ms < timestamp() "
        "SET job.state = 'rolling_back', job.lease_token = $lease_token, "
        "job.lease_expires_at_ms = $lease_expires_at, "
        "job.lease_pid = $lease_pid, job.lease_host = $lease_host "
        "RETURN job.id AS id"
    )


def begin_rollback_query() -> str:
    """Move a pending job into rollback under the current lease token.

    A job whose commit has started is never rolled back: on a backend without
    multi-statement transactions part of the commit may already be applied, and
    recovery finishes it instead.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.lease_token = $lease_token AND job.state = 'pending' "
        "AND coalesce(job.commit_started, false) = false "
        "SET job.state = 'rolling_back' "
        "RETURN job.id AS id"
    )


def job_owner_live_query() -> str:
    """Check whether a Cutover Job can still commit or roll back its rows.

    A pending or rolling-back job whose lease has expired can no longer commit,
    so it reads as not live. A missing job node also reads as not live.

    Returns:
        Parameterized Cypher expecting $job_id. Returns one row with the boolean
        ``live``.
    """
    return (
        f"OPTIONAL MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        "RETURN coalesce(job.state IN ['pending', 'rolling_back'] "
        "AND job.lease_expires_at_ms >= timestamp(), false) AS live"
    )


def job_state_query() -> str:
    """Read a job's state, lease token, refused matches and commit progress.

    The commit fields tell a retry whether the commit mark persisted and how
    far the commit got. A missing mark reads as false and zero.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        "RETURN job.state AS state, job.lease_token AS lease_token, "
        "job.parts_closed AS parts_closed, "
        "coalesce(job.refused_matches, 0) AS refused_matches, "
        "coalesce(job.commit_started, false) AS commit_started, "
        "coalesce(job.commit_replayed, 0) AS commit_replayed, "
        "coalesce(job.commit_docs_applied, false) AS commit_docs_applied"
    )


def resume_commit_fence_query() -> str:
    """Build Cypher confirming a started commit still belongs to this worker.

    A resumed commit keeps the mark its first attempt set, so the fence
    checks the lease and the pending state without writing to the job.

    Returns:
        Parameterized Cypher expecting $job_id and $lease_token. Returns the
        job id when the lease is live and the commit has started, no row
        otherwise.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.lease_token = $lease_token "
        "AND job.lease_expires_at_ms >= timestamp() "
        "AND job.state = 'pending' AND job.commit_started = true "
        "RETURN job.id AS id"
    )


def record_docs_applied_query() -> str:
    """Mark a job's document writes applied.

    This is the last of the commit's document writes. Crash recovery skips the
    document writes of a job that has the mark. The closed-edge count is
    recorded by the close statement itself.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        "SET job.commit_docs_applied = true"
    )


def record_refused_matches_query() -> str:
    """Record how many pending matches the commit admission check refused."""
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        "SET job.refused_matches = $refused_matches"
    )


def add_component_seeds_query() -> str:
    """Build Cypher adding members to the seeds of the job that prunes entities.

    The job is found by the entities it may prune, so the pruning needs no job
    id. Each id appears once in the list, so running it again adds nothing.

    Returns:
        Parameterized Cypher expecting $entity_ids (the entities about to be
        deleted) and $seed_ids (a list of string ids, without duplicates).
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL}) "
        "WHERE job.state IN ['committed', 'cleaning'] "
        "AND any(entity_id IN coalesce(job.affected_entity_ids, []) "
        "WHERE entity_id IN $entity_ids) "
        "SET job.component_seed_ids = "
        "[seed IN coalesce(job.component_seed_ids, []) WHERE NOT seed IN $seed_ids] "
        "+ $seed_ids "
        "RETURN job.id AS id"
    )


def record_replay_progress_query() -> str:
    """Build Cypher recording how many deferred-write steps a commit has run.

    Crash recovery skips that many steps, so a write that is not safe to repeat
    (an accumulating count, for example) is not applied twice.

    Returns:
        Parameterized Cypher expecting $job_id and $replayed.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        "SET job.commit_replayed = $replayed"
    )


def begin_commit_query() -> str:
    """Build Cypher recording that a pending job has started its commit.

    The mark lets crash recovery tell a job that died before its commit began
    (roll it back) from one that died part way through the commit (finish it).
    It applies only under the same fence as ``commit_job_query``. It also
    stores ``$commit_plan``, the serialized document writes of the commit, so
    recovery can repeat the ones that had not finished. The component seeds
    and created entities are stored here too, so recovery can run the same
    cleanup when the worker dies before the flip.

    Returns:
        Parameterized Cypher expecting $job_id, $lease_token, $commit_plan
        (a JSON string), $component_seed_ids and $created_entity_ids (lists
        of string ids). Returns the job id when the mark was set, no row on
        fencing failure.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.lease_token = $lease_token "
        "AND job.lease_expires_at_ms >= timestamp() "
        "AND job.state = 'pending' "
        "SET job.commit_started = true, job.commit_plan = $commit_plan, "
        "job.commit_replayed = 0, "
        "job.component_seed_ids = $component_seed_ids, "
        "job.created_entity_ids = $created_entity_ids "
        "RETURN job.id AS id"
    )


def claim_commit_query() -> str:
    """Build Cypher taking over a pending job that died during its commit.

    Same compare-and-swap shape as ``claim_pending_job_query``, but the job
    stays pending: recovery finishes the commit instead of deleting the job's
    rows.

    Returns:
        Parameterized Cypher expecting $job_id, $expected_lease_token,
        $lease_token, $lease_expires_at (epoch milliseconds), $lease_pid, and
        $lease_host. Returns the job id when the claim applied, no row when
        another worker renewed or changed the job.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.state = 'pending' AND job.commit_started = true "
        "AND job.lease_token = $expected_lease_token "
        "AND job.lease_expires_at_ms < timestamp() "
        "SET job.lease_token = $lease_token, "
        "job.lease_expires_at_ms = $lease_expires_at, "
        "job.lease_pid = $lease_pid, job.lease_host = $lease_host "
        "RETURN job.id AS id"
    )


def commit_job_query() -> str:
    """Build Cypher flipping a job from pending to committed, fenced by lease.

    Follows ``set_embedding_query``'s compare-and-swap shape: the write
    applies only while the ``WHERE`` guard (caller's fencing token still
    current, job still pending, and lease still live) holds, so a worker
    that lost its lease cannot complete a stale commit even if it is still
    alive and slow.

    The flip also records ``$component_seed_ids`` and
    ``$created_entity_ids``, so the post-commit cleanup can rebuild the
    job's components and reconcile the entities it created against
    committed state after a crash.

    Returns:
        Parameterized Cypher expecting $job_id, $lease_token,
        $component_seed_ids (list of string ids, one per rebuilt
        component), and $created_entity_ids (list of string ids, the
        entities the job created). Returns the job id when the flip
        applied, no row on fencing failure.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.lease_token = $lease_token "
        "AND job.lease_expires_at_ms >= timestamp() "
        "AND job.state = 'pending' "
        "SET job.state = 'committed', job.commit_started = false, "
        "job.commit_docs_applied = false, "
        "job.commit_replayed = 0, "
        "job.component_seed_ids = $component_seed_ids, "
        "job.created_entity_ids = $created_entity_ids "
        "RETURN job.id AS id"
    )


def clear_pending_node_tags_query(label: str) -> str:
    """Build Cypher clearing the pending tag off a job's nodes with ``label``.

    Runs once per label in ``PENDING_TAGGED_NODE_LABELS``, inside the same
    transaction as ``commit_job_query``: the commit flip and the tag removal
    land atomically, so a crash between them is impossible. The label in the
    ``MATCH`` lets the per-label pending index serve the lookup. The vector
    indexes read node properties, so they see this same removal.

    Args:
        label: The node label. Must be a well-formed identifier; the
            candidate label is accepted.

    Returns:
        Parameterized Cypher expecting $job_id. Returns ``cleared``, the
        number of nodes whose tag was removed.

    Raises:
        ValueError: ``label`` is not a well-formed identifier.
    """
    safe_label = validate_identifier_syntax(label)
    return (
        f"MATCH (n:{safe_label}) WHERE n.{PENDING_JOB_ID_PROPERTY} = $job_id "
        f"REMOVE n.{PENDING_JOB_ID_PROPERTY} "
        "RETURN count(n) AS cleared"
    )


def clear_pending_relation_tags_query(rel_type: str) -> str:
    """Build Cypher clearing the pending tag off a job's relationships.

    Runs in the same commit transaction as ``clear_pending_node_tags_query``.

    Args:
        rel_type: The relationship type. Must be a safe identifier.

    Returns:
        Parameterized Cypher expecting $job_id. Returns ``cleared``, the
        number of relationships whose tag was removed.

    Raises:
        ValueError: ``rel_type`` is not a safe identifier.
    """
    safe_type = validate_identifier(rel_type)
    return (
        f"MATCH ()-[r:{safe_type}]->() WHERE r.{PENDING_JOB_ID_PROPERTY} = $job_id "
        f"REMOVE r.{PENDING_JOB_ID_PROPERTY} "
        "RETURN count(r) AS cleared"
    )


def fold_pending_relations_query(rel_type: str) -> str:
    """Build Cypher folding a job's new relations into committed ones.

    A job writes a new relation under a job-scoped id and records the
    canonical id on it. When a committed relation with the canonical id
    exists, the job's chunk ids join it and the job's copy is deleted. The
    committed relation also takes the higher confidence of the two, where a
    missing value keeps the other one, and the union of both extractor lists.
    Its quotes keep one entry per chunk: the job's quote of a chunk replaces
    the committed quote of that chunk.

    Args:
        rel_type: The relationship type. Validated before it is formatted.

    Returns:
        Parameterized Cypher expecting ``$job_id``. Returns the folded count.

    Raises:
        ValueError: ``rel_type`` is not a safe identifier.
    """
    safe_type = validate_identifier(rel_type)
    quotes_merge = merge_quotes_clause(
        "c",
        f"coalesce(c.{QUOTES_PROPERTY}, [])",
        f"coalesce(r.{QUOTES_PROPERTY}, [])",
    )
    return (
        f"MATCH (a)-[r:{safe_type}]->(b) "
        f"WHERE r.{PENDING_JOB_ID_PROPERTY} = $job_id AND r._canonical_id IS NOT NULL "
        f"MATCH (a)-[c:{safe_type} {{id: r._canonical_id}}]->(b) "
        f"WHERE c.{PENDING_JOB_ID_PROPERTY} IS NULL "
        "SET c.source_chunk_ids = [x IN coalesce(c.source_chunk_ids, []) "
        "WHERE NOT x IN coalesce(r.source_chunk_ids, [])] "
        "+ coalesce(r.source_chunk_ids, []) "
        "SET c.confidence = CASE "
        "WHEN c.confidence IS NULL THEN r.confidence "
        "WHEN r.confidence IS NULL THEN c.confidence "
        "WHEN c.confidence > r.confidence THEN c.confidence "
        "ELSE r.confidence END "
        "SET c.extractors = CASE "
        "WHEN size(coalesce(c.extractors, [])) = 0 "
        "AND size(coalesce(r.extractors, [])) = 0 THEN null "
        "ELSE [x IN coalesce(c.extractors, []) "
        "WHERE NOT x IN coalesce(r.extractors, [])] "
        "+ coalesce(r.extractors, []) END "
        f"{quotes_merge} "
        "DELETE r RETURN count(r) AS folded"
    )


def promote_pending_relations_query(rel_type: str) -> str:
    """Build Cypher giving a job's remaining new relations their canonical id.

    Args:
        rel_type: The relationship type. Validated before it is formatted.

    Returns:
        Parameterized Cypher expecting ``$job_id``. Returns the promoted count.

    Raises:
        ValueError: ``rel_type`` is not a safe identifier.
    """
    safe_type = validate_identifier(rel_type)
    return (
        f"MATCH ()-[r:{safe_type}]->() "
        f"WHERE r.{PENDING_JOB_ID_PROPERTY} = $job_id AND r._canonical_id IS NOT NULL "
        "SET r.id = r._canonical_id REMOVE r._canonical_id "
        "RETURN count(r) AS promoted"
    )


def delete_pending_relations_query(rel_type: str) -> str:
    """Build Cypher deleting the relationships a job tagged.

    A job writes only relationships it created, so every relationship
    carrying its tag is one it created and is deleted.

    Args:
        rel_type: The relationship type. Must be a safe identifier.

    Returns:
        Parameterized Cypher expecting $job_id. Returns ``deleted``, the
        number of relationships removed.

    Raises:
        ValueError: ``rel_type`` is not a safe identifier.
    """
    safe_type = validate_identifier(rel_type)
    return (
        f"MATCH ()-[r:{safe_type}]->() "
        f"WHERE r.{PENDING_JOB_ID_PROPERTY} = $job_id "
        "DELETE r RETURN count(r) AS deleted"
    )


def delete_pending_nodes_query(label: str) -> str:
    """Build Cypher deleting the nodes a job created with ``label``.

    ``DETACH DELETE`` also removes every relationship on the node, tagged or
    not.

    Args:
        label: The node label. Must be a well-formed identifier; the
            candidate label is accepted.

    Returns:
        Parameterized Cypher expecting $job_id. Returns ``deleted``, the
        number of nodes removed.

    Raises:
        ValueError: ``label`` is not a well-formed identifier.
    """
    safe_label = validate_identifier_syntax(label)
    return (
        f"MATCH (n:{safe_label}) WHERE n.{PENDING_JOB_ID_PROPERTY} = $job_id "
        "DETACH DELETE n RETURN count(n) AS deleted"
    )


def start_cleaning_query() -> str:
    """Build Cypher moving a committed job into cleaning, fenced by lease.

    Same compare-and-swap shape as ``commit_job_query``: only the current
    lease holder that committed the job may start its cleanup. The lease
    expiry is left as the holder last renewed it: cleanup is live work, so
    resetting it to now would make a running job look abandoned and let a
    concurrent resume take it over.

    Returns:
        Parameterized Cypher expecting $job_id and $lease_token. Returns
        the job id when the transition applied, no row otherwise.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.lease_token = $lease_token "
        "AND job.lease_expires_at_ms >= timestamp() "
        "AND job.state = 'committed' "
        "SET job.state = 'cleaning' "
        "RETURN job.id AS id"
    )


def renew_lease_query() -> str:
    """Build Cypher extending a live job's lease, fenced by its token.

    Applies in every non-terminal phase (pending, rolling_back, committed,
    cleaning) only
    while the lease remains live and the caller's fencing token is still
    current, so a worker that lost its lease cannot revive it.

    Returns:
        Parameterized Cypher expecting $job_id, $lease_token, and
        $lease_expires_at (epoch milliseconds). Returns the job id when the
        lease was extended, no row on fencing failure.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.lease_token = $lease_token "
        "AND job.lease_expires_at_ms >= timestamp() "
        "AND job.state IN ['pending', 'rolling_back', 'committed', 'cleaning'] "
        "SET job.lease_expires_at_ms = $lease_expires_at "
        "RETURN job.id AS id"
    )


def finish_cleaning_query() -> str:
    """Build Cypher marking a job done after its cleanup phase completes.

    Same compare-and-swap shape as ``commit_job_query``: only the current
    lease holder that started cleaning may finish it.

    Returns:
        Parameterized Cypher expecting $job_id and $lease_token. Returns
        the job id when the transition applied, no row otherwise.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.lease_token = $lease_token "
        "AND job.lease_expires_at_ms >= timestamp() "
        "AND job.state = 'cleaning' "
        "SET job.state = 'done', job.commit_plan = null "
        "RETURN job.id AS id"
    )


def lock_rolling_back_job_query() -> str:
    """Lock a rolling-back job's node and confirm its fencing token.

    Takes the job's write lock before reading the token, so the rollback
    transaction waits out any concurrent lease change instead of racing it.
    Run it first in the rollback transaction, before the per-label deletes.

    Returns:
        Parameterized Cypher expecting $job_id and $lease_token. Returns the
        job id when the job is still ``rolling_back`` under that token, no
        row otherwise.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        f"{job_lock_clause()}"
        "WHERE job.lease_token = $lease_token AND job.state = 'rolling_back' "
        "RETURN job.id AS id"
    )


def rollback_job_query() -> str:
    """Delete a rolling-back job's node under its lease token.

    Removes only the job node. The job's tagged nodes and relationships are
    removed by the per-label and per-type statements in the same
    transaction, so this runs last and the job node stays as the fence
    until then.

    Returns:
        Parameterized Cypher expecting $job_id and $lease_token. Returns one
        row with ``id`` when the fence holds, no row otherwise.
    """
    return (
        f"MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        "WHERE job.lease_token = $lease_token AND job.state = 'rolling_back' "
        "DETACH DELETE job "
        "RETURN $job_id AS id"
    )
