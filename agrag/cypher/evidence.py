"""Cypher builders for evidence search and fetch.

Search attaches one visibility clause to both search legs. Pending writes,
superseded chunks and out-of-scope documents are marked invisible inside the
query, so the escalation loop in search counts only visible rows.
"""

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.document import DOCUMENT_LABEL
from agrag.common.data_models.navigation import NavigationRelation
from agrag.common.data_models.relation import QUOTES_PROPERTY
from agrag.common.data_models.resolved_entity import RESOLVED_ENTITY_LABEL
from agrag.common.data_models.structure import (
    HAS_CHILD,
    HAS_PART,
    SECTION_LABEL,
    TABLE_LABEL,
)
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL, validate_identifier


_CHUNK_PROPERTIES = (
    ".id, .document_node_id, .content_hash, .index, .provenance, "
    ".heading_path, .content_kind, .chunker, .chunker_hash, "
    ".schema_fingerprint, .extraction_fingerprint, .section_ids, .created_at"
)
# Chunk fields that evidence reads. The embedding is left out, and the text of a
# candidate is returned only when its document was found to be visible.
CHUNK_FIELDS = f"{{{_CHUNK_PROPERTIES}, .text, .body_text}}"


def chunk_fields(chunk: str, *, bodies: bool) -> str:
    """Return the projection of a chunk, without its words when ``bodies`` is False.

    The sizes of the text take its place, which is all that evidence ids and offsets
    need. ``chunk_from_row`` reads both forms.
    """
    if bodies:
        return f"{chunk} {CHUNK_FIELDS}"
    body = (
        f"CASE WHEN coalesce({chunk}.body_text, '') = '' THEN {chunk}.text "
        f"ELSE {chunk}.body_text END"
    )
    return (
        f"{chunk} {{{_CHUNK_PROPERTIES}, text_size: size({chunk}.text), "
        f"body_size: size({body}), body_ends_text: {chunk}.text ENDS WITH {body}}}"
    )


def _candidate_tail() -> str:
    """Return the clause that marks each candidate chunk as visible or not.

    Every candidate row is returned. A candidate is visible when it is committed,
    belongs to a document in ``$scope_ids``, and has an open ``HAS_PART`` edge from
    a committed Document node. Invisible candidates come back with null document
    fields. The caller counts all candidates to tell an exhausted index from a
    search that needs more candidates, and it keeps the visible rows.
    """
    return (
        f"OPTIONAL MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})"
        f"-[part:{HAS_PART}]->(node) "
        "WHERE document.id = node.document_node_id AND part.invalid_at IS NULL "
        "AND ($all_documents OR node.document_node_id IN $scope_ids) "
        f"AND {pending_filter_clause('node')} "
        "AND node.content_hash = document.current_content_hash "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
        "RETURN node.id AS chunk_id, "
        f"CASE WHEN document IS NULL THEN null ELSE node {CHUNK_FIELDS} END "
        "AS chunk, score, "
        "document.document_key AS document_key, document.title AS title, "
        "document.published_at AS published_at, "
        "document.current_content_hash AS current_content_hash, "
        "part.version_id AS version_id "
        "ORDER BY score DESC, chunk_id, version_id"
    )


def lexical_candidates_query(search_call: str) -> str:
    """Build the full-text search query over the Chunk text index.

    Args:
        search_call: The index search fragment from
            ``GraphStore.fulltext_search_call``.

    Returns:
        Parameterized Cypher expecting $fulltext_terms (Lucene terms built from
        plain words), $k (candidates to read), $scope_ids, and the parameters
        that come with ``search_call``. It returns every candidate, best score
        first. See ``_candidate_tail``.
    """
    return f"{search_call} " + _candidate_tail()


def semantic_candidates_query(search_call: str) -> str:
    """Build the vector search query over the Chunk embedding index.

    Args:
        search_call: The index search fragment from
            ``GraphStore.vector_search_call``.

    Returns:
        Parameterized Cypher expecting $vector (the query embedding), $k
        (candidates to read), $scope_ids, and the parameters that come with
        ``search_call``. It returns every candidate, best score first. See
        ``_candidate_tail``.
    """
    return f"{search_call} " + _candidate_tail()


