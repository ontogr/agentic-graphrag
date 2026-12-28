"""Cypher for every entity and asserted relation that is in a document scope."""

from typing import Literal

from agrag.common.data_models.chunk import CHUNK_LABEL
from agrag.common.data_models.document import DOCUMENT_LABEL
from agrag.common.data_models.relation import (
    OUT_OF_DATE_MARK,
    QUOTES_PROPERTY,
    TEXTS_PROPERTY,
)
from agrag.common.data_models.structure import HAS_PART
from agrag.cypher._pending_filter import pending_filter_clause
from agrag.cypher.entities import NODE_IDENTITY_LABEL
from agrag.cypher.evidence import chunk_fields


RelationChoice = Literal["id", "source", "target", "either", "between", "passage"]
_CHOSEN_RELATIONS: dict[RelationChoice | None, str] = {
    None: "",
    "id": "AND relation.id IN $ids ",
    "source": "AND source.id IN $ids ",
    "target": "AND target.id IN $ids ",
    "either": "AND (source.id IN $ids OR target.id IN $ids) ",
    "between": "AND source.id IN $ids AND target.id IN $ids ",
    "passage": "AND any(item IN coalesce(relation.source_chunk_ids, []) "
    "WHERE item IN $ids) ",
}


def scoped_entities_query(*, by_id: bool = False, vectors: bool = True) -> str:
    """Build the query that returns the committed entities a scope mentions.

    Superseded passages count, as they do in search. The caller marks an
    entity that has no current passage.

    Args:
        by_id: Whether to return only the entities in $entity_ids.
        vectors: Whether to return the embeddings, or null in their place.

    Returns:
        Parameterized Cypher expecting $scope_ids and $all_documents. Each row holds
        ``entity_id``, ``name``, ``description``, ``aliases`` and ``embedding``.
    """
    chosen = "AND entity.id IN $entity_ids " if by_id else ""
    return (
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})"
        f"-[part:{HAS_PART}]->(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL})"
        f"-[mention:MENTIONED_IN]->(entity:{NODE_IDENTITY_LABEL}) "
        "WHERE entity.merge_key IS NOT NULL "
        f"{chosen}"
        "AND ($all_documents OR document.id IN $scope_ids) "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('chunk')} "
        f"AND {pending_filter_clause('mention')} "
        f"AND {pending_filter_clause('entity')} "
        "WITH DISTINCT entity "
        "RETURN entity.id AS entity_id, entity.name AS name, "
        "entity.description AS description, "
        "coalesce(entity.extracted_aliases, []) AS aliases, "
        f"{'entity.embedding' if vectors else 'null'} AS embedding ORDER BY entity_id"
    )


# The one place of the stored quote in the passage, or null when it is there more often
# or not at all. A relation stores a quote as the chunk id, a space and the words.
# Splitting the text by the quote leaves two parts only when the quote occurs once.
_QUOTE_START = (
    f"[item IN coalesce(relation.{QUOTES_PROPERTY}, []) "
    "WHERE item STARTS WITH (chunk.id + ' ') AND size(item) > size(chunk.id) + 1 "
    "| [part IN [split(chunk.text, substring(item, size(chunk.id) + 1))] "
    "| CASE WHEN size(part) = 2 THEN size(part[0]) END][0]][0]"
)


def _asserted_relations_match(choice: RelationChoice | None) -> str:
    """Return the MATCH and WHERE clauses that select the asserted relations.

    A relation counts when it is committed, joins two committed entities, has a
    type in ``$relation_types``, and names a visible passage in scope as its
    source. A passage is visible under the rules of
    passage search. The clauses bind ``relation``, ``source``, ``target``,
    ``document``, ``part``, ``chunk`` and ``chunk_id``.

    Args:
        choice: Which relations to keep. See ``asserted_relations_query``.

    Returns:
        Parameterized Cypher ending in a WHERE clause, to which a RETURN is appended.
    """
    return (
        f"MATCH (source:{NODE_IDENTITY_LABEL})-[relation]->"
        f"(target:{NODE_IDENTITY_LABEL}) "
        "WHERE type(relation) IN $relation_types "
        "AND source.merge_key IS NOT NULL AND target.merge_key IS NOT NULL "
        f"{_CHOSEN_RELATIONS[choice]}"
        f"AND {pending_filter_clause('relation')} "
        f"AND {pending_filter_clause('source')} "
        f"AND {pending_filter_clause('target')} "
        "UNWIND coalesce(relation.source_chunk_ids, []) AS chunk_id "
        f"MATCH (document:{NODE_IDENTITY_LABEL}:{DOCUMENT_LABEL})"
        f"-[part:{HAS_PART}]->"
        f"(chunk:{NODE_IDENTITY_LABEL}:{CHUNK_LABEL} {{id: chunk_id}}) "
        "WHERE part.invalid_at IS NULL "
        "AND chunk.content_hash = document.current_content_hash "
        "AND ($all_documents OR document.id IN $scope_ids) "
        f"AND {pending_filter_clause('document')} "
        f"AND {pending_filter_clause('part')} "
        f"AND {pending_filter_clause('chunk')} "
    )


def asserted_relation_ends_query() -> str:
    """Build the query that returns the ids, types and ends of asserted relations.

    Returns:
        Parameterized Cypher expecting $relation_types, $scope_ids and
        $all_documents. There is one distinct row for each relation that a visible
        passage in scope states, with ``relation_id``, ``relation_type``,
        ``source_id`` and ``target_id``.
    """
    return (
        _asserted_relations_match(None) + "RETURN DISTINCT relation.id AS relation_id, "
        "type(relation) AS relation_type, "
        "source.id AS source_id, target.id AS target_id"
    )


