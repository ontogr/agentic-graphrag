"""Cypher for the run record that saves one document chunk by chunk.

A run node holds the stamped document and its state. Each chunk of the run is
a unit node linked from the run. Run and unit nodes are never tagged with a
Cutover Job id, so they are written and read directly.
"""

from agrag.common.data_models.document_run import (
    DOCUMENT_RUN_LABEL,
    DOCUMENT_RUN_UNIT_LABEL,
)
from agrag.cypher._pending_filter import pending_filter_clause


_RUN = f"(r:{DOCUMENT_RUN_LABEL} {{document_key: $document_key}})"
_UNIT = f"(u:{DOCUMENT_RUN_UNIT_LABEL})"


def create_run_query() -> str:
    """Build Cypher creating a running run node for one document key.

    Returns:
        Cypher with ``id``, ``document_key``, ``kind`` and ``document_json``
        parameters. The run starts with no attempts and no cause.
    """
    return (
        f"CREATE (r:{DOCUMENT_RUN_LABEL} {{id: $id, document_key: $document_key, "
        "kind: $kind, state: 'running', attempts: 0, cause: null, "
        "document_json: $document_json})"
    )


def create_units_query() -> str:
    """Build Cypher creating the pending chunk units of one run.

    Returns:
        Cypher with ``id`` (the run id) and ``units``, a list of maps with
        ``chunk_id`` and ``position``.
    """
    return (
        f"MATCH (r:{DOCUMENT_RUN_LABEL} {{id: $id}}) "
        "UNWIND $units AS unit "
        f"CREATE (r)-[:HAS_UNIT]->(:{DOCUMENT_RUN_UNIT_LABEL} "
        "{chunk_id: unit.chunk_id, position: unit.position, state: 'pending', "
        "attempts: 0, error: null, staged_json: null})"
    )


def delete_units_query() -> str:
    """Build Cypher deleting every unit of one document key's run.

    Returns:
        Cypher with ``document_key`` as its parameter.
    """
    return f"MATCH {_RUN}-[:HAS_UNIT]->{_UNIT} DETACH DELETE u"


def delete_run_query() -> str:
    """Build Cypher deleting one document key's run node.

    Returns:
        Cypher with ``document_key`` as its parameter. Run it after the units.
    """
    return f"MATCH {_RUN} DETACH DELETE r"


def read_run_query() -> str:
    """Build Cypher reading one document key's run node.

    Returns:
        Cypher returning the run's ``id``, ``kind``, ``state``, ``cause``,
        ``attempts``, ``waiting`` and ``document_json``, with ``document_key`` as its
        parameter. Returns no row when the key has no run.
    """
    return (
        f"MATCH {_RUN} "
        "RETURN r.id AS id, r.kind AS kind, r.state AS state, r.cause AS cause, "
        "r.attempts AS attempts, r.waiting AS waiting, "
        "r.document_json AS document_json"
    )


def read_units_query() -> str:
    """Build Cypher reading one document key's units in chunk order.

    Returns:
        Cypher returning each unit's ``chunk_id``, ``position``, ``state``,
        ``attempts``, ``error`` and ``staged_json``, with ``document_key`` as
        its parameter.
    """
    return (
        f"MATCH {_RUN}-[:HAS_UNIT]->{_UNIT} "
        "RETURN u.chunk_id AS chunk_id, u.position AS position, u.state AS state, "
        "u.attempts AS attempts, u.error AS error, u.staged_json AS staged_json "
        "ORDER BY u.position"
    )


def runs_progress_query() -> str:
    """Build Cypher counting the units of each run among some keys.

    Keys without a run match nothing.

    Returns:
        Cypher with ``document_keys`` and ``max_attempts`` parameters. Returns
        each run's ``document_key``, ``state``, ``cause``, ``waiting``, and the
        counts ``units``, ``done`` and ``failed``. A pending unit that used up
        ``max_attempts`` counts as failed.
    """
    return (
        f"MATCH (r:{DOCUMENT_RUN_LABEL}) "
        "WHERE r.document_key IN $document_keys "
        f"OPTIONAL MATCH (r)-[:HAS_UNIT]->{_UNIT} "
        "RETURN r.document_key AS document_key, r.state AS state, "
        "r.cause AS cause, r.waiting AS waiting, count(u) AS units, "
        "sum(CASE WHEN u.state = 'done' THEN 1 ELSE 0 END) AS done, "
        "sum(CASE WHEN u.state = 'pending' AND u.attempts >= $max_attempts "
        "THEN 1 ELSE 0 END) AS failed"
    )


def set_run_state_query() -> str:
    """Build Cypher setting a run's state, cause and attempt count.

    Returns:
        Cypher with ``document_key``, ``state``, ``cause``, ``attempts`` and
        ``waiting`` parameters.
    """
    return (
        f"MATCH {_RUN} SET r.state = $state, r.cause = $cause, "
        "r.attempts = $attempts, r.waiting = $waiting"
    )


def set_unit_query() -> str:
    """Build Cypher setting one unit's state, attempts, error and staged output.

    Returns:
        Cypher with ``document_key``, ``chunk_id``, ``state``, ``attempts``,
        ``error`` and ``staged_json`` parameters.
    """
    return (
        f"MATCH {_RUN}-[:HAS_UNIT]->{_UNIT} "
        "WHERE u.chunk_id = $chunk_id "
        "SET u.state = $state, u.attempts = $attempts, u.error = $error, "
        "u.staged_json = $staged_json"
    )


def unfinished_run_keys_query() -> str:
    """Build Cypher listing the keys among some documents whose run is unfinished.

    Documents without a run match nothing.

    Returns:
        Cypher with ``document_keys`` and ``complete`` parameters. Returns
        ``document_key`` ordered by key.
    """
    return (
        f"MATCH (r:{DOCUMENT_RUN_LABEL}) "
        "WHERE r.document_key IN $document_keys AND r.state <> $complete "
        "RETURN r.document_key AS document_key ORDER BY r.document_key"
    )


def runs_in_state_query() -> str:
    """Build Cypher listing the document keys of runs in one state.

    Returns:
        Cypher with ``state`` as its parameter, returning ``document_key``
        ordered by key.
    """
    return (
        f"MATCH (r:{DOCUMENT_RUN_LABEL}) WHERE r.state = $state "
        "RETURN r.document_key AS document_key ORDER BY r.document_key"
    )


def committed_chunk_ids_query() -> str:
    """Build Cypher listing the chunk ids a document's committed version holds.

    Returns:
        Cypher with ``document_key`` as its parameter. A chunk that a pending
        job wrote is not listed.
    """
    return (
        "MATCH (:Document {document_key: $document_key})-[r:HAS_PART]->(c:Chunk) "
        f"WHERE r.invalid_at IS NULL AND {pending_filter_clause('r')} "
        "RETURN c.id AS chunk_id"
    )


def committed_chunk_exists_query() -> str:
    """Build Cypher checking whether one chunk belongs to a committed version.

    Returns:
        Cypher with ``document_key`` and ``chunk_id`` parameters.
    """
    return (
        "MATCH (d:Document {document_key: $document_key})"
        "-[r:HAS_PART]->(c:Chunk {id: $chunk_id}) "
        f"WHERE r.invalid_at IS NULL AND {pending_filter_clause('r')} "
        "RETURN c.id AS chunk_id LIMIT 1"
    )