def semantic_candidates_from_rows_query() -> str:
    """Build the visible-chunk join for hits from an external vector store.

    Returns:
        Parameterized Cypher expecting ``$rows`` with ``id`` and ``score``,
        ``$scope_ids``, and returning every candidate as in
        ``semantic_candidates_query``.
    """
    return (
        "UNWIND $rows AS row "
        f"MATCH (node:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: row.id}}) "
        "WITH node, row.score AS score " + _candidate_tail()
    )


def entity_candidates_from_rows_query() -> str:
    """Build the pending-safe graph join for external entity search hits.

    Returns:
        Parameterized Cypher expecting ``$rows`` with ``id`` and ``score`` and
        ``$labels`` with the selected entity labels. It returns matching entity
        ids and scores in score order. The effective type is resolved from the
        stored node by the caller.
    """
    return (
        "UNWIND $rows AS row "
        f"MATCH (node:{NODE_IDENTITY_LABEL} {{id: row.id}}) "
        f"WHERE {pending_filter_clause('node')} "
        "AND any(selected_label IN $labels WHERE selected_label IN labels(node)) "
        "RETURN node.id AS entity_id, row.score AS score "
        "ORDER BY score DESC, entity_id"
    )


def _document_has_open_chunk_clause() -> str:
    """Return a clause keeping the bound document rows that have an open chunk edge.

    The clause expects ``document``, ``part`` and ``chunk`` in scope and
    passes on the rows whose document still has an open ``HAS_PART`` edge to
    some committed chunk. The subquery yields one row per input row, so the
    filter keeps the same rows an ``EXISTS`` check would keep.
    """
    return (
        "CALL { WITH document "
        f"MATCH (document)-[open:{HAS_PART}]->"
        f"(:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        f"WHERE open.invalid_at IS NULL AND {pending_filter_clause('open')} "
        "WITH 1 AS h LIMIT 1 RETURN count(h) AS n } "
        "WITH document, part, chunk, n WHERE n > 0 "
    )


def evidence_chunks_query(*, by_chunk_id: bool) -> str:
    """Build the query that loads the chunks of one document version.

    The query reads committed chunks of one document, including chunks of
    superseded versions, so a stored id keeps resolving after an update.

    Args:
        by_chunk_id: True to load one chunk by ``$chunk_id``, or False to load
            every chunk whose content hash starts with ``$content_hash_prefix``.

    Returns:
        Parameterized Cypher expecting $document_node_id, $content_hash_prefix and,
        when ``by_chunk_id`` is set, $chunk_id. Each row holds the chunk
        properties, the edge's ``version_id``, the edge's ``closed_at`` time (null
        while the edge is open), and the document key, title, source URI, publication
        date, metadata and current content hash.
    """
    chunk_filter = "AND chunk.id = $chunk_id " if by_chunk_id else ""
    # A deleted document has no open edge left, so none of its versions is read.
    # Superseded versions stay readable while the document has a current version.
    return (
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} "
        "{id: $document_node_id})"
        f"-[part:{HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        "WHERE chunk.content_hash STARTS WITH $content_hash_prefix "
        f"{chunk_filter}"
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('chunk')} "
        f"{_document_has_open_chunk_clause()}"
        f"RETURN chunk {CHUNK_FIELDS} AS chunk, part.version_id AS version_id, "
        "toString(part.invalid_at) AS closed_at, "
        "document.document_key AS document_key, document.title AS title, "
        "document.uri AS uri, document.published_at AS published_at, "
        "document.metadata AS document_metadata, "
        "document.current_content_hash AS current_content_hash, "
        "document.activation_sequence AS activation_sequence"
    )


def evidence_chunk_at_offset_query() -> str:
    """Build a bounded query for the chunk covering one text offset."""
    return (
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} "
        "{id: $document_node_id})"
        f"-[part:{HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        "WHERE chunk.content_hash STARTS WITH $content_hash_prefix "
        "AND chunk.char_start <= $char_start AND $char_start < chunk.char_end "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('chunk')} "
        f"{_document_has_open_chunk_clause()}"
        f"RETURN chunk {CHUNK_FIELDS} AS chunk, part.version_id AS version_id, "
        "toString(part.invalid_at) AS closed_at, "
        "document.document_key AS document_key, document.title AS title, "
        "document.current_content_hash AS current_content_hash, "
        "document.activation_sequence AS activation_sequence "
        "ORDER BY chunk.index LIMIT 1"
    )


