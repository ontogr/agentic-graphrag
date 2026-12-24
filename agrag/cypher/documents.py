"""Cypher reads and writes for persisted Document nodes."""

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.cutover_job import CUTOVER_JOB_LABEL
from agrag.common.data_models.decision import HAS_SUPPORT
from agrag.common.data_models.document import DOCUMENT_LABEL
from agrag.common.data_models.structure import (
    DOCUMENT_ACTIVATION_LABEL,
    FIGURE_LABEL,
    HAS_ACTIVATION,
    HAS_PART,
    SECTION_LABEL,
    TABLE_LABEL,
)
from agrag.common.data_models.task import HISTORY_RECORD_PROPERTY
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL, validate_identifier
from agrag.cypher.relations import remove_quotes_clause


def document_scope_query() -> str:
    """Build the read that resolves scope keys and folder prefixes to documents.

    Returns:
        Parameterized Cypher expecting ``$exact_ids`` (document node ids for
        exact keys) and ``$prefixes`` (folder prefixes). Each row holds a
        matching document's ``id`` and ``document_key``.
    """
    return (
        f"MATCH (d:{validate_identifier(DOCUMENT_LABEL)}) "
        "WHERE d.id IN $exact_ids "
        "OR any(prefix IN $prefixes WHERE d.document_key STARTS WITH prefix) "
        "RETURN d.id AS id, d.document_key AS key"
    )


def find_document_query() -> str:
    """Build Cypher reading one Document node by its stable key.

    Returns:
        Parameterized Cypher expecting ``$document_key``. Returns the node's
        ``id``, ``current_content_hash``, ``title``, ``uri``, ``metadata``,
        ``published_at`` and ``content_date``.
        Skips a node an in-flight job
        wrote, so an uncommitted hash never counts as the current one.
    """
    return (
        f"MATCH (n:{NODE_IDENTITY_LABEL}:Document {{document_key: $document_key}}) "
        f"WHERE {pending_filter_clause('n')} "
        "RETURN n.id AS id, n.current_content_hash AS current_content_hash, "
        "n.title AS title, n.uri AS uri, n.metadata AS metadata, "
        "n.published_at AS published_at, "
        "n.content_date AS content_date"
    )


def lock_current_document_query() -> str:
    """Build Cypher that locks and reads a document's current version."""
    return (
        f"MATCH (doc:{NODE_IDENTITY_LABEL}:Document {{id: $id}}) "
        "SET doc._agrag_decision_lock = true "
        "REMOVE doc._agrag_decision_lock "
        "RETURN doc.current_content_hash AS hash, "
        "doc.activation_sequence AS sequence"
    )


def update_document_metadata_query() -> str:
    """Build Cypher to replace the stored title, metadata and dates.

    Also stamps ``header_changed_at`` with ``$updated_at``, so a read can tell
    whether a header value changed after a decision cited the document.
    """
    return (
        f"MATCH (n:{NODE_IDENTITY_LABEL}:Document {{id: $document_node_id}}) "
        "SET n.title = $title, n.metadata = $metadata, n.published_at = $published_at, "
        "n.content_date = $content_date, n.updated_at = $updated_at, "
        "n.header_changed_at = $updated_at "
        "RETURN n.id AS id"
    )


def retire_document_version_query() -> str:
    """Build Cypher clearing the current content hash after source deletion."""
    return (
        f"MATCH (n:{NODE_IDENTITY_LABEL}:Document {{id: $document_node_id}}) "
        "SET n.current_content_hash = null "
        "RETURN n.id AS id"
    )


