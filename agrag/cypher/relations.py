"""Cypher builders for relationship writes and graph traversal.

Leaf module: imports nothing from ``agrag.graphdb``. See ``entities.py`` for the
identifier-validation contract shared by every Cypher builder.
"""

from collections.abc import Sequence
from typing import Any, Literal

from agrag.common.data_models.claim import CLAIM_ABOUT, CLAIM_LABEL, HAS_CLAIM
from agrag.common.data_models.cutover_job import CUTOVER_JOB_LABEL
from agrag.common.data_models.graph_record import PENDING_JOB_ID_PROPERTY
from agrag.common.data_models.graph_schema import UNVERIFIED_MATCH
from agrag.common.data_models.relation import QUOTES_PROPERTY
from agrag.common.data_models.structure import (
    DOCUMENT_ACTIVATION_LABEL,
    FIGURE_LABEL,
    HAS_ACTIVATION,
    HAS_CHILD,
    HAS_DOCUMENT,
    HAS_PART,
    SECTION_LABEL,
    SOURCE_LABEL,
    TABLE_LABEL,
)
from agrag.common.data_models.task import HAS_EVENT, HAS_STEP
from agrag.cypher._pending_filter import (
    pending_filter_clause,
    pending_path_filter_clause,
)
from agrag.cypher.entities import (
    NODE_IDENTITY_LABEL,
    own_row_expression,
    validate_identifier,
)


TraversalDirection = Literal["outgoing", "incoming", "both"]


_STRUCTURE_RELATIONS = (HAS_PART, HAS_CHILD, HAS_DOCUMENT, HAS_ACTIVATION)
_HISTORY_RELATIONS = (HAS_EVENT, HAS_STEP)
_STRUCTURE_LABELS = (
    CLAIM_LABEL,
    SECTION_LABEL,
    TABLE_LABEL,
    FIGURE_LABEL,
    SOURCE_LABEL,
    DOCUMENT_ACTIVATION_LABEL,
)


def _cypher_string_list(values: Sequence[str]) -> str:
    """Return a Cypher list literal of validated relationship types."""
    return "[" + ", ".join(f"'{validate_identifier(v)}'" for v in values) + "]"


_NON_ENTITY_RELATIONS = _cypher_string_list(
    (
        "MENTIONED_IN",
        "MEMBER_OF",
        UNVERIFIED_MATCH,
        HAS_CLAIM,
        CLAIM_ABOUT,
        *_STRUCTURE_RELATIONS,
        *_HISTORY_RELATIONS,
    )
)

_DEFAULT_TRAVERSAL_EXCLUSIONS = _cypher_string_list(
    (
        *_STRUCTURE_RELATIONS,
        *_HISTORY_RELATIONS,
        HAS_CLAIM,
        CLAIM_ABOUT,
    )
)
_STRUCTURE_LABEL_EXCLUSIONS = " AND ".join(
    f"NOT neighbor:{validate_identifier(label)}" for label in _STRUCTURE_LABELS
)

_DIRECTION_ARROW: dict[TraversalDirection, tuple[str, str]] = {
    "outgoing": ("-", "->"),
    "incoming": ("<-", "-"),
    "both": ("-", "-"),
}


def _identity_path_clause(path_alias: str) -> str:
    """Return a filter requiring every path node to be an entity, not a claim."""
    return (
        f"ALL(path_node IN nodes({path_alias}) "
        f"WHERE path_node:{NODE_IDENTITY_LABEL} "
        f"AND NOT path_node:{CLAIM_LABEL})"
    )