def passages_query(*, by_chunk_id: bool) -> str:
    """Build the query that loads chunks of many document versions, without text.

    The rules are those of ``evidence_chunks_query``.

    Args:
        by_chunk_id: True to load the chunk that each entry of ``$wanted`` names, or
            False to load every chunk of its version.

    Returns:
        Parameterized Cypher expecting $wanted, a list of distinct maps with
        ``document_node_id``, ``content_hash_prefix`` and, when ``by_chunk_id`` is
        set, ``chunk_id``. Each row holds ``document_node_id`` and the columns of
        ``evidence_chunks_query`` that locate a passage.
    """
    chunk_filter = "AND chunk.id = wanted.chunk_id " if by_chunk_id else ""
    return (
        "UNWIND $wanted AS wanted "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} "
        "{id: wanted.document_node_id})"
        f"-[part:{HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        "WHERE chunk.content_hash STARTS WITH wanted.content_hash_prefix "
        f"{chunk_filter}"
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('chunk')} "
        f"{_document_has_open_chunk_clause()}"
        "RETURN document.id AS document_node_id, "
        f"{chunk_fields('chunk', bodies=False)} AS chunk, "
        "part.version_id AS version_id, toString(part.invalid_at) AS closed_at, "
        "document.document_key AS document_key, document.title AS title, "
        "document.current_content_hash AS current_content_hash"
    )


def adjacent_passages_query(*, previous: bool) -> str:
    """Build the query for the chunks right before or after many chunks, without text.

    The rules are those of ``navigation_chunks_query``.

    Args:
        previous: True for the chunks before, or False for the chunks after.

    Returns:
        Parameterized Cypher expecting $anchors, a list of maps with ``chunk_id``,
        ``document_node_id`` and ``version_id``. Each row holds ``anchor_id`` and the
        columns of ``navigation_chunks_query``, in reading order for each anchor.
    """
    anchor = f"(:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: wanted.chunk_id}})"
    neighbor = f"(neighbor:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL})"
    first, second = (neighbor, anchor) if previous else (anchor, neighbor)
    return (
        "UNWIND $anchors AS wanted "
        f"MATCH {first}-[:NEXT_CHUNK]->{second} "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} "
        "{id: wanted.document_node_id})"
        f"-[part:{HAS_PART}]->(neighbor) "
        "WHERE part.version_id = wanted.version_id "
        f"AND {pending_filter_clause('neighbor')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('document')} "
        "RETURN wanted.chunk_id AS anchor_id, "
        f"{chunk_fields('neighbor', bodies=False)} AS chunk, "
        "part.version_id AS version_id, toString(part.invalid_at) AS closed_at, "
        "document.document_key AS document_key, "
        "document.current_content_hash AS current_content_hash, "
        "neighbor.index AS position ORDER BY anchor_id, position"
    )


def _neighbor_chunks_head(relation: NavigationRelation) -> str:
    """Return the match clause that binds the chunks next to an anchor chunk."""
    anchor = f"(anchor:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: $chunk_id}})"
    neighbor = f"(neighbor:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL})"
    if relation is NavigationRelation.PREVIOUS:
        return f"MATCH {neighbor}-[:NEXT_CHUNK]->{anchor} "
    if relation is NavigationRelation.NEXT:
        return f"MATCH {anchor}-[:NEXT_CHUNK]->{neighbor} "
    if relation is NavigationRelation.CHILDREN:
        return (
            f"MATCH (parent:{NODE_IDENTITY_LABEL})-[:{HAS_CHILD}]->{anchor} "
            f"MATCH (parent)-[:{HAS_CHILD}]->{neighbor} "
            "WHERE neighbor.id <> $chunk_id "
        )
    if relation is NavigationRelation.TABLE_CONTEXT:
        return (
            f"MATCH (parent:{NODE_IDENTITY_LABEL}:{TABLE_LABEL})"
            f"-[:{HAS_CHILD}]->{anchor} "
            f"MATCH (parent)-[:{HAS_CHILD}]->{neighbor} "
        )
    raise ValueError(f"{relation.value!r} does not select chunks")