def current_run_record_query() -> str:
    """Build Cypher reading the run record of a document's current chunks.

    Follows only open ``HAS_PART`` edges to committed chunks, so a version a
    pending job wrote is never read as the current one. The chunk of the
    newest open version is read first.

    Returns:
        Parameterized Cypher expecting ``$document_key``. Returns at most one
        row with ``version_id`` (from the open edge), ``chunker_hash``,
        ``schema_fingerprint`` and ``extraction_fingerprint``. No row means the
        document has no open chunk.
    """
    return (
        f"MATCH (d:{NODE_IDENTITY_LABEL}:Document {{document_key: $document_key}})"
        f"-[p:{HAS_PART}]->(c:{NODE_IDENTITY_LABEL}:Chunk) "
        f"WHERE p.invalid_at IS NULL AND {pending_filter_clause('p')} "
        f"AND {pending_filter_clause('c')} "
        "RETURN p.version_id AS version_id, "
        "c.chunker_hash AS chunker_hash, "
        "c.schema_fingerprint AS schema_fingerprint, "
        "c.extraction_fingerprint AS extraction_fingerprint "
        "ORDER BY p.valid_at DESC LIMIT 1"
    )


def set_chunk_extraction_fingerprint_query() -> str:
    """Build Cypher stamping existing chunks with a new extraction fingerprint.

    The in-place re-extract keeps the chunk nodes, so it cannot write the new
    stamp with the chunk upsert: a pending write over a committed node cannot
    be undone. The cutover job runs this inside its commit transaction.

    Returns:
        Parameterized Cypher expecting ``$chunk_ids`` (a list of id strings) and
        ``$extraction_fingerprint``. Returns the number of chunks stamped.
    """
    return (
        f"MATCH (c:{NODE_IDENTITY_LABEL}:Chunk) WHERE c.id IN $chunk_ids "
        "SET c.extraction_fingerprint = $extraction_fingerprint "
        "RETURN count(c) AS stamped"
    )


def record_activation_query() -> str:
    """Build Cypher recording one committed change to a document.

    Increments the document's ``activation_sequence`` and creates a
    ``DocumentActivation`` node that carries the new value, linked to the
    document by ``HAS_ACTIVATION``. The cutover job runs it in its commit
    transaction, so a record exists exactly when its change is committed.

    The record id is the caller's, so a commit that is repeated after a crash
    names the same record. When the document already has a record with ``$id``,
    the query changes nothing and returns no row, so the sequence is not
    incremented twice.

    Returns:
        Parameterized Cypher expecting ``$document_node_id``, ``$id``,
        ``$document_key``, ``$verb``, ``$content_hash``,
        ``$previous_content_hash``, ``$version_id``, ``$activated_at`` and
        ``$job_id``. ``$activated_at`` is an ISO-8601 string stored as given.
        Null hashes and version ids are left unset on the node. Returns the new
        ``activation_sequence`` on the first run, and no row when the record exists
        or the document is absent.
    """
    return (
        f"MATCH (d:{NODE_IDENTITY_LABEL}:Document {{id: $document_node_id}}) "
        f"OPTIONAL MATCH (d)-[:{HAS_ACTIVATION}]->"
        f"(existing:{NODE_IDENTITY_LABEL}:{DOCUMENT_ACTIVATION_LABEL} {{id: $id}}) "
        "WITH d, existing WHERE existing IS NULL "
        "SET d.activation_sequence = coalesce(d.activation_sequence, 0) + 1 "
        "WITH d "
        f"CREATE (d)-[:{HAS_ACTIVATION}]->"
        f"(a:{NODE_IDENTITY_LABEL}:{DOCUMENT_ACTIVATION_LABEL} {{"
        "id: $id, document_key: $document_key, verb: $verb, "
        "content_hash: $content_hash, "
        "previous_content_hash: $previous_content_hash, "
        "version_id: $version_id, activation_sequence: d.activation_sequence, "
        "activated_at: $activated_at, job_id: $job_id}) "
        "RETURN a.activation_sequence AS activation_sequence"
    )