def close_has_part_query() -> str:
    """Build Cypher that closes currently valid document-to-node edges.

    Only committed edges are closed. Pending edges belong to an in-flight
    cutover and remain open until that job commits. An edge to a node in
    ``$keep_node_ids`` stays open: a job that writes a chunk, section, table or
    figure with the id of a committed one reuses its edge without tagging it,
    and the edge must outlive the close.

    The first run that closes edges also records the count on the job, in the
    same statement. A repeated run closes nothing, so it returns the recorded
    count instead of zero.

    Returns:
        Parameterized Cypher expecting $document_node_id, $keep_node_ids
        (a list of node id strings), $closed_at (an ISO-8601 string that
        becomes each closed edge's ``invalid_at``) and $job_id. Returns the
        number of edges closed by the first run, or the recorded count.
    """
    # The caller supplies the close time so the query does not depend on a
    # server-side clock function.
    return (
        f"MATCH (d:{NODE_IDENTITY_LABEL}:Document {{id: $document_node_id}})"
        f"-[r:{HAS_PART}]->(c) "
        f"WHERE r.invalid_at IS NULL AND {pending_filter_clause('r')} "
        "AND NOT c.id IN $keep_node_ids "
        "SET r.invalid_at = $closed_at "
        "WITH count(r) AS closed "
        f"OPTIONAL MATCH (job:{CUTOVER_JOB_LABEL} {{id: $job_id}}) "
        "FOREACH (_ IN CASE WHEN job IS NULL OR job.parts_closed IS NOT NULL "
        "THEN [] ELSE [1] END | SET job.parts_closed = closed) "
        "RETURN coalesce(job.parts_closed, closed) AS closed"
    )


def delete_document_mentions_query() -> str:
    """Build Cypher deleting the committed evidence of some open chunks.

    An in-place re-extract keeps its chunks, so the old ``MENTIONED_IN`` edges
    of the re-extracted chunks would still count as evidence and the prune
    would keep every entity of the old run. Chunks whose extraction failed are
    left out, so they keep the evidence of the last good run. The commit
    transaction runs this after the flip and before the deferred writes are
    replayed. An edge the new run writes again is a write over a committed
    edge, so it is deferred and replayed after this delete. Edges the job itself
    created still carry its tag and are kept.

    Returns:
        Parameterized Cypher expecting ``$document_node_id`` and ``$chunk_ids``
        (a list of id strings). Returns the number of edges deleted.
    """
    return (
        f"MATCH (d:{NODE_IDENTITY_LABEL}:Document {{id: $document_node_id}})"
        f"-[p:{HAS_PART}]->(c:{NODE_IDENTITY_LABEL}:Chunk)"
        "-[m:MENTIONED_IN]->() "
        f"WHERE c.id IN $chunk_ids AND p.invalid_at IS NULL "
        f"AND {pending_filter_clause('p')} "
        f"AND {pending_filter_clause('c')} AND {pending_filter_clause('m')} "
        "DELETE m RETURN count(m) AS removed"
    )


def remove_quotes_clause(alias: str, chunk_ids: str) -> str:
    """Build the ``SET`` clause that drops the quotes of some chunks.

    Args:
        alias: The Cypher variable of the relationship.
        chunk_ids: A Cypher list expression of chunk ids.

    Returns:
        The clause, which keeps only the quotes of other chunks.
    """
    return (
        f"SET {alias}.{QUOTES_PROPERTY} = "
        f"[q IN coalesce({alias}.{QUOTES_PROPERTY}, []) "
        f"WHERE NOT split(q, ' ')[0] IN {chunk_ids}]"
    )


def merge_quotes_clause(alias: str, old: str, new: str) -> str:
    """Build the ``SET`` clause that merges new quotes into stored ones.

    Stored quotes whose chunk also has a new quote are dropped, and the new
    quotes are appended. A chunk therefore keeps only its newest quote.

    Args:
        alias: The Cypher variable of the relationship.
        old: A Cypher list expression of the stored quotes.
        new: A Cypher list expression of the new quotes, each starting with
            its chunk id.

    Returns:
        The clause, which sets the merged list of quotes.
    """
    new_chunk_ids = f"[n IN {new} | split(n, ' ')[0]]"
    return (
        f"SET {alias}.{QUOTES_PROPERTY} = "
        f"[q IN {old} WHERE NOT split(q, ' ')[0] IN {new_chunk_ids}] "
        f"+ {new}"
    )