def navigation_chunks_query(relation: NavigationRelation) -> str:
    """Build the query that returns the chunks related to one anchor chunk.

    Only chunks of the same document version as the anchor are returned. A
    neighbor must have a ``HAS_PART`` edge from the document with the version id
    of the anchor, and it must not be written by an in-flight job. The table
    context query is not bounded in Cypher, because the caller windows the rows
    around the anchor. Every other query returns at most ``$fetch`` rows.

    Args:
        relation: One of previous, next, children or table_context.

    Returns:
        Parameterized Cypher expecting $chunk_id, $document_node_id, $version_id and
        $fetch. Each row holds the chunk properties, the version id, the close
        time of the edge, the document key, the current content hash and the
        reading position of the neighbor.

    Raises:
        ValueError: ``relation`` does not select chunks.
    """
    tail = (
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} "
        "{id: $document_node_id})"
        f"-[part:{HAS_PART}]->(neighbor) "
        "WHERE part.version_id = $version_id "
        f"AND {pending_filter_clause('neighbor')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('document')} "
        f"RETURN neighbor {CHUNK_FIELDS} AS chunk, part.version_id AS version_id, "
        "toString(part.invalid_at) AS closed_at, "
        "document.document_key AS document_key, "
        "document.current_content_hash AS current_content_hash, "
        "neighbor.index AS position ORDER BY position"
    )
    if relation is NavigationRelation.TABLE_CONTEXT:
        return _neighbor_chunks_head(relation) + tail
    return _neighbor_chunks_head(relation) + tail + " LIMIT $fetch"


def table_neighbor_query(*, previous: bool) -> str:
    """Build a query for the nearest row passage on one side of a table row."""
    comparison = "<" if previous else ">"
    ordering = "DESC" if previous else "ASC"
    return (
        f"MATCH (table:{NODE_IDENTITY_LABEL}:{TABLE_LABEL})"
        f"-[:{HAS_CHILD}]->(anchor:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} "
        "{id: $chunk_id}) "
        f"MATCH (table)-[:{HAS_CHILD}]->(neighbor:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        f"WHERE neighbor.index {comparison} $position "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} "
        "{id: $document_node_id})"
        f"-[part:{HAS_PART}]->(neighbor) WHERE part.version_id = $version_id "
        f"AND {pending_filter_clause('neighbor')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('document')} "
        f"RETURN neighbor {CHUNK_FIELDS} AS chunk, part.version_id AS version_id, "
        "toString(part.invalid_at) AS closed_at, "
        "document.document_key AS document_key, "
        "document.current_content_hash AS current_content_hash, "
        f"neighbor.index AS position ORDER BY position {ordering} LIMIT 1"
    )


def navigation_sections_query(relation: NavigationRelation) -> str:
    """Build the query that returns sections next to a chunk's own sections.

    ``parent`` returns the sections that hold the chunk. ``siblings`` returns the
    other sections under the same parent as those sections. Each row carries the
    heading of the section, the headings above it, and the first visible chunk of
    the section in the anchor's version. A section with no visible chunk is left
    out, because it has no passage to cite.

    Args:
        relation: Either parent or siblings.

    Returns:
        Parameterized Cypher expecting $section_ids (the section node ids of the
        anchor), $document_node_id, $version_id and $fetch. Each row holds the section
        position, its heading, the ancestor headings from the outermost down, and
        the first chunk row, with the same columns as ``navigation_chunks_query``.

    Raises:
        ValueError: ``relation`` is neither parent nor siblings.
    """
    if relation is NavigationRelation.PARENT:
        head = f"MATCH (section:{NODE_IDENTITY_LABEL}:{SECTION_LABEL}) "
        head += "WHERE section.id IN $section_ids "
    elif relation is NavigationRelation.SIBLINGS:
        head = (
            f"MATCH (owner:{NODE_IDENTITY_LABEL})"
            f"-[:{HAS_CHILD}]->(covering:{NODE_IDENTITY_LABEL}:{SECTION_LABEL}) "
            "WHERE covering.id IN $section_ids "
            f"MATCH (owner)-[:{HAS_CHILD}]->"
            f"(section:{NODE_IDENTITY_LABEL}:{SECTION_LABEL}) "
            "WHERE NOT section.id IN $section_ids "
        )
    else:
        raise ValueError(f"{relation.value!r} does not select sections")
    return (
        head + "WITH DISTINCT section "
        f"OPTIONAL MATCH (ancestor:{NODE_IDENTITY_LABEL}:{SECTION_LABEL})"
        f"-[:{HAS_CHILD}*]->(section) "
        "WITH section, ancestor ORDER BY ancestor.depth "
        "WITH section, collect(ancestor.heading) AS ancestors "
        "CALL { "
        "WITH section "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL} "
        "{id: $document_node_id})"
        f"-[part:{HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        "WHERE part.version_id = $version_id AND section.id IN chunk.section_ids "
        f"AND {pending_filter_clause('chunk')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('document')} "
        f"RETURN chunk {CHUNK_FIELDS} AS chunk, part.version_id AS version_id, "
        "toString(part.invalid_at) AS closed_at, "
        "document.document_key AS document_key, "
        "document.current_content_hash AS current_content_hash, "
        "chunk.index AS chunk_position ORDER BY chunk_position LIMIT 1 "
        "} "
        "RETURN section.index AS position, section.heading AS heading, "
        "ancestors, chunk, version_id, closed_at, document_key, "
        "current_content_hash ORDER BY position LIMIT $fetch"
    )