def flag_decisions_for_activation_query() -> str:
    """Build a project-independent direct flag for one committed activation.

    A decision is flagged when it cites the document through a current support,
    or when it read the document without citing it and recorded a version
    that this activation replaces or removes (``consulted_refs`` holds
    ``document_node_id:activation_sequence`` entries). A cited match gives the
    reason ``source_changed`` or ``source_removed``. A read-only match gives
    ``consulted_source_changed``.

    Each decision records the activation that flagged it, and its project's
    review epoch moves only on the first flag from that activation. A repeated
    run therefore leaves the epoch as the first run left it.
    """
    return (
        f"MATCH (doc:Document)-[:{HAS_ACTIVATION}]->"
        f"(a:{DOCUMENT_ACTIVATION_LABEL} {{id: $activation_id}}) "
        f"MATCH (d:Decision {{{HISTORY_RECORD_PROPERTY}: true, "
        "state: 'active'}) "
        f"OPTIONAL MATCH (d)-[:{HAS_SUPPORT}]->"
        f"(s:DecisionSupport {{{HISTORY_RECORD_PROPERTY}: true, "
        "kind: 'document', current: true}) "
        "WHERE s.document_node_id = doc.id "
        "AND (a.verb IN ['delete', 'purge'] "
        "OR s.recorded_activation_sequence <> a.activation_sequence) "
        "WITH doc, a, d, count(s) > 0 AS cited "
        "WITH doc, a, d, cited, any(ref IN coalesce(d.consulted_refs, []) "
        "WHERE ref STARTS WITH (doc.id + ':') AND (a.verb IN ['delete', 'purge'] "
        "OR ref <> doc.id + ':' + toString(a.activation_sequence))) AS consulted "
        "WHERE cited OR consulted "
        "WITH DISTINCT d, a, cited "
        f"MATCH (t:HistoryTask {{{HISTORY_RECORD_PROPERTY}: true}})-[:MADE]->(d) "
        f"MATCH (p:HistoryProject {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: t.project_id}) "
        "WITH d, a, cited, p, coalesce(d.review_activation_id, '') <> a.id "
        "AS first_flag, d.review_state AS prior_state, "
        "d.review_reason AS prior_reason "
        "SET p.review_incomplete = true, "
        "p.review_epoch = coalesce(p.review_epoch, 0) + CASE WHEN first_flag "
        "THEN 1 ELSE 0 END, "
        "d.review_activation_id = a.id, "
        "d.review_pending = true, d.review_state = 'needs_review', "
        "d.review_reason = CASE WHEN cited AND a.verb IN ['delete', 'purge'] "
        "THEN 'source_removed' WHEN cited THEN 'source_changed' "
        "WHEN prior_state = 'needs_review' AND prior_reason IS NOT NULL "
        "THEN prior_reason ELSE 'consulted_source_changed' END "
        "RETURN count(DISTINCT d) AS flagged"
    )