def retract_document_relation_evidence_query() -> str:
    """Build Cypher removing some chunks' committed evidence from relations.

    A relation records the chunks that evidence it in ``source_chunk_ids``. An
    in-place re-extract keeps its chunks, so a relation that only the old run
    produced would keep the re-extracted chunk ids and stay visible. This takes
    the given open chunks of the document and the entities they mention, removes
    those chunk ids from every committed outgoing relation of those entities, and
    deletes each relation left without evidence. Evidence from chunks that are
    not given is kept. Relations the job created still carry its tag and are
    kept. The commit transaction runs this before the MENTIONED_IN edges are
    deleted, since it reads them.

    Returns:
        Parameterized Cypher expecting ``$document_node_id`` and ``$chunk_ids``
        (a list of id strings). Returns ``retracted``, the relations that lost
        evidence, and ``deleted``, the relations removed.
    """
    return (
        f"MATCH (d:{NODE_IDENTITY_LABEL}:Document {{id: $document_node_id}})"
        f"-[p:{HAS_PART}]->(c:{NODE_IDENTITY_LABEL}:Chunk)"
        f"-[m:MENTIONED_IN]->(entity:{NODE_IDENTITY_LABEL}) "
        f"WHERE c.id IN $chunk_ids AND p.invalid_at IS NULL "
        f"AND {pending_filter_clause('p')} "
        f"AND {pending_filter_clause('c')} AND {pending_filter_clause('m')} "
        "WITH collect(DISTINCT c.id) AS chunk_ids, "
        "collect(DISTINCT entity) AS entities "
        "UNWIND entities AS entity "
        f"MATCH (entity)-[r]->(:{NODE_IDENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('r')} "
        "AND r.source_chunk_ids IS NOT NULL "
        "AND any(cid IN r.source_chunk_ids WHERE cid IN chunk_ids) "
        "SET r.source_chunk_ids = "
        "[cid IN r.source_chunk_ids WHERE NOT cid IN chunk_ids] "
        f"{remove_quotes_clause('r', 'chunk_ids')} "
        "WITH r, size(r.source_chunk_ids) = 0 AS emptied "
        "WITH count(r) AS retracted, "
        "count(CASE WHEN emptied THEN r END) AS deleted, "
        "collect(CASE WHEN emptied THEN r END) AS doomed "
        "FOREACH (relation IN doomed | DELETE relation) "
        "RETURN retracted, deleted"
    )