def entity_candidates_query(label: str, search_call: str) -> str:
    """Build the query that finds entity candidates of one label.

    Args:
        label: The entity label whose index is searched. It is validated here.
        search_call: The index search fragment from ``GraphStore``, for either the
            full-text index of ``name`` or the vector index of ``embedding``.

    Returns:
        Parameterized Cypher expecting $k, $fulltext_terms or $vector, and the
        parameters that come with ``search_call``. Each row holds the
        ``entity_id`` and the search ``score``, best first. Pending entities are
        left out.

    Raises:
        ValueError: ``label`` is not a safe identifier.
    """
    safe_label = validate_identifier(label)
    return (
        f"{search_call} "
        f"WHERE node:{safe_label} AND {pending_filter_clause('node')} "
        "RETURN node.id AS entity_id, score ORDER BY score DESC, entity_id"
    )


def entity_mentions_query(*, bodies: bool = True, current_only: bool = False) -> str:
    """Build the query that returns the mention passages of entities in scope.

    For each entity, the query returns up to ``$support_limit`` passages of
    documents in ``$scope_ids``. Visible passages (open ``HAS_PART`` edge) come
    first. An entity with no passage in scope gives no row, so the caller drops
    it. An entity with only hidden passages gives rows with ``visible`` false.

    Args:
        bodies: Whether to return the text of the passages. See ``chunk_fields``.
        current_only: Whether a passage is visible only when it also has the
            current content hash of its document. It also fixes the order of
            passages that share a position.

    Returns:
        Parameterized Cypher expecting $entity_ids, $scope_ids and
        $support_limit. Each row holds ``entity_id``, the entity map with the
        embedding removed, the chunk map, the version id, the close time of
        the edge, the document key, the current content hash and ``visible``.
    """
    visible = "part.invalid_at IS NULL"
    position = "chunk.index AS position"
    order = "visible DESC, position"
    row_order = "entity_id, visible DESC, position"
    if current_only:
        # Null sorts first, so a document without a current version must give false.
        visible += (
            " AND coalesce(chunk.content_hash = document.current_content_hash, false)"
        )
        position += ", chunk.id AS chunk_id"
        order += ", document_key, chunk_id, version_id"
        row_order += ", document_key, chunk_id, version_id"
    return (
        "UNWIND $entity_ids AS entity_id "
        f"MATCH (entity:{NODE_IDENTITY_LABEL} {{id: entity_id}}) "
        f"WHERE {pending_filter_clause('entity')} "
        "WITH entity, CASE WHEN entity:"
        f"{RESOLVED_ENTITY_LABEL} "
        "THEN coalesce(entity.member_ids, []) ELSE [entity.id] END AS evidence_ids "
        "CALL { "
        "WITH entity, evidence_ids "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})"
        f"-[part:{HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL})"
        f"-[mention:MENTIONED_IN]->(mentioned:{NODE_IDENTITY_LABEL}) "
        "WHERE mentioned.id IN evidence_ids "
        "AND ($all_documents OR document.id IN $scope_ids) "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('chunk')} "
        f"AND {pending_filter_clause('mention')} "
        f"RETURN DISTINCT {chunk_fields('chunk', bodies=bodies)} AS chunk, "
        "part.version_id AS version_id, toString(part.invalid_at) AS closed_at, "
        "document.document_key AS document_key, "
        "document.current_content_hash AS current_content_hash, "
        f"{visible} AS visible, {position} "
        f"ORDER BY {order} LIMIT $support_limit "
        "} "
        "RETURN entity.id AS entity_id, entity {.*, embedding: null} AS entity, "
        "chunk, version_id, closed_at, document_key, current_content_hash, visible "
        f"ORDER BY {row_order}"
    )