def flag_decisions_for_header_change_query() -> str:
    """Build Cypher flagging decisions after a metadata-only re-ingest.

    The update path runs it in the same transaction as the metadata write, so a
    flag exists exactly when the new header values are stored. Only active
    decisions are flagged. A decision is flagged when it cites the document
    through a current support, or when it read the document without citing it,
    which means any ``consulted_refs`` entry starts with the document id. The
    chunks and the activation sequence do not change, so
    ``review_activation_id`` is left alone.

    Reason precedence for a flagged decision:

    - A cited decision gets ``source_metadata_changed``, unless it already needs
      review for another reason. A prior reason other than
      ``consulted_source_changed`` or ``source_metadata_changed`` is kept.
    - A decision that only read the document keeps any prior needs-review reason,
      and otherwise gets ``consulted_source_changed``.

    A cited decision also stores the JSON header changes in
    ``review_header_changes``, which replaces any earlier value. The project's
    review epoch moves once for each flagged decision.

    Returns:
        Parameterized Cypher expecting ``$document_node_id`` and
        ``$review_header_changes``, a JSON string. Returns one row with the
        number of flagged decisions.
    """
    return (
        f"MATCH (d:Decision {{{HISTORY_RECORD_PROPERTY}: true, state: 'active'}}) "
        f"OPTIONAL MATCH (d)-[:{HAS_SUPPORT}]->"
        f"(s:DecisionSupport {{{HISTORY_RECORD_PROPERTY}: true, "
        "kind: 'document', current: true}) "
        "WHERE s.document_node_id = $document_node_id "
        "WITH d, count(s) > 0 AS cited "
        "WITH d, cited, any(ref IN coalesce(d.consulted_refs, []) "
        "WHERE ref STARTS WITH ($document_node_id + ':')) AS consulted "
        "WHERE cited OR consulted "
        "WITH DISTINCT d, cited "
        f"MATCH (t:HistoryTask {{{HISTORY_RECORD_PROPERTY}: true}})-[:MADE]->(d) "
        f"MATCH (p:HistoryProject {{{HISTORY_RECORD_PROPERTY}: true, "
        "project_id: t.project_id}) "
        "WITH d, cited, p, d.review_state AS prior_state, "
        "d.review_reason AS prior_reason "
        "SET p.review_incomplete = true, "
        "p.review_epoch = coalesce(p.review_epoch, 0) + 1, "
        "d.review_pending = true, d.review_state = 'needs_review', "
        "d.review_reason = CASE "
        "WHEN cited AND prior_state = 'needs_review' AND prior_reason IS NOT NULL "
        "AND prior_reason <> 'consulted_source_changed' "
        "AND prior_reason <> 'source_metadata_changed' THEN prior_reason "
        "WHEN cited THEN 'source_metadata_changed' "
        "WHEN prior_state = 'needs_review' AND prior_reason IS NOT NULL "
        "THEN prior_reason ELSE 'consulted_source_changed' END, "
        "d.review_header_changes = CASE WHEN cited THEN $review_header_changes "
        "ELSE d.review_header_changes END "
        "RETURN count(DISTINCT d) AS flagged"
    )


def document_list_query() -> str:
    """Build Cypher reading one summary row per current stored document.

    Returns:
        Parameterless Cypher with ``document_key``, ``activation_sequence`` and
        ``content_hash`` columns, ordered by document key.
    """
    return (
        f"MATCH (d:{validate_identifier(DOCUMENT_LABEL)}) "
        f"WHERE {pending_filter_clause('d')} "
        "RETURN DISTINCT d.document_key AS document_key, "
        "coalesce(d.activation_sequence, 0) AS activation_sequence, "
        "d.current_content_hash AS content_hash "
        "ORDER BY document_key"
    )


def source_status_query() -> str:
    """Build Cypher reading committed source, activation and job state."""
    return (
        f"OPTIONAL MATCH (d:{NODE_IDENTITY_LABEL}:Document "
        "{document_key: $document_key}) "
        f"OPTIONAL MATCH (job:{CUTOVER_JOB_LABEL} {{document_key: $document_key}}) "
        "WHERE job.state IN ['pending', 'rolling_back', 'committed', 'cleaning'] "
        "WITH d, job ORDER BY job.created_at DESC "
        "WITH d, collect(job)[0] AS job "
        f"OPTIONAL MATCH (d)-[part:{HAS_PART}]->"
        f"(chunk:{NODE_IDENTITY_LABEL}:Chunk) "
        "WHERE part.invalid_at IS NULL "
        f"AND {pending_filter_clause('d')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('chunk')} "
        "WITH d, job, collect(part.version_id)[0] AS version_id, "
        "count(part) > 0 AS has_current, "
        "count(CASE WHEN chunk.id IS NOT NULL AND "
        "chunk.extraction_fingerprint IS NULL THEN 1 END) = 0 AS complete "
        f"OPTIONAL MATCH (d)-[:{HAS_ACTIVATION}]->(a:{NODE_IDENTITY_LABEL}:"
        f"{DOCUMENT_ACTIVATION_LABEL}) "
        "WITH d, job, version_id, has_current, complete, a "
        "ORDER BY a.activation_sequence DESC "
        "WITH d, job, version_id, has_current, complete, collect(a)[0] AS activation "
        f"RETURN d IS NOT NULL AND {pending_filter_clause('d')} "
        "AS document_exists, "
        f"CASE WHEN {pending_filter_clause('d')} "
        "THEN d.current_content_hash END AS content_hash, "
        f"CASE WHEN {pending_filter_clause('d')} "
        "THEN d.activation_sequence END AS activation_sequence, version_id, "
        "has_current, complete, "
        "activation.verb AS last_verb, job.id AS job_id, "
        "job.state AS job_state, "
        "job.lease_expires_at_ms AS lease_expires_at_ms, "
        "job.created_at AS job_created_at, "
        "job.error AS job_error, "
        "job.lease_expires_at_ms < timestamp() AS lease_expired"
    )


