"""Cypher builders for relationship writes and graph traversal.

Leaf module: imports nothing from ``agrag.graphdb``. See ``entities.py`` for the
identifier-validation contract shared by every Cypher builder.
"""

from collections.abc import Sequence

from agrag.common.data_models.claim import CLAIM_ABOUT, CLAIM_LABEL, HAS_CLAIM
from agrag.common.data_models.cutover_job import CUTOVER_JOB_LABEL
from agrag.common.data_models.graph_record import PENDING_JOB_ID_PROPERTY
from agrag.common.data_models.graph_schema import UNVERIFIED_MATCH
from agrag.common.data_models.relation import (
    OUT_OF_DATE_MARK,
    QUOTES_PROPERTY,
    TEXTS_PROPERTY,
)
from agrag.common.data_models.structure import (
    HAS_ACTIVATION,
    HAS_CHILD,
    HAS_DOCUMENT,
    HAS_PART,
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


_STRUCTURE_RELATIONS = (HAS_PART, HAS_CHILD, HAS_DOCUMENT, HAS_ACTIVATION)
_HISTORY_RELATIONS = (HAS_EVENT, HAS_STEP)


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
    cutover and remain open until that job commits. An edge stays open only
    when its node is in ``$keep_node_ids`` and it carries ``$version_id``. A
    job that writes a chunk, section, table or figure with the id of a
    committed one under the same version reuses that edge without tagging it,
    so the edge must outlive the close. The same content under a different
    version gets its own edge, and the old edge closes.

    The first run that closes edges also records the count on the job, in the
    same statement. A repeated run closes nothing, so it returns the recorded
    count instead of zero.

    Returns:
        Parameterized Cypher expecting $document_node_id, $keep_node_ids
        (a list of node id strings), $version_id (the version the job writes,
        or None, which matches only edges without a version), $closed_at (an
        ISO-8601 string that becomes each closed edge's ``invalid_at``) and
        $job_id. Returns the number of edges closed by the first run, or the
        recorded count.
    """
    # The caller supplies the close time so the query does not depend on a
    # server-side clock function.
    return (
        f"MATCH (d:{NODE_IDENTITY_LABEL}:Document {{id: $document_node_id}})"
        f"-[r:{HAS_PART}]->(c) "
        f"WHERE r.invalid_at IS NULL AND {pending_filter_clause('r')} "
        "AND NOT (c.id IN $keep_node_ids "
        "AND coalesce(r.version_id, '') = coalesce($version_id, '')) "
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


def _outdated_texts_clause(alias: str, before: str, after: str) -> str:
    """Build the ``SET`` clause that marks the stored texts of a relationship.

    The texts are kept while the quotes keep the same set of values. Otherwise
    every entry keeps only its text id, with the out-of-date mark in front, so
    its vector is no longer read. This clause runs before the quotes change.

    Args:
        alias: The Cypher variable of the relationship.
        before: A Cypher list expression of the quotes before the write.
        after: A Cypher list expression of the quotes after the write.

    Returns:
        The clause, which sets the ``_texts`` property.
    """
    unchanged = (
        f"size({after}) = size({before}) AND ALL(q IN {after} WHERE q IN {before})"
    )
    return (
        f"SET {alias}.{TEXTS_PROPERTY} = CASE WHEN {unchanged} "
        f"THEN {alias}.{TEXTS_PROPERTY} "
        f"ELSE [entry IN coalesce({alias}.{TEXTS_PROPERTY}, []) | "
        f"CASE WHEN entry STARTS WITH '{OUT_OF_DATE_MARK}' THEN entry "
        f"ELSE '{OUT_OF_DATE_MARK}' + split(entry, ' ')[0] END] END "
    )


def remove_quotes_clause(alias: str, chunk_ids: str) -> str:
    """Build the ``SET`` clause that drops the quotes of some chunks.

    The stored texts of the relationship are marked out of date in the same
    clause, when a quote is dropped.

    Args:
        alias: The Cypher variable of the relationship.
        chunk_ids: A Cypher list expression of chunk ids.

    Returns:
        The clause, which keeps only the quotes of other chunks.
    """
    before = f"coalesce({alias}.{QUOTES_PROPERTY}, [])"
    after = f"[q IN {before} WHERE NOT split(q, ' ')[0] IN {chunk_ids}]"
    return _outdated_texts_clause(alias, before, after) + (
        f"SET {alias}.{QUOTES_PROPERTY} = {after}"
    )


def merge_quotes_clause(alias: str, old: str, new: str) -> str:
    """Build the ``SET`` clause that merges new quotes into stored ones.

    Stored quotes whose chunk also has a new quote are dropped, and the new
    quotes are appended. A chunk therefore keeps only its newest quote. The
    stored texts of the relationship are marked out of date in the same clause
    when the quotes change.

    Args:
        alias: The Cypher variable of the relationship.
        old: A Cypher list expression of the stored quotes.
        new: A Cypher list expression of the new quotes, each starting with
            its chunk id.

    Returns:
        The clause, which sets the merged list of quotes.
    """
    new_chunk_ids = f"[n IN {new} | split(n, ' ')[0]]"
    merged = f"[q IN {old} WHERE NOT split(q, ' ')[0] IN {new_chunk_ids}] + {new}"
    return _outdated_texts_clause(alias, old, merged) + (
        f"SET {alias}.{QUOTES_PROPERTY} = {merged}"
    )


def mark_relation_texts_query(*, of_members: bool) -> str:
    """Build Cypher that marks stored relation texts to be checked again.

    A mark is one more entry that holds only the out-of-date mark. The other
    entries keep their vectors. It is added when a mark is there already, so that
    a refresh that read the entries before it does not write over it.

    Args:
        of_members: Mark only the relationships at the entities in $member_ids.
            Otherwise every relationship that stores texts is marked.

    Returns:
        Cypher that appends the mark, expecting $member_ids with ``of_members``.
    """
    match = (
        "UNWIND $member_ids AS member_id "
        f"MATCH (:{NODE_IDENTITY_LABEL} {{id: member_id}})-[relation]-() "
        if of_members
        else f"MATCH (:{NODE_IDENTITY_LABEL})-[relation]->() "
    )
    return (
        f"{match}WHERE relation.{TEXTS_PROPERTY} IS NOT NULL "
        f"SET relation.{TEXTS_PROPERTY} = "
        f"relation.{TEXTS_PROPERTY} + ['{OUT_OF_DATE_MARK}']"
    )


def set_relation_texts_query() -> str:
    """Build Cypher that stores the texts of relationships that did not change.

    A relationship is written only when its quotes and the ids of its stored texts
    still equal the ones that the caller read before it made the texts. A quote or
    a mark that was written in between stays, so a later refresh handles it.

    Returns:
        Parameterized Cypher expecting ``$relation_texts``, a list of maps with
        ``source_id``, ``relation_id``, ``quotes``, ``before`` (the first word of
        each stored entry) and ``texts``. Writes nothing for a row whose
        relationship no longer has those quotes and entries. Returns the
        ``relation_id`` of each row that was written.
    """
    return (
        "UNWIND $relation_texts AS row "
        f"MATCH (:{NODE_IDENTITY_LABEL} {{id: row.source_id}})"
        "-[relation {id: row.relation_id}]->() "
        "WHERE coalesce(relation.quotes, []) = row.quotes "
        f"AND [entry IN coalesce(relation.{TEXTS_PROPERTY}, []) | "
        "split(entry, ' ')[0]] = row.before "
        f"SET relation.{TEXTS_PROPERTY} = row.texts "
        "RETURN row.relation_id AS relation_id"
    )


def mark_relation_texts_outdated_query() -> str:
    """Build Cypher that marks every stored text of some relations out of date.

    A relation is marked when one of its listed texts is in ``$text_ids``. Each entry
    of that relation then keeps only its id behind the out-of-date mark, so no search
    reads its vector and the next refresh makes it again.

    Returns:
        Parameterized Cypher expecting ``$text_ids``, a list of text id strings.
    """
    return (
        f"MATCH (:{NODE_IDENTITY_LABEL})-[relation]->() "
        f"WHERE relation.{TEXTS_PROPERTY} IS NOT NULL "
        f"AND any(entry IN relation.{TEXTS_PROPERTY} "
        f"WHERE NOT entry STARTS WITH '{OUT_OF_DATE_MARK}' "
        "AND split(entry, ' ')[0] IN $text_ids) "
        f"SET relation.{TEXTS_PROPERTY} = "
        f"[entry IN relation.{TEXTS_PROPERTY} | "
        f"CASE WHEN entry STARTS WITH '{OUT_OF_DATE_MARK}' THEN entry "
        f"ELSE '{OUT_OF_DATE_MARK}' + split(entry, ' ')[0] END]"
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


def fetch_all_relations_query_cursor(
    *,
    entity_labels: Sequence[str] | None = None,
    relation_types: Sequence[str] | None = None,
) -> str:
    """Build Cypher to page matching live relationships by keyset.

    Pages matching live domain relationships by keyset, so cost does not grow
    with the page number. Orders by ``(a.id, b.id, type(r), r.id)`` and
    pages by the last seen tuple; the first page uses ``last_a=""``,
    ``last_b=""``, ``last_type=""`` and ``last_rel_id=""``. It excludes every
    edge an in-flight Cutover Job wrote. Schema filters limit both endpoints to
    declared entity labels and relationships to declared types. With no
    filters, the query skips mention, membership, structure and history edge
    types, and excludes Chunk, Community and Claim endpoints.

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
    A write that changes the quotes marks the stored relation texts of the edge
    out of date in the same statement.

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