def asserted_relations_query(
    choice: RelationChoice | None = None, *, bodies: bool = True
) -> str:
    """Build the query that returns the relations that current passages state.

    Args:
        choice: Which relations to return. ``id`` keeps the relations in $ids. The
            others keep the relations with their source, their target, either end or
            both ends in $ids. ``passage`` keeps the relations that a chunk in $ids
            states, with all their passages. None keeps every relation.
        bodies: Whether to return the text of the passages. See ``chunk_fields``.
            Without it, ``quote_start`` tells where the quote of the passage starts.

    Returns:
        Parameterized Cypher expecting $relation_types, $scope_ids and
        $all_documents, and $ids with a choice. There is one row for each relation
        and supporting passage, with ``relation_id``, ``relation_type``,
        ``source_id``, ``target_id``, ``quotes``, ``stored`` (every property of the
        relation, with ``_texts`` null), ``chunk``, ``document_key`` and
        ``version_id``.
    """
    quote_start = "" if bodies else f"{_QUOTE_START} AS quote_start, "
    return (
        _asserted_relations_match(choice)
        + "RETURN relation.id AS relation_id, type(relation) AS relation_type, "
        "source.id AS source_id, target.id AS target_id, "
        f"coalesce(relation.{QUOTES_PROPERTY}, []) AS quotes, "
        "relation {.*, _texts: null} AS stored, "
        f"{quote_start}{chunk_fields('chunk', bodies=bodies)} AS chunk, "
        "document.document_key AS document_key, chunk.index AS position, "
        # A chunk can have an open edge for more than one version.
        "chunk.id AS chunk_id, min(part.version_id) AS version_id "
        "ORDER BY relation_id, document_key, position, chunk_id"
    )


def relation_texts_query() -> str:
    """Build the query that returns the stored texts of relations, by id.

    Returns:
        Parameterized Cypher expecting ``$ids``, a list of relation id strings.
        Each row holds ``relation_id`` and ``texts``, the entries that the relation
        stores, or null when it stores none.
    """
    return (
        f"MATCH (source:{NODE_IDENTITY_LABEL})-[relation]->"
        f"(:{NODE_IDENTITY_LABEL}) "
        "WHERE relation.id IN $ids "
        f"AND {pending_filter_clause('relation')} "
        f"RETURN relation.id AS relation_id, relation.{TEXTS_PROPERTY} AS texts"
    )


def relations_needing_texts_query() -> str:
    """Build the query that finds the asserted relations whose texts need a write.

    A relation needs a write when it stores no texts, when one of its entries starts
    with the out-of-date mark, or when one of its ends is in ``$group_ids``.

    Returns:
        Parameterized Cypher expecting $relation_types, $scope_ids, $all_documents
        and $group_ids (a list of entity id strings). There
        is one row for each relation, with ``relation_id``, ``quotes`` (the quotes it
        stores) and ``texts`` (its stored entries, or null).
    """
    return (
        _asserted_relations_match(None)
        + f"AND (size(coalesce(relation.{TEXTS_PROPERTY}, [])) = 0 "
        f"OR any(entry IN coalesce(relation.{TEXTS_PROPERTY}, []) "
        "WHERE entry STARTS WITH '-') "
        "OR source.id IN $group_ids OR target.id IN $group_ids) "
        "RETURN DISTINCT relation.id AS relation_id, "
        f"coalesce(relation.{QUOTES_PROPERTY}, []) AS quotes, "
        f"relation.{TEXTS_PROPERTY} AS texts"
    )


def relation_texts_of_members_query() -> str:
    """Build the query that returns the stored texts of relations at some entities.

    Returns:
        Parameterized Cypher expecting ``$member_ids``, a list of entity id strings.
        Each row holds ``texts``, the entries of one relation that has an end at one
        of them. A relation appears once.
    """
    return (
        "UNWIND $member_ids AS member_id "
        f"MATCH (:{NODE_IDENTITY_LABEL} {{id: member_id}})-[relation]-() "
        f"WHERE relation.{TEXTS_PROPERTY} IS NOT NULL "
        f"RETURN DISTINCT relation.{TEXTS_PROPERTY} AS texts"
    )


def listed_relation_texts_query() -> str:
    """Build the query that returns the relations that list some texts as current.

    Returns:
        Parameterized Cypher expecting ``$ids``, a list of text id strings. Each row
        holds ``texts``, the entries of one relation that lists one of them without
        the out-of-date mark.
    """
    return (
        f"MATCH (:{NODE_IDENTITY_LABEL})-[relation]->() "
        f"WHERE relation.{TEXTS_PROPERTY} IS NOT NULL "
        f"AND any(entry IN relation.{TEXTS_PROPERTY} "
        f"WHERE NOT entry STARTS WITH '{OUT_OF_DATE_MARK}' "
        "AND split(entry, ' ')[0] IN $ids) "
        f"RETURN relation.{TEXTS_PROPERTY} AS texts"
    )


def all_relation_texts_query() -> str:
    """Build the query that returns the stored texts of every relation.

    Returns:
        Cypher with no parameters. Each row holds ``texts``, the entries of one
        relation that stores any.
    """
    return (
        f"MATCH (:{NODE_IDENTITY_LABEL})-[relation]->() "
        f"WHERE relation.{TEXTS_PROPERTY} IS NOT NULL "
        f"RETURN relation.{TEXTS_PROPERTY} AS texts"
    )