def document_content_ids_query() -> str:
    """Build Cypher reading a bounded set of all stored content nodes.

    Returns:
        Parameterized Cypher expecting ``$document_node_id`` and ``$limit``.
        Returns one row per chunk, section, table or figure, up to ``$limit``.
    """
    return (
        f"MATCH (n:{NODE_IDENTITY_LABEL}) "
        "WHERE n.document_node_id = $document_node_id "
        f"AND (n:{CHUNK_LABEL} OR n:{SECTION_LABEL} OR n:{TABLE_LABEL} "
        f"OR n:{FIGURE_LABEL}) "
        "RETURN n.id AS id LIMIT $limit"
    )


def document_mentioned_entities_query() -> str:
    """Build Cypher listing the entities that any version's chunks mention.

    Returns:
        Parameterized Cypher expecting ``$document_node_id`` and ``$limit``.
        Returns up to ``$limit`` distinct entity ids.
    """
    return (
        f"MATCH (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} "
        "{document_node_id: $document_node_id})"
        f"-[:MENTIONED_IN]->(e:{NODE_IDENTITY_LABEL}) "
        "RETURN DISTINCT e.id AS id LIMIT $limit"
    )


def purge_relation_evidence_query() -> str:
    """Build Cypher removing every version's chunks from relation evidence.

    Matches relations by their ``source_chunk_ids`` directly, so a relation is
    found even when no chunk of the document still mentions its endpoints. Strips
    the document's chunk ids from each matched relation, and deletes a relation
    left with no evidence. Must run before the chunks are deleted, since it reads
    their ids.

    Returns:
        Parameterized Cypher expecting ``$document_node_id``. Returns ``deleted``,
        the relations removed.
    """
    return (
        "MATCH ()-[r]->() "
        "WHERE r.source_chunk_ids IS NOT NULL "
        "CALL { WITH r "
        f"MATCH (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} "
        "{document_node_id: $document_node_id}) "
        "WHERE c.id IN r.source_chunk_ids "
        "RETURN collect(c.id) AS present } "
        "WITH r, present WHERE size(present) > 0 "
        "SET r.source_chunk_ids = "
        "[cid IN r.source_chunk_ids WHERE NOT (cid IN present)] "
        f"{remove_quotes_clause('r', 'present')} "
        "WITH r WHERE size(r.source_chunk_ids) = 0 "
        "DELETE r RETURN count(r) AS deleted"
    )