def chunk_mentions_query() -> str:
    """Build the query that returns the entities mentioned in chunks.

    The caller passes chunks it already knows to be visible, so the query applies
    only the pending-write filters. A chunk with no mention gives no row.

    Returns:
        Parameterized Cypher expecting $chunk_ids. Each row holds ``chunk_id``
        and ``entity_id``, ordered by chunk and entity.
    """
    return (
        "UNWIND $chunk_ids AS chunk_id "
        f"MATCH (chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: chunk_id}})"
        f"-[mention:MENTIONED_IN]->(entity:{NODE_IDENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('chunk')} "
        f"AND {pending_filter_clause('mention')} "
        f"AND {pending_filter_clause('entity')} "
        "RETURN DISTINCT chunk.id AS chunk_id, entity.id AS entity_id "
        "ORDER BY chunk_id, entity_id"
    )


def entity_scope_passage_counts_query() -> str:
    """Build the query that counts the passages in scope that mention entities.

    A passage counts when its document is in ``$scope_ids`` or every document is
    in scope, and it is committed and not pending. Superseded passages count too,
    so an entity with a passage in scope is never left out for its version.

    Returns:
        Parameterized Cypher expecting $entity_ids, $scope_ids and
        $all_documents. Each row holds ``entity_id`` and ``passage_count``. An
        entity with no passage in scope has a count of 0.
    """
    return (
        "UNWIND $entity_ids AS entity_id "
        f"MATCH (entity:{NODE_IDENTITY_LABEL} {{id: entity_id}}) "
        f"WHERE {pending_filter_clause('entity')} "
        "CALL { WITH entity "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})"
        f"-[part:{HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL})"
        "-[mention:MENTIONED_IN]->(entity) "
        "WHERE ($all_documents OR document.id IN $scope_ids) "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('chunk')} "
        f"AND {pending_filter_clause('mention')} "
        "RETURN count(DISTINCT chunk) AS passage_count } "
        "RETURN entity.id AS entity_id, passage_count"
    )