def bfs_expand_query(
    *,
    depth: int = 2,
    limit: int = 50,
    filters: dict[str, Any] | None = None,
    relation_types: Sequence[str] | None = None,
    direction: TraversalDirection = "both",
    document_ids: Sequence[str] | None = None,
    labels: Sequence[str] | None = None,
    job_id: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build Cypher for BFS expansion from seed entity ids.

    Traverses relationships from a set of seed entities, bounded by
    ``depth`` hops and ``limit`` total result nodes. The depth is
    formatted into the query text (not a parameter) because Neo4j does
    not accept a parameter for a variable-length relationship bound. It
    must come from ``RetrievalSettings``, never from user input.

    ``relation_types`` restricts which relationships a traversal may
    cross. Neo4j does not accept a parameter for relationship types
    either, so each type is validated and formatted into the pattern.
    None or empty crosses every type except the structure types
    (``HAS_PART``, ``HAS_CHILD``, ``HAS_DOCUMENT``, ``HAS_ACTIVATION``); pass
    those explicitly to opt in to crossing them.

    ``direction`` picks which way each hop walks: relationships leaving
    the seed (``"outgoing"``), entering it (``"incoming"``), or either
    way (``"both"``, the default). Direction is a property of the
    pattern's arrow, so it is formatted into the query text like the
    depth and the type pattern are -- it must never be interpolated from
    user input without validation against ``TraversalDirection``.

    ``depth`` is clamped to [1, 10] and ``limit`` to [1, 1000] so
    misconfigured or malicious settings cannot produce unbounded
    traversals. The clamp is applied here, closest to the Cypher
    interpolation, so every caller benefits.

    Result nodes are restricted to entities that carry the identity label
    (``NODE_IDENTITY_LABEL``) and are **not** ``Chunk`` nodes: chunks are
    intermediate path nodes only, never returned as BFS results. Section,
    Table, Figure, Source, DocumentActivation and Claim nodes are never
    returned either. Every path node must carry the identity label and must
    not be a Claim.

    Args:
        depth: The maximum BFS hops. Clamped to [1, 10].
        limit: The maximum number of result nodes. Clamped to [1, 1000].
        filters: Optional flat-dict filter applied to neighbor nodes.
            A scalar value means exact match, a list means any of.
        relation_types: Optional relationship types the traversal may
            cross. None or empty crosses every type except the structure
            types, which must be named explicitly to cross.
        direction: Which way a hop walks each relationship. Defaults
            to ``"both"``.
        document_ids: Optional document ids that must mention each result
            entity through a ``MENTIONED_IN`` edge. A chunk and a mention
            count only when committed, or written by the job in ``$job_id``.
        labels: Optional labels that returned neighbors must have at
            least one of.
        job_id: The in-flight Cutover Job's id, or null outside a job.
            A null ``$job_id`` reduces the pending guards to
            committed-only, so no retrieval path ever returns a node or
            crosses an edge written by an uncommitted job.

    Returns:
        A ``(query, params)`` tuple. The query expects ``$seed_ids``
        (list of string ids), ``$job_id``, plus any filter parameters.

    Raises:
        ValueError: A relation type is not a safe Cypher identifier.
            An unsupported direction also raises ValueError.
    """
    from agrag.cypher.entities import filter_clause  # noqa: PLC0415

    safe_depth = max(1, min(depth, 10))
    safe_limit = max(1, min(limit, 1000))
    if direction not in _DIRECTION_ARROW:
        raise ValueError(
            f"unsupported direction {direction!r}; expected one of "
            f"{tuple(_DIRECTION_ARROW)}"
        )

    where_clause, filter_params = filter_clause(filters or {}, node_var="neighbor")
    filter_suffix = f" AND {where_clause[6:]}" if where_clause else ""
    path_guard = pending_filter_clause("r", "job_id")
    if not relation_types:
        path_guard += f" AND NOT type(r) IN {_DEFAULT_TRAVERSAL_EXCLUSIONS}"
    base_where = (
        f"neighbor:{NODE_IDENTITY_LABEL} AND NOT neighbor:Chunk "
        "AND NOT neighbor.id IN $seed_ids "
        f"AND {_STRUCTURE_LABEL_EXCLUSIONS} "
        f"AND {pending_filter_clause('neighbor', 'job_id')} "
        f"AND {_identity_path_clause('path')} "
        f"AND ALL(r IN relationships(path) WHERE {path_guard})"
    )
    # The document check runs after the other predicates, so the subquery only
    # sees paths that already passed them. Its single row per path keeps the
    # rows an EXISTS check would keep.
    document_scope = (
        "CALL { WITH neighbor "
        "MATCH (neighbor)<-[scoped_mention:MENTIONED_IN]-"
        f"(scoped_chunk:{NODE_IDENTITY_LABEL}:Chunk) "
        "WHERE scoped_chunk.document_node_id IN $document_ids "
        f"AND {pending_filter_clause('scoped_chunk', 'job_id')} "
        f"AND {pending_filter_clause('scoped_mention', 'job_id')} "
        "WITH 1 AS h LIMIT 1 RETURN count(h) AS n } "
        "WITH path, neighbor, n WHERE n > 0 "
        if document_ids
        else ""
    )
    safe_labels = [validate_identifier(label) for label in labels or []]
    label_predicate = " OR ".join(f"neighbor:{label}" for label in safe_labels)
    label_suffix = (
        f" AND ({label_predicate})"
        if len(safe_labels) > 1
        else (f" AND {label_predicate}" if label_predicate else "")
    )
    where = f"{base_where}{filter_suffix}{label_suffix}"
    type_pattern = relationship_type_pattern(relation_types)
    left_arrow, right_arrow = _DIRECTION_ARROW[direction]
    query = (
        f"UNWIND $seed_ids AS seed_id "
        f"MATCH (start:{NODE_IDENTITY_LABEL} {{id: seed_id}}) "
        f"MATCH path = (start){left_arrow}[{type_pattern}*1..{safe_depth}]"
        f"{right_arrow}(neighbor) "
        f"WHERE {where} "
        f"{document_scope}"
        f"RETURN DISTINCT neighbor, neighbor.id AS id "
        f"LIMIT {safe_limit}"
    )
    return query, filter_params


def entities_in_documents_query() -> str:
    """Build a query for live entities mentioned in selected documents.

    Pending visibility is job-scoped: a null ``$job_id`` reduces the
    guard to committed-only, so document scoping never surfaces an
    entity an uncommitted job wrote.

    Returns:
        Parameterized Cypher expecting $document_ids (list of string
        ids) and $job_id (the in-flight job's id, or null outside a
        job).
    """
    return (
        f"MATCH (chunk:{NODE_IDENTITY_LABEL}:Chunk)-[mention:MENTIONED_IN]->"
        f"(entity:{NODE_IDENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('entity', 'job_id')} "
        f"AND {pending_filter_clause('chunk', 'job_id')} "
        f"AND {pending_filter_clause('mention', 'job_id')} "
        "CALL { WITH chunk "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:Document)"
        f"-[part:{HAS_PART}]->(chunk) "
        "WHERE document.id IN $document_ids AND part.invalid_at IS NULL "
        f"AND {pending_filter_clause('document', 'job_id')} "
        f"AND {pending_filter_clause('part', 'job_id')} "
        "WITH 1 AS h LIMIT 1 RETURN count(h) AS n } "
        "WITH entity, n WHERE n > 0 "
        "RETURN DISTINCT entity.id AS id"
    )


def relationship_types_from_query(
    *,
    relation_types: Sequence[str] | None = None,
    direction: TraversalDirection = "both",
    job_id: str | None = None,
) -> str:
    """Build Cypher listing the relationship types touching seed entities.

    Depth-1 only, by construction: it reads ``type(r)`` off the
    relationships directly attached to each seed entity and never
    traverses past them, so it has no depth bound to clamp the way
    ``bfs_expand_query`` does and cannot be widened into a multi-hop
    walk by a caller. Use it to discover which types exist before
    narrowing a real traversal, not as a substitute for one.

    Args:
        relation_types: Optional relationship types to list. None or
            empty lists every type directly attached to the seeds.
        direction: Which relationships to consider, read relative to
            the seed entity: those leaving it (``"outgoing"``), those
            entering it (``"incoming"``), or both.
        job_id: The in-flight Cutover Job's id, or null outside a job.
            A null ``$job_id`` reduces the pending guard to
            committed-only, so no in-flight job's edges add types.

    Returns:
        Parameterized Cypher expecting ``$seed_ids`` (list of string
        ids) and ``$job_id``, returning one row per distinct attached
        type under ``rel_type``.

    Raises:
        ValueError: A relation type is not a safe Cypher identifier.
    """
    type_pattern = relationship_type_pattern(relation_types)
    left_arrow, right_arrow = _DIRECTION_ARROW[direction]
    return (
        f"UNWIND $seed_ids AS seed_id "
        f"MATCH (seed:{NODE_IDENTITY_LABEL} {{id: seed_id}}) "
        f"MATCH (seed){left_arrow}[r{type_pattern}]{right_arrow}(neighbor) "
        f"WHERE neighbor:{NODE_IDENTITY_LABEL} "
        f"AND NOT neighbor:Chunk AND NOT neighbor:Community "
        f"AND NOT neighbor:{CLAIM_LABEL} "
        f"AND NOT type(r) IN {_NON_ENTITY_RELATIONS} "
        f"AND {pending_filter_clause('r', 'job_id')} "
        f"RETURN DISTINCT type(r) AS rel_type"
    )


def relationship_type_pattern(relation_types: Sequence[str] | None) -> str:
    """Return the validated Cypher type pattern for a set of types.

    Args:
        relation_types: The types to restrict a relationship pattern
            to. None or empty returns an untyped pattern.

    Returns:
        A ``:TYPE|TYPE`` pattern, or an empty string when no types were
        given.

    Raises:
        ValueError: A relation type is not a safe Cypher identifier.
    """
    if not relation_types:
        return ""
    return ":" + "|".join(validate_identifier(rel_type) for rel_type in relation_types)


def chunks_mentioning_entities_query() -> str:
    """Build Cypher finding chunks that mention given entities.

    Walks the MENTIONED_IN edge from Chunk to Entity. Returns chunks
    that reference any of the given entity ids. Pending visibility is
    job-scoped: a null ``$job_id`` reduces the guard to committed-only.

    Returns:
        Parameterized Cypher expecting $entity_ids (list of string ids)
        and $job_id (the in-flight job's id, or null outside a job).
    """
    return (
        "UNWIND $entity_ids AS entity_id "
        f"MATCH (c:{NODE_IDENTITY_LABEL}:Chunk)-[:MENTIONED_IN]-> "
        f"(e:{NODE_IDENTITY_LABEL} {{id: entity_id}}) "
        f"WHERE {pending_filter_clause('c', 'job_id')} "
        "RETURN DISTINCT c, c.id AS id"
    )


def entities_mentioned_in_chunks_query() -> str:
    """Build Cypher finding entities mentioned by given chunks.

    Walks the MENTIONED_IN edge from Chunk to Entity in reverse. Returns
    entities referenced by any of the given chunk ids. Pending
    visibility is job-scoped: a null ``$job_id`` reduces the guard to
    committed-only.

    Returns:
        Parameterized Cypher expecting $chunk_ids (list of string ids)
        and $job_id (the in-flight job's id, or null outside a job).
    """
    return (
        "UNWIND $chunk_ids AS chunk_id "
        f"MATCH (c:{NODE_IDENTITY_LABEL}:Chunk {{id: chunk_id}})"
        f"-[:MENTIONED_IN]->(e:{NODE_IDENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('e', 'job_id')} "
        "RETURN DISTINCT e, e.id AS id"
    )


def fetch_all_relations_query_cursor(
    *,
    entity_labels: Sequence[str] | None = None,
    relation_types: Sequence[str] | None = None,
) -> str:
    """Build Cypher to page matching live relationships by keyset.

    Pages matching live domain relationships by keyset, so cost does not grow
    with the page number. Orders by ``(a.id, b.id, type(r), r.id)`` and
    pages by the last seen tuple; the first page uses ``last_a=""``,
    ``last_b=""``, ``last_type=""`` and ``last_rel_id=""``. It excludes
    derived edges and every edge an in-flight Cutover Job wrote. Schema filters limit
    both endpoints to declared entity labels and relationships to declared
    types. With no filters, the query skips mention, membership, structure
    and history edge types, and excludes Chunk, Community and Claim
    endpoints.

    The relationship type and id break ties on ``(a.id, b.id)``: two
    distinct relationships (different types, or the same type with
    different ids) can share the same endpoints -- see
    ``upsert_relation_query``. Ordering by endpoints alone would let a
    page boundary fall inside such a group, silently excluding the
    remaining relationships for that pair from every later page.

    Returns:
        Parameterized Cypher expecting ``$last_a``, ``$last_b``,
        ``$last_type``, ``$last_rel_id`` and ``$limit``, plus schema filter
        parameters when their corresponding arguments are provided.
    """
    entity_label_filter = (
        "AND any(entity_label IN labels(a) WHERE entity_label IN $entity_labels) "
        "AND any(entity_label IN labels(b) WHERE entity_label IN $entity_labels) "
        if entity_labels is not None
        else ""
    )
    relation_type_filter = (
        "AND type(r) IN $relation_types " if relation_types is not None else ""
    )
    return (
        f"MATCH (a:{NODE_IDENTITY_LABEL})-[r]->(b:{NODE_IDENTITY_LABEL}) "
        f"WHERE (a.id > $last_a "
        f"OR (a.id = $last_a AND b.id > $last_b) "
        f"OR (a.id = $last_a AND b.id = $last_b AND type(r) > $last_type) "
        f"OR (a.id = $last_a AND b.id = $last_b AND type(r) = $last_type "
        f"AND coalesce(r.id, '') > $last_rel_id) "
        f'OR ($last_a = "" AND $last_b = "" AND $last_type = "" '
        f'AND $last_rel_id = "")) '
        f"{entity_label_filter}"
        f"{relation_type_filter}"
        f"AND NOT a:Chunk AND NOT b:Chunk "
        f"AND NOT a:Community AND NOT b:Community "
        f"AND NOT a:{CLAIM_LABEL} AND NOT b:{CLAIM_LABEL} "
        f"AND NOT type(r) IN {_NON_ENTITY_RELATIONS} "
        "AND NOT coalesce(r.derived, false) "
        f"AND {pending_filter_clause('r')} "
        f"RETURN a.id AS source_id, b.id AS target_id, "
        f"r.source_chunk_ids AS source_chunk_ids, "
        f"type(r) AS rel_type, coalesce(r.id, '') AS rel_id "
        f"ORDER BY a.id, b.id, type(r), coalesce(r.id, '') LIMIT $limit"
    )


def upsert_relation_query(rel_type: str) -> str:
    """Build the Cypher for an UNWIND-batched relationship upsert.

    Relationship identity is ``record.id``, not the ``(start, end, type)``
    triple: two relationships of this type between the same nodes keep
    separate identities when their ids differ, so parallel relationships do
    not collapse into one. When a record's endpoints move, the relationship
    keeps its id: the stale copy at the old endpoints is deleted before the
    new one is written. The stale copy is deleted only when the writer owns
    it. A committed copy is left alone, so the write fails on the per-type
    uniqueness constraint from ``relation_id_constraint_query``. Production
    ids hash the endpoints, so an id's endpoints never move in practice. A
    relationship's type is immutable once
    written; retyping one requires deleting it under its old type first, since
    a single upsert call only ever targets one type. Identity is reasserted
    after applying properties, so a caller-supplied ``properties["id"]``
    cannot overwrite the ``id`` used to ``MERGE`` and orphan the relationship
    from later upserts of the same record.

    ``source_chunk_ids`` is unioned against whatever is already on the
    relationship at write time, inside this same query, rather than blindly
    overwritten: two concurrent callers upserting the same relationship each
    compute their own union from a read taken before either write lands, so
    without this, whichever caller's write commits second would silently
    discard the chunk ids the other one contributed. Reading the current
    value here, inside the same MERGE, keeps the union correct regardless of
    which caller's read was stale.

    ``confidence`` and ``extractors`` follow the same pattern. ``confidence``
    keeps the higher of the stored and written values, and a missing value on
    either side keeps the other one. ``extractors`` is the union of the stored
    and written lists, stored items first. Without this, a write from one
    extractor would erase the provenance that another extractor recorded.
    Neither value is recomputed when a source chunk is later retracted, because
    the edge keeps no per-chunk scores. The quotes keep one entry per chunk: a
    written quote replaces the stored quote of the same chunk, and the quotes of
    other chunks are kept. Each one starts with its chunk id, so it leaves the
    edge together with that chunk.

    Both endpoints must carry the identity label.

    The Cutover Job tag is set only when the ``MERGE`` creates the
    relationship, so the tag means "this job created this edge". A write
    over a relationship the job did not create is not applied: the row
    reports ``written`` false, and the store defers the write to the job's
    commit transaction.

    Args:
        rel_type: The relationship type. Must already be validated.

    Returns:
        A parameterized Cypher query expecting a ``$records`` list parameter whose
        items carry ``id``, ``start_id``, ``end_id``, ``properties``, and
        ``pending_job_id`` keys. ``properties`` may include
        ``source_chunk_ids``, ``confidence``, and ``extractors``, which are merged
        as described above. Other keys are applied as-is. The query returns
        ``id`` and ``written`` for every record whose endpoints matched and was
        processed.

    Raises:
        ValueError: ``rel_type`` is unsafe.
    """
    safe_type = validate_identifier(rel_type)
    own = own_row_expression("r", "record.pending_job_id")
    own_stale = own_row_expression("stale", "record.pending_job_id")
    quotes_new = f"coalesce(record.properties.{QUOTES_PROPERTY}, [])"
    return (
        f"UNWIND $records AS record "
        f"MATCH (a:{NODE_IDENTITY_LABEL} {{id: record.start_id}}) "
        f"MATCH (b:{NODE_IDENTITY_LABEL} {{id: record.end_id}}) "
        f"OPTIONAL MATCH (x:{NODE_IDENTITY_LABEL})"
        f"-[stale:{safe_type} {{id: record.id}}]->(y:{NODE_IDENTITY_LABEL}) "
        f"WHERE (x.id <> record.start_id OR y.id <> record.end_id) "
        f"AND {own_stale} "
        f"FOREACH (_ IN CASE WHEN stale IS NULL THEN [] ELSE [1] END | DELETE stale) "
        f"MERGE (a)-[r:{safe_type} {{id: record.id}}]->(b) "
        f"ON CREATE SET r.{PENDING_JOB_ID_PROPERTY} = record.pending_job_id "
        f"WITH r, record, {own} AS own, "
        f"coalesce(r.source_chunk_ids, []) AS existing_source_chunk_ids, "
        f"r.confidence AS existing_confidence, "
        f"coalesce(r.extractors, []) AS existing_extractors, "
        f"coalesce(r.{QUOTES_PROPERTY}, []) AS existing_quotes "
        f"FOREACH (_ IN CASE WHEN own THEN [1] ELSE [] END | "
        f"SET r += record.properties "
        f"SET r.source_chunk_ids = [x IN existing_source_chunk_ids "
        f"WHERE NOT x IN coalesce(record.properties.source_chunk_ids, [])] "
        f"+ coalesce(record.properties.source_chunk_ids, []) "
        f"SET r.confidence = CASE "
        f"WHEN existing_confidence IS NULL THEN record.properties.confidence "
        f"WHEN record.properties.confidence IS NULL THEN existing_confidence "
        f"WHEN existing_confidence > record.properties.confidence "
        f"THEN existing_confidence "
        f"ELSE record.properties.confidence END "
        f"SET r.extractors = CASE "
        f"WHEN size(existing_extractors) = 0 "
        f"AND size(coalesce(record.properties.extractors, [])) = 0 THEN null "
        f"ELSE [x IN existing_extractors "
        f"WHERE NOT x IN coalesce(record.properties.extractors, [])] "
        f"+ coalesce(record.properties.extractors, []) END "
        f"{merge_quotes_clause('r', 'existing_quotes', quotes_new)} "
        f"SET r.id = record.id) "
        f"RETURN record.id AS id, own AS written"
    )


def shortest_path_distance_query(max_hops: int | None = None) -> str:
    """Build Cypher measuring the shortest committed path between entities.

    The path may cross committed nodes and relationships only, so an
    in-flight Cutover Job never shortens a distance.

    Args:
        max_hops: None searches with ``shortestPath``, which skips pending rows
            while it searches. A number instead takes the shortest of the
            committed paths up to that many relationships, for a backend whose
            ``shortestPath`` cannot filter the rows it crosses. A pair with no
            path inside the limit has no distance.

    Returns:
        Parameterized Cypher expecting ``$seed_ids`` and ``$target_ids``
        (lists of string ids). Returns one ``dist`` per seed and target pair
        joined by a path.
    """
    if max_hops is not None:
        return (
            "UNWIND $seed_ids AS seed_id "
            "UNWIND $target_ids AS target_id "
            f"MATCH path = (seed:{NODE_IDENTITY_LABEL} {{id: seed_id}})"
            f"-[*1..{int(max_hops)}]-"
            f"(target:{NODE_IDENTITY_LABEL} {{id: target_id}}) "
            f"WHERE {pending_path_filter_clause('path')} "
            f"AND {_identity_path_clause('path')} "
            "RETURN seed_id, target_id, min(length(path)) AS dist"
        )
    return (
        "UNWIND $seed_ids AS seed_id "
        "UNWIND $target_ids AS target_id "
        "MATCH path = shortestPath("
        f"(seed:{NODE_IDENTITY_LABEL} {{id: seed_id}})"
        f"-[*]-(target:{NODE_IDENTITY_LABEL} {{id: target_id}})"
        f") WHERE {pending_path_filter_clause('path')} "
        f"AND {_identity_path_clause('path')} "
        "RETURN length(path) AS dist"
    )