def purge_entity_descriptions_query(copy_set: str = "") -> str:
    """Build Cypher clearing the descriptions of entities the document mentions.

    A description summarizes every mention of an entity, and the graph does
    not record which document contributed which part. A purge therefore drops
    it whole rather than keep text from the purged document. The entity node
    and its other properties stay. Must run before the chunks are deleted,
    since it walks their MENTIONED_IN edges.

    Args:
        copy_set: Clauses that clear the search copy of the description, from
            ``GraphStore.fulltext_copy_set``. Empty by default.

    Returns:
        Parameterized Cypher expecting ``$document_node_id``. Returns
        ``cleared``, the number of entities that lost a description.
    """
    return (
        f"MATCH (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} "
        "{document_node_id: $document_node_id})"
        f"-[:MENTIONED_IN]->(e:{NODE_IDENTITY_LABEL}) "
        "WHERE e.description IS NOT NULL "
        f"SET e.description = null {copy_set} "
        "RETURN count(DISTINCT e) AS cleared"
    )


def document_cited_relation_endpoints_query() -> str:
    """Build Cypher listing the endpoints of relations that cite the document.

    These are the entities a purge may leave without evidence even when no chunk
    still mentions them, so they are offered to the pruning pass with the mentioned
    entities.

    Returns:
        Parameterized Cypher expecting ``$document_node_id`` and ``$limit``.
        Returns up to ``$limit`` distinct entity ids.
    """
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL})-[r]->(b:{NODE_IDENTITY_LABEL}) "
        "WHERE r.source_chunk_ids IS NOT NULL "
        "CALL { WITH r "
        f"MATCH (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} "
        "{document_node_id: $document_node_id}) "
        "WHERE c.id IN r.source_chunk_ids "
        "WITH 1 AS h LIMIT 1 RETURN count(h) AS n } "
        "WITH a, b, n WHERE n > 0 "
        "UNWIND [a.id, b.id] AS id RETURN DISTINCT id LIMIT $limit"
    )


def document_cited_relation_ids_query() -> str:
    """Build Cypher reading a bounded set of relations citing document chunks."""
    return (
        "MATCH ()-[r]->() WHERE r.source_chunk_ids IS NOT NULL "
        "CALL { WITH r "
        f"MATCH (c:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} "
        "{document_node_id: $document_node_id}) "
        "WHERE c.id IN r.source_chunk_ids "
        "WITH 1 AS h LIMIT 1 RETURN count(h) AS n } "
        "WITH r, n WHERE n > 0 "
        "RETURN r.id AS id LIMIT $limit"
    )


def purge_document_nodes_query() -> str:
    """Build Cypher hard-deleting every chunk, section, table and figure of a document.

    Matches on the ``document_node_id`` property, so every version is removed. Detach
    deletion also removes the nodes' edges, including ``HAS_PART`` and
    ``MENTIONED_IN``. The Document node and its activation records stay.

    Returns:
        Parameterized Cypher expecting ``$document_node_id``. Returns ``deleted``.
    """
    return (
        f"MATCH (n:{NODE_IDENTITY_LABEL}) "
        "WHERE n.document_node_id = $document_node_id "
        f"AND (n:{CHUNK_LABEL} OR n:{SECTION_LABEL} OR n:{TABLE_LABEL} "
        f"OR n:{FIGURE_LABEL}) "
        "DETACH DELETE n RETURN count(n) AS deleted"
    )


def visible_documents_query() -> str:
    """Build the read of the current state of the committed documents in a scope.

    Returns:
        Parameterized Cypher expecting $scope_ids and $all_documents. Each row holds
        ``id``, ``document_key``, ``title``, ``uri``, ``published_at``, ``metadata``,
        ``content_hash`` and ``activation_sequence``, ordered by document key. A
        document without a current version gives no row.
    """
    return (
        f"MATCH (d:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL}) "
        "WHERE ($all_documents OR d.id IN $scope_ids) "
        "AND d.current_content_hash IS NOT NULL "
        f"AND {pending_filter_clause('d')} "
        "RETURN d.id AS id, d.document_key AS document_key, d.title AS title, "
        "d.uri AS uri, d.published_at AS published_at, d.metadata AS metadata, "
        "d.current_content_hash AS content_hash, "
        "coalesce(d.activation_sequence, 0) AS activation_sequence "
        "ORDER BY document_key"
    )