def explore_edges_query() -> str:
    """Build the query that returns the entity relations of a frontier.

    A relation counts when it joins two entities and its type is in the given
    list, which the caller fills with declared schema types. Graph-owned types
    are never in that list. The other entity must have a passage in scope. For
    each relation, the query returns up to ``$support_limit`` visible passages in
    scope from its ``source_chunk_ids``. A relation with no visible passage in
    scope has an empty ``supports`` list, and the caller decides what that means.

    Returns:
        Parameterized Cypher expecting $node_ids, $relation_types (a non-empty
        list of declared types), $scope_ids, $support_limit, $row_limit and
        $total_limit. Each
        row holds ``relation_id``, ``relation_type``, ``source_id`` and
        ``target_id``, the merge keys of both ends, ``entity_id``,
        ``name`` and the ``entity`` map of the other entity, the count of
        ``source_chunk_ids`` and ``supports``, a list of maps with ``chunk``,
        ``version_id``, ``closed_at``, ``document_key`` and
        ``current_content_hash``.
    """
    return (
        "UNWIND $node_ids AS node_id "
        f"MATCH (node:{NODE_IDENTITY_LABEL} {{id: node_id}}) "
        f"WHERE {pending_filter_clause('node')} "
        "CALL { WITH node "
        f"MATCH (node)-[relation]-(other:{NODE_IDENTITY_LABEL}) "
        f"WHERE {pending_filter_clause('relation')} "
        f"AND {pending_filter_clause('other')} "
        "AND other.merge_key IS NOT NULL "
        "AND type(relation) IN $relation_types "
        "AND ($include_derived OR coalesce(relation.derived, false) = false) "
        "AND (NOT $derived_only OR coalesce(relation.derived, false)) "
        "CALL { WITH other "
        f"MATCH (scope_document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})"
        f"-[scope_part:{HAS_PART}]->"
        f"(scope_chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL})"
        f"-[scope_mention:MENTIONED_IN]->(other) "
        "WHERE ($all_documents OR scope_document.id IN $scope_ids) "
        f"AND {pending_filter_clause('scope_document')} "
        f"AND {pending_filter_clause('scope_part')} "
        f"AND {pending_filter_clause('scope_chunk')} "
        f"AND {pending_filter_clause('scope_mention')} "
        "WITH 1 AS h LIMIT 1 RETURN count(h) AS n } "
        "WITH relation, other, node, n WHERE n > 0 "
        "WITH DISTINCT relation, other, node AS origin, "
        "startNode(relation) AS source, endNode(relation) AS target "
        "ORDER BY relation.id LIMIT $row_limit "
        "RETURN relation, other, origin, source, target } "
        "WITH relation, other, origin, source, target "
        "ORDER BY relation.id LIMIT $total_limit "
        "CALL { "
        "WITH relation "
        "OPTIONAL MATCH (support_document:"
        f"{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})"
        f"-[support_part:{HAS_PART}]->"
        f"(support_chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        "WHERE support_chunk.id IN coalesce(relation.source_chunk_ids, []) "
        "AND support_part.invalid_at IS NULL "
        "AND ($all_documents OR support_document.id IN $scope_ids) "
        f"AND {pending_filter_clause('support_document')} "
        f"AND {pending_filter_clause('support_part')} "
        f"AND {pending_filter_clause('support_chunk')} "
        "WITH support_chunk, support_document, support_part "
        "ORDER BY support_chunk.index LIMIT $support_limit "
        "RETURN collect(CASE WHEN support_chunk IS NULL THEN NULL ELSE {"
        f"chunk: support_chunk {CHUNK_FIELDS}, "
        "version_id: support_part.version_id, "
        "closed_at: toString(support_part.invalid_at), "
        "document_key: support_document.document_key, "
        "current_content_hash: support_document.current_content_hash} END) "
        "AS supports "
        "} "
        "RETURN relation.id AS relation_id, type(relation) AS relation_type, "
        "source.id AS source_id, target.id AS target_id, "
        "source.merge_key AS source_merge_key, target.merge_key AS target_merge_key, "
        "origin.id AS origin_id, other.id AS entity_id, other.name AS name, "
        "other {.*, embedding: null} AS entity, "
        "size(coalesce(relation.source_chunk_ids, [])) AS source_count, "
        "coalesce(relation.derived, false) AS derived, relation.rule_id AS rule_id, "
        "coalesce(relation.premises, []) AS premises, "
        f"coalesce(relation.{QUOTES_PROPERTY}, []) AS quotes, supports "
        "ORDER BY relation_id"
    )


def derived_premise_evidence_query() -> str:
    """Build a scoped evidence read for a batch of source relations.

    Returns:
        Parameterized Cypher expecting premise maps in ``$premises``,
        ``$scope_ids`` and ``$support_limit``. The rows are the source passages
        for those premises that are current and within the caller's scope.
    """
    return (
        "UNWIND $premises AS premise "
        f"OPTIONAL MATCH (source:{NODE_IDENTITY_LABEL})-[source_relation]->"
        f"(target:{NODE_IDENTITY_LABEL}) "
        "WHERE source.id = premise.source_id AND target.id = premise.target_id "
        "AND type(source_relation) = premise.relation_type "
        "AND NOT coalesce(source_relation.derived, false) "
        f"AND {pending_filter_clause('source_relation')} "
        f"AND {pending_filter_clause('source')} AND {pending_filter_clause('target')} "
        "WITH DISTINCT premise, source_relation "
        f"OPTIONAL MATCH (support_document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})"
        f"-[support_part:{HAS_PART}]->"
        f"(support_chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL}) "
        "WHERE support_chunk.id IN coalesce(source_relation.source_chunk_ids, []) "
        "AND support_part.invalid_at IS NULL "
        "AND ($all_documents OR support_document.id IN $scope_ids) "
        "AND support_chunk.content_hash = support_document.current_content_hash "
        f"AND {pending_filter_clause('support_document')} "
        f"AND {pending_filter_clause('support_part')} "
        f"AND {pending_filter_clause('support_chunk')} "
        "WITH premise, support_chunk, support_document, support_part "
        "ORDER BY support_chunk.index "
        "WITH premise, collect(CASE WHEN support_chunk IS NULL THEN NULL ELSE {"
        f"chunk: support_chunk {CHUNK_FIELDS}, "
        "version_id: support_part.version_id, "
        "closed_at: toString(support_part.invalid_at), "
        "document_key: support_document.document_key, "
        "current_content_hash: support_document.current_content_hash} END) "
        "[..$support_limit] AS supports "
        "RETURN premise, supports"
    )
